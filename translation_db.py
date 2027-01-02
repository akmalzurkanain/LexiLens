"""Pure-Python translation database, normalization, template matching, Drive sync,
and optional live translation fallback for LexiLens.

Design inspired by ph1-st/game-translation-hud (MIT License) for Japanese text
normalization, template placeholders ({n}/{player}), SQLite database schema,
and public Google Drive folder indexing. Implemented strictly with Python stdlib
so LexiLens stays 100% Smart App Control safe on Windows 11.
"""

from __future__ import annotations

import difflib
import html
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from logger_utils import get_logger

_LOG = get_logger("translation_db")

SQLITE_HEADER = b"SQLite format 3\x00"
MAX_DB_BYTES = 512 * 1024 * 1024  # 512 MB safety ceiling
MAX_TEXT_LEN = 4000
LRU_CACHE_SIZE = 4096
PREFIX_LIMIT = 200
FUZZY_CANDIDATE_LIMIT = 250
FUZZY_MIN_RATIO = 0.84
USER_AGENT = "LexiLens/1.1 (pure-Python game learning companion)"

_TIER_RANK = {"machine": 1, "reviewed": 2, "human": 3}

# ---------------------------------------------------------------------------
# Text normalization (adapted from ph1-st/game-translation-hud, MIT License)
# ---------------------------------------------------------------------------

_SMALL_KANA = str.maketrans(
    "ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶ",
    "あいうえおつやゆよわアイウエオツヤユヨワカケ",
)

_PUNCT = str.maketrans(
    {
        "『": "「",
        "』": "」",
        "“": "「",
        "”": "」",
        "‘": "「",
        "’": "」",
        "【": "「",
        "】": "」",
        "[": "「",
        "]": "」",
        "［": "「",
        "］": "」",
        "（": "(",
        "）": ")",
        "〜": "ー",
        "～": "ー",
        "~": "ー",
        "―": "ー",
        "—": "ー",
        "–": "ー",
        "‐": "ー",
        "-": "ー",
        "－": "ー",
        "!": "！",
        "?": "？",
        ",": "、",
        "．": "。",
    }
)

_CONFUSABLES = str.maketrans(
    {
        "力": "カ",
        "口": "ロ",
        "二": "ニ",
        "工": "エ",
        "卜": "ト",
        "夕": "タ",
        "千": "チ",
        "八": "ハ",
        "才": "オ",
        "へ": "ヘ",
        "ぺ": "ペ",
        "べ": "ベ",
        "一": "ー",
    }
)

_LOOKALIKES = str.maketrans(
    {
        "ソ": "ン", "ゾ": "ン", "シ": "ツ", "ジ": "ツ", "ヅ": "ツ", "り": "リ",
        "ガ": "カ", "ギ": "キ", "グ": "ク", "ゲ": "ケ", "ゴ": "コ",
        "ザ": "サ", "ズ": "ス", "ゼ": "セ", "ダ": "タ", "ヂ": "チ", "デ": "テ", "ド": "ト",
        "バ": "ハ", "パ": "ハ", "ビ": "ヒ", "ピ": "ヒ", "ブ": "フ", "プ": "フ",
        "ベ": "ヘ", "ペ": "ヘ", "ボ": "ホ", "ポ": "ホ", "ヴ": "ウ",
        "が": "か", "ぎ": "き", "ぐ": "く", "げ": "け", "ご": "こ",
        "ざ": "さ", "じ": "し", "ず": "す", "ぜ": "せ", "ぞ": "そ",
        "だ": "た", "ぢ": "ち", "づ": "つ", "で": "て", "ど": "と",
        "ば": "は", "ぱ": "は", "び": "ひ", "ぴ": "ひ", "ぶ": "ふ", "ぷ": "ふ",
        "ぼ": "ほ", "ぽ": "ほ",
    }
)

_ELLIPSIS_RE = re.compile(r"[.。・‥…·‧∙]{2,}|…+|‥+")
_DOTS_RE = re.compile(r"(?<![0-9A-Za-z])[.・‥…·‧∙]+|[.・‥…·‧∙]+(?![0-9A-Za-z])")
_WS_RE = re.compile(r"\s+")
_BARE_PUNCT_RE = re.compile(r"[。、！？!?…「」『』()（）・,.:;~〜\"'“”]")
_WIDE_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")
_THOUSANDS_RE = re.compile(r"(?<=\d)[,、](?=\d{3}(?!\d))")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")
_COUNT_RE = re.compile(r"\s*([×xX✕✖＊*+＋])\s*([0-9０-９]{1,6})\s*$")
_PERCENT_SUFFIX_RE = re.compile(r"\s*([0-9０-９]{1,3}(?:\.[0-9０-９]{1,2})?)\s*[%％]\s*$")
_JP_CHAR_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")

_KEY_PROMPT_RE = re.compile(
    r"(?:MainInput|GamepadUI|UI|RealTime[A-Za-z]+|Page[A-Za-z]+|KiBo[A-Za-z]+|(?<![A-Za-z])[A-Z][a-z]+Input)"
    r"/(?P<action>[A-Z][A-Za-z_]*)(?:\{n\}|[0-9]+)?"
)
_CAMEL_RE = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")

_DRIVE_FILE_RE = re.compile(r"/file/(?:u/\d+/)?d/([A-Za-z0-9_-]+)")
_DRIVE_FOLDER_RE = re.compile(r"/folders/([A-Za-z0-9_-]+)")
_DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_DRIVE_ENTRY_RE = re.compile(
    r'id="entry-([A-Za-z0-9_-]+)".*?class="flip-entry-title">([^<]*)<',
    re.S,
)
_DB_FILE_RE = re.compile(
    r"([a-z0-9][a-z0-9_-]*)\.([A-Za-z]{2,3}(?:-[A-Za-z0-9]{1,8})*)\.(.+)\.sqlite",
    re.I,
)
DRIVE_FOLDER_VIEW = "https://drive.google.com/embeddedfolderview?id={id}"
DRIVE_DOWNLOAD = "https://drive.usercontent.google.com/download?id={id}&export=download&confirm=t"

_CLEAN_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    k TEXT PRIMARY KEY,
    v TEXT
);
CREATE TABLE IF NOT EXISTS lines (
    key TEXT PRIMARY KEY,
    source_text TEXT NOT NULL,
    speaker TEXT,
    screen_type TEXT NOT NULL DEFAULT 'dialogue',
    is_template INTEGER NOT NULL DEFAULT 0,
    translation TEXT,
    tier TEXT NOT NULL DEFAULT 'machine',
    source TEXT NOT NULL DEFAULT 'batch'
);
CREATE TABLE IF NOT EXISTS names (
    source TEXT PRIMARY KEY,
    translation TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'term',
    notes TEXT
);
"""

_LIVE_CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS live_cache (
    key TEXT PRIMARY KEY,
    source_text TEXT NOT NULL,
    translation TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'live',
    updated_at REAL NOT NULL
);
"""

_LEARNED_MEMORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS user_overrides (
    key TEXT PRIMARY KEY,
    bare_key TEXT NOT NULL,
    source_text TEXT NOT NULL,
    translation TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ocr_fixes (
    raw_key TEXT PRIMARY KEY,
    raw_text TEXT NOT NULL,
    matched_key TEXT NOT NULL,
    translation TEXT NOT NULL,
    hit_count INTEGER NOT NULL DEFAULT 1,
    updated_at REAL NOT NULL
);
"""
MAX_OCR_FIX_ROWS = 5000
MAX_OCR_FIX_PRUNE_BUFFER = 400
LEARNED_FIX_SCHEMA_VERSION = 2
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?])")
_CHAPTER_NUMERAL_RE = re.compile(r"[・･\-－:：]\s*([一二三四五六七八九十百序前後上下甲乙丙丁\d]+)\s*$")
_LEADING_DIGIT_NOISE_RE = re.compile(r"^[0-9０-９・•◆◇\-_=+ー〜~.]+")
_REAL_UNIT_AFTER_DIGIT_RE = re.compile(
    r"^[0-9０-９]+\s*(?:秒|分|時間|日|個|回|枚|本|体|人|%|％|m|M|km|Lv|LV)"
)


def _extract_chapter_suffix(text: str) -> str:
    """Extract trailing chapter/part numeral after '・'/'-'/'：' from raw pre-folded text."""
    m = _CHAPTER_NUMERAL_RE.search((text or "").strip())
    return m.group(1) if m else ""


def _has_mismatched_chapter_suffix(suf_a: str, suf_b: str) -> bool:
    """Return True when both texts end in explicit chapter/part suffixes that differ (e.g. 三 vs 序)."""
    return bool(suf_a) and bool(suf_b) and suf_a != suf_b


def normalize_text(text: str) -> str:
    """Light normalization keeping readable text (NFKC, strip whitespace, collapse ellipses)."""
    if not text:
        return ""
    t = unicodedata.normalize("NFKC", str(text))
    t = _WS_RE.sub("", t)
    t = _ELLIPSIS_RE.sub("…", t)
    return t


def normalize_key(text: str) -> str:
    """Lossy normalization for stable OCR-to-database matching."""
    t = normalize_text(text)
    if not t:
        return ""
    t = t.translate(_PUNCT)
    t = t.translate(_SMALL_KANA)
    t = t.translate(_CONFUSABLES)
    t = _DOTS_RE.sub("…", t)
    return t


def fold_key(key: str) -> str:
    """Fold voiced/semi-voiced marks and common katakana look-alikes (ソ/ン, シ/ツ, り/リ)."""
    return key.translate(_LOOKALIKES) if key else ""


def bare_key(key: str) -> str:
    """Fold look-alikes and strip punctuation for fuzzy/prefix matching."""
    return _BARE_PUNCT_RE.sub("", fold_key(key)) if key else ""


# ---------------------------------------------------------------------------
# Templates, counts, and key-prompt formatting
# ---------------------------------------------------------------------------


@dataclass
class Templated:
    key: str
    values: List[str] = field(default_factory=list)
    player: Optional[str] = None

    @property
    def is_template(self) -> bool:
        return "{n}" in self.key or "{player}" in self.key


def templatize(text: str, player_name: Optional[str] = None) -> Templated:
    """Normalize text into a lookup key with ``{player}`` and ``{n}`` placeholders."""
    key = normalize_key(text)
    if not key:
        return Templated(key="")

    matched_player: Optional[str] = None
    clean_player = (player_name or "").strip()
    if clean_player:
        norm_player = normalize_key(clean_player)
        if norm_player:
            if norm_player in key:
                key = key.replace(norm_player, "{player}")
                matched_player = clean_player
            elif re.search(r"[A-Za-z]", norm_player):
                replaced, count = re.subn(re.escape(norm_player), "{player}", key, flags=re.I)
                if count:
                    key = replaced
                    matched_player = clean_player

    # Collapse thousands separators like 1,000 -> 1000 so it becomes a single {n}
    key = _THOUSANDS_RE.sub("", key)
    values = _NUMBER_RE.findall(key)
    if values:
        key = _NUMBER_RE.sub("{n}", key)
    return Templated(key=key, values=values, player=matched_player)


def fill_template(
    translation: str,
    templated: Templated,
    player_fallback: str = "you",
) -> str:
    """Fill ``{n}``, ``{s}``, and ``{player}`` placeholders in a matched translation string."""
    if not translation:
        return ""
    out = translation
    if "{player}" in out:
        out = out.replace("{player}", templated.player or player_fallback)
    if templated.values and ("{n}" in out or "{s}" in out):
        vals = iter(templated.values)
        out = re.sub(r"\{[ns]\}", lambda m: next(vals, m.group(0)), out)
    return out


def _has_unfilled_placeholders(translation: str, templated: Templated) -> bool:
    """Return True if a template translation requires more {n}/{s} slots than OCR extracted."""
    needed = len(re.findall(r"\{[ns]\}", translation or ""))
    return needed > len(templated.values)


def strip_count_suffix(text: str) -> Tuple[str, str]:
    """Split trailing item count/percentage suffixes such as ``繊維×2``, ``強化+5``, or ``探索度53%``.

    Returns ``(base_text, formatted_suffix)``.
    """
    if not text:
        return "", ""
    m = _COUNT_RE.search(text)
    if m:
        base = text[: m.start()].strip()
        if not base:
            return text, ""
        op = m.group(1)
        digits = m.group(2).translate(_WIDE_DIGITS)
        if op in ("+", "＋"):
            return base, f" +{digits}"
        return base, f" ×{digits}"
    mp = _PERCENT_SUFFIX_RE.search(text)
    if mp:
        base = text[: mp.start()].strip()
        if len(_JP_CHAR_RE.findall(base)) >= 2:
            digits = mp.group(1).translate(_WIDE_DIGITS)
            return base, f" {digits}%"
    return text, ""


_EDGE_NOISE_RE = re.compile(
    r"^[0-9０-９・、。,.!?\-_=+~〜ー/\\|:;'\"()\[\]{}◆◇●○■□▲△▼▽★☆•※►▶→⇒「」『』【】]+|[0-9０-９・、。,.!?\-_=+~〜/\\|:;'\"()\[\]{}◆◇●○■□▲△▼▽★☆•※►▶→⇒「」『』【】]+$"
)
_MISREAD_BANG_ASCII_RE = re.compile(r"(?<=[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]{2})[LIil|｜]+$")
_MISREAD_BANG_HIRA_RE = re.compile(r"(?<=[\u3040-\u309f]{2})[一ー]+$")
_TRIVIAL_SINGLE_KANJI = set("一二三丨｜ノ丶乙十口日第祠祚")


def strip_ocr_edge_noise(text: str) -> str:
    """Strip stray leading/trailing digits, bullets, punctuation, or misread trailing '!' from OCR lines.

    Example: ``"9芽吹の谷へ移動-"`` -> ``"芽吹の谷へ移動"``, ``"ぶるるL"`` -> ``"ぶるる"``.
    Returns ``""`` when nothing meaningful remains or the string is unchanged.
    """
    raw = (text or "").strip()
    if not raw:
        return ""
    cleaned = _EDGE_NOISE_RE.sub("", raw).strip()
    cleaned = _MISREAD_BANG_ASCII_RE.sub("", cleaned).strip()
    cleaned = _MISREAD_BANG_HIRA_RE.sub("", cleaned).strip()
    if not cleaned or cleaned == raw or not _JP_CHAR_RE.search(cleaned):
        return ""
    return cleaned


def is_valid_hud_db_query(text: str) -> bool:
    """Reject stray 1-character kana/symbol OCR fragments on HUD elements (e.g. 'あ', 'ー:').

    Allows 1-character CJK kanji buttons (excluding trivial stroke-like glyphs) and any
    query with 2 or more Japanese characters.
    """
    raw = (text or "").strip()
    if not raw:
        return False
    cleaned = _WS_RE.sub("", raw)
    cleaned = _BARE_PUNCT_RE.sub("", cleaned)
    cleaned = _EDGE_NOISE_RE.sub("", cleaned)
    jp_chars = _JP_CHAR_RE.findall(cleaned)
    if not jp_chars:
        return False
    if len(jp_chars) == 1:
        ch = jp_chars[0]
        return ("\u4e00" <= ch <= "\u9fff") and (ch not in _TRIVIAL_SINGLE_KANJI)
    return True


def format_key_prompts(text: str) -> str:
    """Convert game input action tokens like ``MainInput/MainEvade`` to ``[Evade]``."""
    if not text:
        return text

    out = text
    if "/" in out:
        def _repl(match: re.Match[str]) -> str:
            action = match.group("action")
            for prefix in ("Common_", "Main_", "UI_"):
                if action.startswith(prefix):
                    action = action[len(prefix) :]
            if action.startswith("Main") and len(action) > 4 and action[4].isupper():
                action = action[4:]
            action = action.replace("_", " ").strip()
            action = _CAMEL_RE.sub(" ", action)
            return f"[{action}]"

        out = _KEY_PROMPT_RE.sub(_repl, out)
    return re.sub(r"([A-Za-z0-9])\[", r"\1 [", out)


# ---------------------------------------------------------------------------
# Google Drive & direct URL sync helpers
# ---------------------------------------------------------------------------


def parse_drive_folder_html(
    page_html: str,
    game: str = "azur-promilia",
    lang: str = "en",
) -> Dict[str, Any]:
    """Parse a public Google Drive embedded folder view and pick the newest .sqlite DB."""
    if "flip-entry" not in page_html:
        raise ValueError(
            "Google Drive did not expose the folder listing. "
            "Ensure the folder is shared publicly ('Anyone with the link can view')."
        )

    matches: List[Tuple[str, str, str, str, str]] = []
    for file_id, raw_name in _DRIVE_ENTRY_RE.findall(page_html):
        filename = html.unescape(raw_name).strip()
        m = _DB_FILE_RE.fullmatch(filename)
        if not m:
            continue
        found_game, found_lang, version = m.group(1).lower(), m.group(2).lower(), m.group(3)
        matches.append((found_game, found_lang, version, file_id, filename))

    if not matches:
        raise ValueError(
            "No matching translation database (.sqlite) files were found in the Drive folder."
        )

    target_game = game.strip().lower()
    target_lang = lang.strip().lower()

    candidates = [
        row for row in matches if row[0] == target_game and row[1] == target_lang
    ]
    if not candidates:
        candidates = [
            row
            for row in matches
            if row[0] == target_game and row[1].startswith(target_lang)
        ]
    if not candidates:
        candidates = [row for row in matches if row[1] == target_lang]
    if not candidates:
        available = sorted({f"{r[0]}.{r[1]}.{r[2]}" for r in matches})
        raise ValueError(
            f"No database found for game='{game}' lang='{lang}'. Available: {', '.join(available[:6])}"
        )

    # Pick lexicographically newest version (e.g. 2026.11.30 > 2026.11.25)
    candidates.sort(key=lambda r: (r[2], r[4]), reverse=True)
    best_game, best_lang, best_version, best_id, best_name = candidates[0]
    return {
        "game": best_game,
        "lang": best_lang,
        "version": best_version,
        "file_id": best_id,
        "filename": best_name,
        "download_url": DRIVE_DOWNLOAD.format(id=best_id),
    }


def _http_get_bytes(url: str, timeout: float = 20.0, max_bytes: int = 4 * 1024 * 1024) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("Response exceeded maximum allowed size.")
    return data


def resolve_database_url(
    url: str,
    game: str = "azur-promilia",
    lang: str = "en",
    timeout: float = 20.0,
) -> Tuple[str, str]:
    """Resolve a Drive folder, Drive file, Dropbox link, or direct URL into (download_url, filename)."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("Database URL cannot be empty.")

    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Only http:// and https:// URLs are supported.")

    host = parsed.netloc.lower()
    if host in ("drive.google.com", "docs.google.com"):
        folder_m = _DRIVE_FOLDER_RE.search(parsed.path)
        if folder_m:
            folder_id = folder_m.group(1)
            view_html = _http_get_bytes(
                DRIVE_FOLDER_VIEW.format(id=folder_id), timeout=timeout
            ).decode("utf-8", errors="replace")
            picked = parse_drive_folder_html(view_html, game=game, lang=lang)
            return picked["download_url"], picked["filename"]

        file_m = _DRIVE_FILE_RE.search(parsed.path)
        query = urllib.parse.parse_qs(parsed.query)
        file_id = file_m.group(1) if file_m else (query.get("id") or [""])[0]
        if file_id and _DRIVE_ID_RE.fullmatch(file_id):
            dl_url = DRIVE_DOWNLOAD.format(id=file_id)
            rk = (query.get("resourcekey") or [""])[0]
            if rk:
                dl_url += f"&resourcekey={urllib.parse.quote(rk)}"
            return dl_url, f"{game}.{lang}.drive.sqlite"

    if host in ("dropbox.com", "www.dropbox.com"):
        q = urllib.parse.parse_qs(parsed.query)
        q["dl"] = ["1"]
        new_query = urllib.parse.urlencode(q, doseq=True)
        dl_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, new_query, ""))
        name = Path(parsed.path).name or f"{game}.{lang}.sqlite"
        if not name.lower().endswith(".sqlite"):
            name = f"{name}.sqlite"
        return dl_url, name

    name = Path(parsed.path).name or f"{game}.{lang}.sqlite"
    if not name.lower().endswith(".sqlite"):
        name = f"{game}.{lang}.sqlite"
    return cleaned, name


# ---------------------------------------------------------------------------
# Safe SQLite sanitizer (treats downloaded DBs as untrusted data only)
# ---------------------------------------------------------------------------


def _clean_text(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = str(val)
    if len(s) > MAX_TEXT_LEN:
        s = s[:MAX_TEXT_LEN]
    return s


def _clean_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def sanitize_sqlite_file(src_path: Path, dst_path: Path) -> Dict[str, Any]:
    """Validate and copy ONLY plain text/int values from an untrusted SQLite DB into a clean DB.

    No foreign views, triggers, or virtual tables are copied or executed.
    """
    src_path = Path(src_path)
    dst_path = Path(dst_path)

    if not src_path.exists():
        raise ValueError("Source SQLite file does not exist.")
    size = src_path.stat().st_size
    if size < 16 or size > MAX_DB_BYTES:
        raise ValueError(
            f"Database file size ({size} bytes) is invalid or exceeds {MAX_DB_BYTES // (1024 * 1024)} MB."
        )
    with src_path.open("rb") as fh:
        header = fh.read(16)
    if header != SQLITE_HEADER:
        raise ValueError(
            "File is not a valid SQLite database (might be an HTML warning page or wrong file type)."
        )

    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".lexilens_db_", suffix=".sqlite", dir=str(dst_path.parent))
    os.close(tmp_fd)
    tmp_dst = Path(tmp_name)

    line_count = 0
    name_count = 0
    src_conn: Optional[sqlite3.Connection] = None
    dst_conn: Optional[sqlite3.Connection] = None

    try:
        uri = f"file:{urllib.parse.quote(str(src_path.resolve()))}?mode=ro"
        src_conn = sqlite3.connect(uri, uri=True, timeout=10.0)
        src_conn.row_factory = sqlite3.Row

        chk = src_conn.execute("PRAGMA integrity_check").fetchone()
        if not chk or str(chk[0]).lower() != "ok":
            raise ValueError("SQLite integrity check failed; the database file appears damaged.")

        tables = {
            str(r[0])
            for r in src_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "lines" not in tables:
            raise ValueError("SQLite file does not contain a required 'lines' table.")

        dst_conn = sqlite3.connect(str(tmp_dst), timeout=10.0)
        dst_conn.executescript(_CLEAN_SCHEMA)

        # Copy meta table if present
        if "meta" in tables:
            meta_cols = {
                str(r[1]) for r in src_conn.execute("PRAGMA table_info(meta)").fetchall()
            }
            if {"k", "v"}.issubset(meta_cols):
                rows = [
                    (_clean_text(r["k"]), _clean_text(r["v"]))
                    for r in src_conn.execute("SELECT k, v FROM meta").fetchall()
                    if r["k"] is not None
                ]
                dst_conn.executemany(
                    "INSERT OR REPLACE INTO meta (k, v) VALUES (?, ?)", rows
                )

        # Copy lines table (defensively handling optional columns)
        line_cols = {
            str(r[1]) for r in src_conn.execute("PRAGMA table_info(lines)").fetchall()
        }
        if "key" not in line_cols and "source_text" not in line_cols:
            raise ValueError("The 'lines' table lacks both 'key' and 'source_text' columns.")

        sel_key = "key" if "key" in line_cols else "source_text"
        sel_src = "source_text" if "source_text" in line_cols else "key"
        sel_spk = "speaker" if "speaker" in line_cols else "NULL"
        sel_stype = "screen_type" if "screen_type" in line_cols else "'dialogue'"
        sel_tmpl = "is_template" if "is_template" in line_cols else "0"
        sel_tr = "translation" if "translation" in line_cols else "NULL"
        sel_tier = "tier" if "tier" in line_cols else "'machine'"
        sel_origin = "source" if "source" in line_cols else "'import'"

        cur = src_conn.execute(
            f"SELECT {sel_key} AS key, {sel_src} AS source_text, {sel_spk} AS speaker, "
            f"{sel_stype} AS screen_type, {sel_tmpl} AS is_template, {sel_tr} AS translation, "
            f"{sel_tier} AS tier, {sel_origin} AS source FROM lines"
        )
        batch: List[Tuple[Any, ...]] = []
        for row in cur:
            k = _clean_text(row["key"])
            src_txt = _clean_text(row["source_text"]) or k
            tr = _clean_text(row["translation"])
            if not k or not src_txt:
                continue
            tier = str(row["tier"] or "machine").lower()
            if tier not in _TIER_RANK:
                tier = "machine"
            batch.append(
                (
                    k,
                    src_txt,
                    _clean_text(row["speaker"]),
                    _clean_text(row["screen_type"]) or "dialogue",
                    1 if _clean_int(row["is_template"]) else 0,
                    tr,
                    tier,
                    _clean_text(row["source"]) or "import",
                )
            )
            if len(batch) >= 2000:
                dst_conn.executemany(
                    "INSERT OR REPLACE INTO lines "
                    "(key, source_text, speaker, screen_type, is_template, translation, tier, source) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    batch,
                )
                line_count += len(batch)
                batch.clear()
        if batch:
            dst_conn.executemany(
                "INSERT OR REPLACE INTO lines "
                "(key, source_text, speaker, screen_type, is_template, translation, tier, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                batch,
            )
            line_count += len(batch)

        # Copy names table if present
        if "names" in tables:
            name_cols = {
                str(r[1]) for r in src_conn.execute("PRAGMA table_info(names)").fetchall()
            }
            if {"source", "translation"}.issubset(name_cols):
                sel_ntype = "type" if "type" in name_cols else "'term'"
                sel_notes = "notes" if "notes" in name_cols else "NULL"
                nrows = []
                for r in src_conn.execute(
                    f"SELECT source, translation, {sel_ntype} AS type, {sel_notes} AS notes FROM names"
                ).fetchall():
                    s_val = _clean_text(r["source"])
                    t_val = _clean_text(r["translation"])
                    if s_val and t_val:
                        nrows.append(
                            (
                                s_val,
                                t_val,
                                _clean_text(r["type"]) or "term",
                                _clean_text(r["notes"]),
                            )
                        )
                if nrows:
                    dst_conn.executemany(
                        "INSERT OR REPLACE INTO names (source, translation, type, notes) VALUES (?, ?, ?, ?)",
                        nrows,
                    )
                    name_count = len(nrows)

        dst_conn.commit()
        dst_conn.close()
        dst_conn = None
        src_conn.close()
        src_conn = None

        os.replace(tmp_dst, dst_path)
        return {"lines": line_count, "names": name_count, "path": str(dst_path)}
    except Exception:
        if src_conn is not None:
            try:
                src_conn.close()
            except Exception:
                pass
        if dst_conn is not None:
            try:
                dst_conn.close()
            except Exception:
                pass
        if tmp_dst.exists():
            try:
                tmp_dst.unlink()
            except Exception:
                pass
        raise


# ---------------------------------------------------------------------------
# Runtime Translation Database & Optional Live Translator Manager
# ---------------------------------------------------------------------------


def _should_replace(existing_tier: str, new_tier: str) -> bool:
    return _TIER_RANK.get(new_tier, 0) >= _TIER_RANK.get(existing_tier, 0)


class TranslationDBManager:
    """Thread-safe lookup engine over an optional sanitized SQLite translation DB
    plus an optional live translator fallback (Ollama / OpenAI-compatible / DeepL).
    """

    def __init__(
        self,
        data_dir: Path,
        config_path: Optional[Path] = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = Path(config_path) if config_path else (self.data_dir.parent / "translator_config.json")
        self.live_cache_path = self.data_dir / "live_cache.sqlite"
        self.learned_memory_path = self.data_dir / "learned_memory.sqlite"
        self.active_pointer_path = self.data_dir / "active_db.txt"

        self._lock = threading.RLock()
        self._active_db_path: Optional[Path] = None
        self._active_db_name: str = ""
        self._line_count: int = 0
        self._name_count: int = 0

        # In-memory lookup indexes
        self._exact_map: Dict[str, Tuple[str, str, Optional[str]]] = {}
        self._literal_map: Dict[str, Tuple[str, str, Optional[str]]] = {}
        self._folded_map: Dict[str, Tuple[str, str, Optional[str]]] = {}
        self._bare_map: Dict[str, Tuple[str, str, Optional[str]]] = {}
        self._bare_sorted_keys: List[str] = []
        self._length_buckets: Dict[int, List[Tuple[str, str, str]]] = {}
        self._folded_chapter_suffix: Dict[str, str] = {}
        self._bare_chapter_suffix: Dict[str, str] = {}
        self._trigram_entries: List[Tuple[str, str, str]] = []
        self._trigram_index: Dict[str, List[int]] = {}
        self._names_map: Dict[str, str] = {}
        self._names_types: Dict[str, str] = {}
        self._names_bare_map: Dict[str, str] = {}
        self._names_bare_types: Dict[str, str] = {}
        self._speaker_bare_set: set[str] = set()
        self._lru: "OrderedDict[str, Optional[Dict[str, Any]]]" = OrderedDict()

        # Self-learning memory (user overrides + auto-learned OCR rescues)
        self._user_overrides_map: Dict[str, Tuple[str, str]] = {}
        self._user_overrides_bare: Dict[str, Tuple[str, str]] = {}
        self._ocr_fixes_map: Dict[str, Tuple[str, str, int]] = {}

        self._live_cache_map: Dict[str, str] = {}
        self._translator_config: Dict[str, Any] = {
            "provider": "none",
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "gemma3:4b",
            "api_key": "",
            "timeout_sec": 6.0,
        }

        self._init_live_cache()
        self._init_learned_memory()
        self._load_translator_config()

    def _init_live_cache(self) -> None:
        try:
            with sqlite3.connect(str(self.live_cache_path), timeout=5.0) as conn:
                conn.executescript(_LIVE_CACHE_SCHEMA)
                rows = conn.execute("SELECT key, translation FROM live_cache").fetchall()
                with self._lock:
                    self._live_cache_map = {str(k): str(v) for k, v in rows if k and v}
        except Exception as exc:
            _LOG.warning("Failed to initialize live_cache.sqlite: %s", exc)

    def _init_learned_memory(self) -> None:
        try:
            with sqlite3.connect(str(self.learned_memory_path), timeout=5.0) as conn:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("PRAGMA synchronous=NORMAL;")
                conn.executescript(_LEARNED_MEMORY_SCHEMA)
                ver_row = conn.execute("PRAGMA user_version").fetchone()
                cur_ver = int(ver_row[0]) if ver_row else 0
                if cur_ver < LEARNED_FIX_SCHEMA_VERSION:
                    conn.execute("DELETE FROM ocr_fixes")
                    conn.execute(f"PRAGMA user_version = {LEARNED_FIX_SCHEMA_VERSION}")
                    conn.commit()
                    _LOG.info(
                        "Upgraded learned_memory.sqlite ocr_fixes schema to v%d (cleared stale cached OCR fixes; user_overrides preserved).",
                        LEARNED_FIX_SCHEMA_VERSION,
                    )
                ov_rows = conn.execute(
                    "SELECT key, bare_key, source_text, translation FROM user_overrides"
                ).fetchall()
                fix_rows = conn.execute(
                    "SELECT raw_key, matched_key, translation, hit_count FROM ocr_fixes"
                ).fetchall()
                with self._lock:
                    self._user_overrides_map = {
                        str(k): (str(src), str(tr))
                        for k, _bk, src, tr in ov_rows
                        if k and tr
                    }
                    self._user_overrides_bare = {
                        str(bk): (str(src), str(tr))
                        for _k, bk, src, tr in ov_rows
                        if bk and tr
                    }
                    self._ocr_fixes_map = {
                        str(rk): (str(mk), str(tr), max(1, int(cnt)))
                        for rk, mk, tr, cnt in fix_rows
                        if rk
                        and tr
                        and len(bare_key(str(rk))) >= 4
                        and "{n}" not in str(tr)
                        and "{s}" not in str(tr)
                    }
        except Exception as exc:
            _LOG.warning("Failed to initialize learned_memory.sqlite: %s", exc)

    def _load_translator_config(self) -> None:
        if not self.config_path.exists():
            return
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                with self._lock:
                    for k in ("provider", "base_url", "model", "api_key", "timeout_sec"):
                        if k in raw:
                            self._translator_config[k] = raw[k]
        except Exception as exc:
            _LOG.warning("Failed to load translator config: %s", exc)

    def configure_live_translator(
        self,
        provider: str = "none",
        base_url: str = "http://127.0.0.1:11434/v1",
        model: str = "gemma3:4b",
        api_key: Optional[str] = None,
        timeout_sec: float = 6.0,
        clear_api_key: bool = False,
    ) -> Dict[str, Any]:
        """Update and persist optional live translator settings."""
        prov = (provider or "none").strip().lower()
        if prov not in ("none", "openai_compatible", "deepl"):
            raise ValueError("Unsupported translator provider. Use 'none', 'openai_compatible', or 'deepl'.")

        with self._lock:
            new_key = self._translator_config.get("api_key", "")
            if clear_api_key:
                new_key = ""
            elif api_key is not None and api_key != "" and api_key != "***":
                new_key = api_key.strip()

            cfg = {
                "provider": prov,
                "base_url": (base_url or "http://127.0.0.1:11434/v1").strip().rstrip("/"),
                "model": (model or "gemma3:4b").strip(),
                "api_key": new_key,
                "timeout_sec": max(1.0, min(30.0, float(timeout_sec or 6.0))),
            }
            self._translator_config = cfg
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            self.config_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        return self.get_masked_translator_config()

    def get_masked_translator_config(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "provider": self._translator_config.get("provider", "none"),
                "base_url": self._translator_config.get("base_url", "http://127.0.0.1:11434/v1"),
                "model": self._translator_config.get("model", "gemma3:4b"),
                "has_api_key": bool(self._translator_config.get("api_key")),
                "api_key_masked": "***" if self._translator_config.get("api_key") else "",
                "timeout_sec": float(self._translator_config.get("timeout_sec", 6.0)),
            }

    def is_live_enabled(self) -> bool:
        with self._lock:
            return self._translator_config.get("provider", "none") != "none"

    _INTERNAL_DB_FILES = frozenset({"live_cache.sqlite", "learned_memory.sqlite"})

    def _find_default_db(self) -> Optional[Path]:
        if self.active_pointer_path.exists():
            name = self.active_pointer_path.read_text(encoding="utf-8").strip()
            if name:
                p = self.data_dir / name
                if p.exists() and p.name.lower() not in self._INTERNAL_DB_FILES:
                    return p
        sqlite_files = sorted(
            (p for p in self.data_dir.glob("*.sqlite") if p.name.lower() not in self._INTERNAL_DB_FILES),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        return sqlite_files[0] if sqlite_files else None

    def load_active_db(self, db_path: Optional[Path] = None) -> Dict[str, Any]:
        """Load the specified (or most recent active) sanitized SQLite DB into memory."""
        target = Path(db_path) if db_path else self._find_default_db()
        if target is None or not target.exists():
            with self._lock:
                self._active_db_path = None
                self._active_db_name = ""
                self._line_count = 0
                self._name_count = 0
                self._exact_map.clear()
                self._literal_map.clear()
                self._folded_map.clear()
                self._bare_map.clear()
                self._bare_sorted_keys.clear()
                self._length_buckets.clear()
                self._folded_chapter_suffix.clear()
                self._bare_chapter_suffix.clear()
                self._names_map.clear()
                self._names_types.clear()
                self._names_bare_map.clear()
                self._names_bare_types.clear()
                self._speaker_bare_set.clear()
                self._lru.clear()
            return self.get_status()

        exact: Dict[str, Tuple[str, str, Optional[str]]] = {}
        literal: Dict[str, Tuple[str, str, Optional[str]]] = {}
        folded_candidates: Dict[str, List[Tuple[str, str, Optional[str]]]] = {}
        bare_candidates: Dict[str, List[Tuple[str, str, Optional[str]]]] = {}
        buckets: Dict[int, List[Tuple[str, str, str]]] = {}
        folded_chapter_suffix: Dict[str, str] = {}
        bare_chapter_suffix: Dict[str, str] = {}
        names_map: Dict[str, str] = {}
        names_types: Dict[str, str] = {}
        names_bare_map: Dict[str, str] = {}
        names_bare_types: Dict[str, str] = {}
        speaker_bare_set: set[str] = set()
        loaded_lines = 0

        uri = f"file:{urllib.parse.quote(str(target.resolve()))}?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=10.0) as conn:
            conn.row_factory = sqlite3.Row
            tables = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "lines" in tables:
                for row in conn.execute(
                    "SELECT key, source_text, speaker, translation, tier FROM lines"
                ):
                    tr = row["translation"]
                    if not tr:
                        continue
                    tr_s = str(tr).strip()
                    if not tr_s:
                        continue
                    raw_key = str(row["key"] or "").strip()
                    src_txt = str(row["source_text"] or "").strip()
                    spk = str(row["speaker"]).strip() if row["speaker"] else None
                    if spk:
                        sb = bare_key(normalize_key(spk))
                        if len(sb) >= 2:
                            speaker_bare_set.add(sb)
                    tier = str(row["tier"] or "machine").lower()
                    loaded_lines += 1

                    chap_suf = _extract_chapter_suffix(src_txt or raw_key)
                    # Re-normalize key while preserving {n}/{player} placeholders
                    tmpl_key = self._renorm_template_key(raw_key or src_txt)
                    lit_key = normalize_key(src_txt) if src_txt else tmpl_key

                    if tmpl_key:
                        if tmpl_key not in exact or _should_replace(exact[tmpl_key][1], tier):
                            exact[tmpl_key] = (tr_s, tier, spk)
                        fk = fold_key(tmpl_key)
                        folded_candidates.setdefault(fk, []).append((tr_s, tier, spk))
                        if chap_suf:
                            prev_fs = folded_chapter_suffix.get(fk)
                            if prev_fs is None:
                                folded_chapter_suffix[fk] = chap_suf
                            elif prev_fs != chap_suf:
                                folded_chapter_suffix[fk] = ""
                        bk = bare_key(tmpl_key)
                        if bk:
                            bare_candidates.setdefault(bk, []).append((tr_s, tier, spk))
                            if chap_suf:
                                prev_bs = bare_chapter_suffix.get(bk)
                                if prev_bs is None:
                                    bare_chapter_suffix[bk] = chap_suf
                                elif prev_bs != chap_suf:
                                    bare_chapter_suffix[bk] = ""
                        buckets.setdefault(len(fk), []).append((fk, tr_s, tier))

                    if lit_key:
                        if lit_key not in literal or _should_replace(literal[lit_key][1], tier):
                            literal[lit_key] = (tr_s, tier, spk)

            if "names" in tables:
                name_cols = {
                    str(r[1]).lower()
                    for r in conn.execute("PRAGMA table_info(names)").fetchall()
                }
                has_type_col = "type" in name_cols
                query = "SELECT source, translation, type FROM names" if has_type_col else "SELECT source, translation FROM names"
                for row in conn.execute(query):
                    s_val = str(row["source"] or "").strip()
                    t_val = str(row["translation"] or "").strip()
                    ntype = str(row["type"] or "term").strip().lower() if has_type_col else "term"
                    if not ntype:
                        ntype = "term"
                    if s_val and t_val:
                        nk = normalize_key(s_val)
                        if nk:
                            names_map[nk] = t_val
                            names_types[nk] = ntype
                            bk = bare_key(nk)
                            if bk:
                                names_bare_map[bk] = t_val
                                names_bare_types[bk] = ntype

        # Keep only unambiguous folded/bare entries (single distinct English value)
        folded: Dict[str, Tuple[str, str, Optional[str]]] = {}
        for fk, entries in folded_candidates.items():
            best = max(entries, key=lambda e: _TIER_RANK.get(e[1], 0))
            distinct_en = {e[0].strip().lower() for e in entries}
            if len(distinct_en) == 1:
                folded[fk] = best

        bare: Dict[str, Tuple[str, str, Optional[str]]] = {}
        for bk, entries in bare_candidates.items():
            best = max(entries, key=lambda e: _TIER_RANK.get(e[1], 0))
            distinct_en = {e[0].strip().lower() for e in entries}
            if len(distinct_en) == 1:
                bare[bk] = best

        # Build pruned character-trigram index for rescuing icon-corrupted/truncated OCR lines
        trigram_entries: List[Tuple[str, str, str]] = []
        trigram_index: Dict[str, List[int]] = {}
        for bk, (tr_s, tier, _spk) in bare.items():
            if len(bk) < 4:
                continue
            entry_idx = len(trigram_entries)
            trigram_entries.append((bk, tr_s, tier))
            for tri in {bk[i : i + 3] for i in range(len(bk) - 2)}:
                trigram_index.setdefault(tri, []).append(entry_idx)
        for tri in [k for k, postings in trigram_index.items() if len(postings) > 800]:
            del trigram_index[tri]

        with self._lock:
            self._active_db_path = target
            self._active_db_name = target.name
            self._line_count = loaded_lines
            self._name_count = len(names_map)
            self._exact_map = exact
            self._literal_map = literal
            self._folded_map = folded
            self._bare_map = bare
            self._bare_sorted_keys = sorted(bare.keys())
            self._length_buckets = buckets
            self._folded_chapter_suffix = folded_chapter_suffix
            self._bare_chapter_suffix = bare_chapter_suffix
            self._trigram_entries = trigram_entries
            self._trigram_index = trigram_index
            self._names_map = names_map
            self._names_types = names_types
            self._names_bare_map = names_bare_map
            self._names_bare_types = names_bare_types
            self._speaker_bare_set = speaker_bare_set
            self._lru.clear()

        _LOG.info(
            "Loaded translation DB '%s' (%d lines, %d names, %d trigrams).",
            target.name,
            loaded_lines,
            len(names_map),
            len(trigram_index),
        )
        return self.get_status()

    @staticmethod
    def _renorm_template_key(key: str) -> str:
        """Normalize a stored key while keeping ``{n}``, ``{player}``, ``{s}`` intact."""
        sentinel_n = "\ue000"
        sentinel_p = "\ue001"
        sentinel_s = "\ue002"
        tmp = key.replace("{n}", sentinel_n).replace("{player}", sentinel_p).replace("{s}", sentinel_s)
        tmp = normalize_key(tmp)
        return tmp.replace(sentinel_n, "{n}").replace(sentinel_p, "{player}").replace(sentinel_s, "{s}")

    def _safe_filename(self, name: str) -> str:
        base = Path(name or "custom.sqlite").name
        clean = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._") or "custom.sqlite"
        if not clean.lower().endswith(".sqlite"):
            clean = f"{clean}.sqlite"
        if clean.lower() in self._INTERNAL_DB_FILES:
            clean = f"imported_{clean}"
        return clean

    def install_uploaded_db(self, raw_bytes: bytes, filename: str = "custom.sqlite") -> Dict[str, Any]:
        """Sanitize and activate an uploaded SQLite database."""
        if not raw_bytes:
            raise ValueError("Uploaded database file is empty.")
        safe_name = self._safe_filename(filename)
        tmp_fd, tmp_name = tempfile.mkstemp(prefix=".upload_db_", suffix=".sqlite", dir=str(self.data_dir))
        os.close(tmp_fd)
        tmp_path = Path(tmp_name)
        try:
            tmp_path.write_bytes(raw_bytes)
            dst_path = self.data_dir / safe_name
            stats = sanitize_sqlite_file(tmp_path, dst_path)
            self.active_pointer_path.write_text(safe_name, encoding="utf-8")
            status = self.load_active_db(dst_path)
            return {**status, "imported": stats}
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except Exception:
                    pass

    def download_and_install_db(
        self,
        url: str,
        game: str = "azur-promilia",
        lang: str = "en",
        timeout: float = 45.0,
    ) -> Dict[str, Any]:
        """Resolve URL (Drive folder/file, Dropbox, or direct), download, sanitize, and load."""
        dl_url, suggested_name = resolve_database_url(url, game=game, lang=lang, timeout=min(timeout, 25.0))
        safe_name = self._safe_filename(suggested_name)
        _LOG.info("Downloading translation DB '%s' from %s", safe_name, dl_url)

        tmp_fd, tmp_name = tempfile.mkstemp(prefix=".dl_db_", suffix=".sqlite", dir=str(self.data_dir))
        os.close(tmp_fd)
        tmp_path = Path(tmp_name)
        try:
            req = urllib.request.Request(dl_url, headers={"User-Agent": USER_AGENT})
            total = 0
            with urllib.request.urlopen(req, timeout=timeout) as resp, tmp_path.open("wb") as out:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_DB_BYTES:
                        raise ValueError("Downloaded database exceeds maximum allowed size.")
                    out.write(chunk)
            dst_path = self.data_dir / safe_name
            stats = sanitize_sqlite_file(tmp_path, dst_path)
            self.active_pointer_path.write_text(safe_name, encoding="utf-8")
            status = self.load_active_db(dst_path)
            return {**status, "imported": stats, "downloaded_bytes": total}
        except urllib.error.HTTPError as exc:
            raise ValueError(f"Download failed with HTTP {exc.code}: {exc.reason}") from exc
        except urllib.error.URLError as exc:
            raise ValueError(f"Network error downloading database: {exc.reason}") from exc
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except Exception:
                    pass

    def _lookup_single_in_db(
        self,
        text: str,
        player_name: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        tmpl = templatize(text, player_name=player_name)
        lit = normalize_key(text)
        if not tmpl.key and not lit:
            return None

        # 1. Exact templated key
        hit = self._exact_map.get(tmpl.key)
        if hit:
            return {
                "translation": format_key_prompts(fill_template(hit[0], tmpl)),
                "match_kind": "exact",
                "score": 1.0,
                "source": "db",
            }

        # 2. Exact literal normalized key
        hit = self._literal_map.get(lit)
        if hit:
            return {
                "translation": format_key_prompts(hit[0]),
                "match_kind": "literal",
                "score": 1.0,
                "source": "db",
            }

        # 3. Folded look-alikes (voiced marks, ソ/ン, シ/ツ)
        fk = fold_key(tmpl.key)
        hit = self._folded_map.get(fk)
        if hit:
            return {
                "translation": format_key_prompts(fill_template(hit[0], tmpl)),
                "match_kind": "folded",
                "score": 0.98,
                "source": "db",
            }

        # 4. Bare key (punctuation stripped)
        bk = bare_key(tmpl.key)
        if bk:
            has_kanji_bk = bool(re.search(r"[\u3400-\u4dbf\u4e00-\u9fff]", bk))
            if len(bk) >= 3 or has_kanji_bk:
                hit = self._bare_map.get(bk)
                if hit and not _has_unfilled_placeholders(hit[0], tmpl):
                    return {
                        "translation": format_key_prompts(fill_template(hit[0], tmpl)),
                        "match_kind": "bare",
                        "score": 0.96,
                        "source": "db",
                    }

        # 5. Unambiguous prefix match (for typing-out dialogue lines)
        if bk and len(bk) >= 4 and self._bare_sorted_keys:
            import bisect

            raw_stripped = (text or "").rstrip()
            ends_sentence = raw_stripped.endswith(("。", "！", "？", "!", "?"))
            if ends_sentence and len(bk) <= 12:
                max_cand_len = len(bk) + 2
            elif len(bk) <= 5:
                max_cand_len = len(bk) + 3
            elif len(bk) <= 9:
                max_cand_len = int(len(bk) * 1.8) + 2
            else:
                max_cand_len = max(int(len(bk) * 3.5), len(bk) + 16)

            idx = bisect.bisect_left(self._bare_sorted_keys, bk)
            prefix_en = set()
            chosen: Optional[Tuple[str, str, Optional[str]]] = None
            checked = 0
            while idx < len(self._bare_sorted_keys) and checked < PREFIX_LIMIT:
                cand_k = self._bare_sorted_keys[idx]
                if not cand_k.startswith(bk):
                    break
                if len(cand_k) > max_cand_len:
                    checked += 1
                    idx += 1
                    continue
                entry = self._bare_map[cand_k]
                if _has_unfilled_placeholders(entry[0], tmpl):
                    checked += 1
                    idx += 1
                    continue
                prefix_en.add(entry[0].strip().lower())
                chosen = entry
                checked += 1
                idx += 1
            if chosen is not None and len(prefix_en) == 1:
                return {
                    "translation": format_key_prompts(fill_template(chosen[0], tmpl)),
                    "match_kind": "prefix",
                    "score": 0.92,
                    "source": "db",
                }

        # 6. Pure-Python fuzzy lookup (difflib.SequenceMatcher on bounded buckets)
        has_kanji = bool(re.search(r"[\u3400-\u4dbf\u4e00-\u9fff]", fk))
        if len(fk) >= (4 if has_kanji else 5) and self._length_buckets:
            lo = max(3, int(len(fk) * 0.75))
            hi = int(len(fk) * 1.25) + 1
            first_ch = fk[0]
            last_ch = fk[-1]
            candidates: List[Tuple[str, str, str]] = []
            for length in range(lo, hi + 1):
                for entry in self._length_buckets.get(length, ()):
                    ek = entry[0]
                    if ek and (ek[0] == first_ch or ek[-1] == last_ch):
                        candidates.append(entry)
                        if len(candidates) >= FUZZY_CANDIDATE_LIMIT:
                            break
                if len(candidates) >= FUZZY_CANDIDATE_LIMIT:
                    break

            query_chap = _extract_chapter_suffix(text)
            best_ratio = 0.0
            best_entry: Optional[Tuple[str, str, str]] = None
            for ek, tr_s, tier in candidates:
                if _has_unfilled_placeholders(tr_s, tmpl):
                    continue
                if query_chap and _has_mismatched_chapter_suffix(query_chap, self._folded_chapter_suffix.get(ek, "")):
                    continue
                sm = difflib.SequenceMatcher(None, fk, ek)
                if sm.quick_ratio() < FUZZY_MIN_RATIO:
                    continue
                ratio = sm.ratio()
                if ratio >= FUZZY_MIN_RATIO and (
                    ratio > best_ratio
                    or (
                        abs(ratio - best_ratio) < 1e-6
                        and best_entry is not None
                        and _TIER_RANK.get(tier, 0) > _TIER_RANK.get(best_entry[2], 0)
                    )
                ):
                    best_ratio = ratio
                    best_entry = (ek, tr_s, tier)

            if best_entry is not None:
                return {
                    "translation": format_key_prompts(fill_template(best_entry[1], tmpl)),
                    "match_kind": "fuzzy",
                    "score": round(best_ratio, 3),
                    "source": "db",
                }

        return None

    def _lookup_trigram_in_db(
        self,
        text: str,
        player_name: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Rescue icon-prefixed or edge-truncated OCR lines via character-trigram overlap."""
        if not self._trigram_index:
            return None
        tmpl = templatize(text, player_name=player_name)
        bk = bare_key(tmpl.key)
        if len(bk) < 5:
            return None

        unique_tris = list({bk[i : i + 3] for i in range(len(bk) - 2)})
        active_tris = [t for t in unique_tris if t in self._trigram_index]
        if not active_tris:
            return None

        counts: Counter[int] = Counter()
        for tri in active_tris:
            for entry_idx in self._trigram_index[tri]:
                counts[entry_idx] += 1

        query_chap = _extract_chapter_suffix(text)
        is_long_line = len(bk) >= 18
        min_hits = max(2, len(active_tris) // (4 if is_long_line else 3))
        best_score = 0.0
        best_rank = -1
        best_len_diff = 999999
        best_tr: Optional[str] = None
        best_len_ratio = 1.0

        for entry_idx, hit_count in counts.most_common(40):
            if hit_count < min_hits:
                break
            cand_bk, tr_s, tier = self._trigram_entries[entry_idx]
            if _has_unfilled_placeholders(tr_s, tmpl):
                continue
            if query_chap and _has_mismatched_chapter_suffix(query_chap, self._bare_chapter_suffix.get(cand_bk, "")):
                continue
            sm = difflib.SequenceMatcher(None, bk, cand_bk)
            full_ratio = sm.ratio()
            longest = sm.find_longest_match(0, len(bk), 0, len(cand_bk)).size
            matched = sum(block.size for block in sm.get_matching_blocks())
            shorter = min(len(bk), len(cand_bk))
            longer = max(len(bk), len(cand_bk))

            score = 0.0
            if full_ratio >= (0.64 if is_long_line else 0.72):
                score = full_ratio
            elif (
                longest >= 5
                and shorter > 0
                and (matched / shorter) >= 0.72
                and (longest / shorter) >= 0.55
                and longer <= shorter * 2.2
            ):
                score = 0.68 + 0.30 * (matched / shorter) - 0.04 * ((longer - shorter) / max(1, longer))
            elif (
                is_long_line
                and longest >= 4
                and shorter >= 14
                and (matched / shorter) >= 0.66
                and (longest / shorter) >= 0.25
                and longer <= shorter * 1.65
            ):
                score = 0.62 + 0.28 * (matched / shorter) - 0.04 * ((longer - shorter) / max(1, longer))

            if score <= 0.0:
                continue
            tier_rank = _TIER_RANK.get(tier, 0)
            len_diff = abs(len(cand_bk) - len(bk))
            if (
                score > best_score + 1e-6
                or (abs(score - best_score) <= 1e-6 and tier_rank > best_rank)
                or (abs(score - best_score) <= 1e-6 and tier_rank == best_rank and len_diff < best_len_diff)
            ):
                best_score = score
                best_rank = tier_rank
                best_len_diff = len_diff
                best_tr = tr_s
                best_len_ratio = len(cand_bk) / max(1, len(bk))

        if best_tr is None:
            return None
        return {
            "translation": format_key_prompts(fill_template(best_tr, tmpl)),
            "match_kind": "trigram",
            "score": round(best_score, 3),
            "length_ratio": round(best_len_ratio, 3),
            "source": "db",
        }

    def _lookup_multi_sentence_in_db(
        self,
        text: str,
        player_name: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Split multi-sentence blocks on terminal punctuation and join distinct DB translations."""
        raw = (text or "").strip()
        if not raw or not (self._exact_map or self._literal_map):
            return None
        parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(raw) if p.strip()]
        clauses: List[Tuple[str, int]] = []
        for part in parts:
            cleaned = strip_ocr_edge_noise(part) or part
            jp_len = len(_JP_CHAR_RE.findall(cleaned))
            if jp_len >= 4:
                clauses.append((part, jp_len))
        if not (2 <= len(clauses) <= 4):
            return None

        total_jp = sum(jl for _, jl in clauses)
        if total_jp <= 0:
            return None

        distinct_translations: List[str] = []
        seen_norms: List[str] = []
        matched_jp = 0
        matched_count = 0
        for clause, jp_len in clauses:
            hit = self._lookup_single_in_db(clause, player_name=player_name)
            if hit is None:
                c_trim = strip_ocr_edge_noise(clause)
                if c_trim:
                    hit = self._lookup_single_in_db(c_trim, player_name=player_name)
                if hit is None:
                    hit = self._lookup_trigram_in_db(c_trim or clause, player_name=player_name)
            if hit is not None and hit.get("translation"):
                tr_txt = str(hit["translation"]).strip()
                tr_norm = re.sub(r"\s+", " ", tr_txt).lower()
                if not tr_norm:
                    continue
                matched_jp += jp_len
                matched_count += 1
                is_dup = False
                replace_idx: Optional[int] = None
                for i, prev_norm in enumerate(seen_norms):
                    if tr_norm == prev_norm:
                        is_dup = True
                        break
                    if len(tr_norm) >= 12 and tr_norm in prev_norm:
                        is_dup = True
                        break
                    if len(prev_norm) >= 12 and prev_norm in tr_norm:
                        replace_idx = i
                        break
                if is_dup:
                    continue
                if replace_idx is not None:
                    distinct_translations[replace_idx] = tr_txt
                    seen_norms[replace_idx] = tr_norm
                else:
                    distinct_translations.append(tr_txt)
                    seen_norms.append(tr_norm)

        if matched_count < 2 or (matched_jp / total_jp) < 0.70 or not distinct_translations:
            return None
        if len(distinct_translations) == 1:
            return {
                "translation": format_key_prompts(distinct_translations[0]),
                "match_kind": "trigram",
                "score": 0.88,
                "source": "db",
            }
        joined = " ".join(t for t in distinct_translations if t).strip()
        if not joined:
            return None
        return {
            "translation": format_key_prompts(joined),
            "match_kind": "multi_sentence",
            "score": 0.90,
            "source": "db",
        }

    def _record_ocr_fix_locked(self, raw_text: str, match_kind: str, translation: str) -> None:
        raw_key = normalize_key(raw_text)
        if not raw_key or len(raw_key) < 4 or len(bare_key(raw_key)) < 4 or not translation:
            return
        if "{n}" in translation or "{s}" in translation:
            return
        if raw_key in self._user_overrides_map:
            return
        prev = self._ocr_fixes_map.get(raw_key)
        hit_count = (prev[2] + 1) if prev else 1
        self._ocr_fixes_map[raw_key] = (match_kind, translation, hit_count)
        now = time.time()
        try:
            with sqlite3.connect(str(self.learned_memory_path), timeout=5.0) as conn:
                conn.execute("PRAGMA synchronous=NORMAL;")
                conn.execute(
                    "INSERT OR REPLACE INTO ocr_fixes (raw_key, raw_text, matched_key, translation, hit_count, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (raw_key, raw_text[:MAX_TEXT_LEN], match_kind[:64], translation[:MAX_TEXT_LEN], hit_count, now),
                )
                if len(self._ocr_fixes_map) > MAX_OCR_FIX_ROWS + MAX_OCR_FIX_PRUNE_BUFFER:
                    conn.execute(
                        "DELETE FROM ocr_fixes WHERE raw_key NOT IN ("
                        "SELECT raw_key FROM ocr_fixes ORDER BY hit_count DESC, updated_at DESC LIMIT ?"
                        ")",
                        (MAX_OCR_FIX_ROWS,),
                    )
                    kept = {
                        str(r[0])
                        for r in conn.execute("SELECT raw_key FROM ocr_fixes").fetchall()
                    }
                    self._ocr_fixes_map = {k: v for k, v in self._ocr_fixes_map.items() if k in kept}
                conn.commit()
        except Exception as exc:
            _LOG.warning("Failed to record learned OCR fix: %s", exc)

    def save_user_override(self, source_text: str, translation: str) -> Dict[str, Any]:
        """Save or update a permanent personal translation override (highest priority)."""
        src = (source_text or "").strip()
        tr = (translation or "").strip()
        if not src:
            raise ValueError("Source Japanese text cannot be empty.")
        if not tr:
            raise ValueError("Translation text cannot be empty.")
        nk = normalize_key(src)
        bk = bare_key(nk)
        if not nk:
            raise ValueError("Source text has no usable characters.")
        now = time.time()
        with self._lock:
            self._user_overrides_map[nk] = (src, tr)
            if bk:
                self._user_overrides_bare[bk] = (src, tr)
            self._lru.clear()
        try:
            with sqlite3.connect(str(self.learned_memory_path), timeout=5.0) as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO user_overrides (key, bare_key, source_text, translation, updated_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (nk, bk, src[:MAX_TEXT_LEN], tr[:MAX_TEXT_LEN], now),
                )
                conn.commit()
        except Exception as exc:
            _LOG.warning("Failed to save user override: %s", exc)
        return {
            "key": nk,
            "source_text": src,
            "translation": tr,
            "updated_at": now,
        }

    def delete_user_override(self, source_text: str) -> bool:
        """Delete a personal translation override by source text."""
        nk = normalize_key(source_text or "")
        if not nk:
            return False
        bk = bare_key(nk)
        with self._lock:
            existed = self._user_overrides_map.pop(nk, None) is not None
            if bk and bk in self._user_overrides_bare:
                self._user_overrides_bare.pop(bk, None)
                existed = True
            self._lru.clear()
        try:
            with sqlite3.connect(str(self.learned_memory_path), timeout=5.0) as conn:
                conn.execute("DELETE FROM user_overrides WHERE key = ? OR (bare_key = ? AND bare_key != '')", (nk, bk))
                conn.commit()
        except Exception as exc:
            _LOG.warning("Failed to delete user override: %s", exc)
        return existed

    def list_user_overrides(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [
                {"key": k, "source_text": src, "translation": tr}
                for k, (src, tr) in sorted(self._user_overrides_map.items())
            ]

    def lookup(self, text: str, player_name: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Look up a Japanese OCR line across overrides, learned OCR fixes, DB, and live cache."""
        raw = (text or "").strip()
        if not raw:
            return None

        cache_key = f"{raw}\x00{player_name or ''}"
        norm_raw = normalize_key(raw)
        with self._lock:
            if cache_key in self._lru:
                self._lru.move_to_end(cache_key)
                return self._lru[cache_key]

            # 1. Personal user overrides (highest priority)
            if norm_raw:
                ov = self._user_overrides_map.get(norm_raw)
                if ov is None:
                    bk_raw = bare_key(norm_raw)
                    if bk_raw:
                        ov = self._user_overrides_bare.get(bk_raw)
                if ov is not None:
                    ov_res = {
                        "translation": format_key_prompts(ov[1]),
                        "match_kind": "override",
                        "score": 1.0,
                        "source": "override",
                    }
                    self._lru[cache_key] = ov_res
                    if len(self._lru) > LRU_CACHE_SIZE:
                        self._lru.popitem(last=False)
                    return ov_res

            # 2. Auto-learned OCR fix memory (fast exact hit for recurring quirks)
            if norm_raw and norm_raw in self._ocr_fixes_map:
                _mk, fix_tr, _cnt = self._ocr_fixes_map[norm_raw]
                fix_res = {
                    "translation": format_key_prompts(fix_tr),
                    "match_kind": "learned_ocr",
                    "score": 0.99,
                    "source": "db",
                }
                self._lru[cache_key] = fix_res
                if len(self._lru) > LRU_CACHE_SIZE:
                    self._lru.popitem(last=False)
                return fix_res

            result: Optional[Dict[str, Any]] = None
            trimmed = ""
            if self._exact_map or self._literal_map:
                if _LEADING_DIGIT_NOISE_RE.match(raw) and not _REAL_UNIT_AFTER_DIGIT_RE.match(raw):
                    cand_trim = strip_ocr_edge_noise(raw)
                    if cand_trim:
                        trimmed = cand_trim
                        t_tmpl = templatize(cand_trim, player_name=player_name)
                        t_lit = normalize_key(cand_trim)
                        if "{n}" not in t_tmpl.key:
                            t_hit = self._lookup_single_in_db(cand_trim, player_name=player_name)
                            if t_hit is not None and t_hit.get("match_kind") in ("exact", "literal", "folded", "bare", "prefix"):
                                result = {
                                    **t_hit,
                                    "match_kind": f"{t_hit['match_kind']}+trimmed",
                                }
                        elif t_lit in self._literal_map:
                            result = {
                                "translation": format_key_prompts(self._literal_map[t_lit][0]),
                                "match_kind": "literal+trimmed",
                                "score": 1.0,
                                "source": "db",
                            }
                if result is None:
                    result = self._lookup_single_in_db(raw, player_name=player_name)
                if result is None:
                    base, suffix = strip_count_suffix(raw)
                    if suffix:
                        base_hit = self._lookup_single_in_db(base, player_name=player_name)
                        if base_hit is not None:
                            result = {
                                **base_hit,
                                "translation": f"{base_hit['translation']}{suffix}",
                                "match_kind": f"{base_hit['match_kind']}+count",
                            }
                if result is None:
                    if not trimmed:
                        trimmed = strip_ocr_edge_noise(raw)
                    if trimmed:
                        trim_hit = self._lookup_single_in_db(trimmed, player_name=player_name)
                        if trim_hit is not None:
                            result = {
                                **trim_hit,
                                "match_kind": f"{trim_hit['match_kind']}+trimmed",
                            }
                        else:
                            t_base, t_suffix = strip_count_suffix(trimmed)
                            if t_suffix:
                                tb_hit = self._lookup_single_in_db(t_base, player_name=player_name)
                                if tb_hit is not None:
                                    result = {
                                        **tb_hit,
                                        "translation": f"{tb_hit['translation']}{t_suffix}",
                                        "match_kind": f"{tb_hit['match_kind']}+count+trimmed",
                                    }
                if result is None:
                    tri_hit = self._lookup_trigram_in_db(trimmed or raw, player_name=player_name)
                    tri_valid = (
                        tri_hit is not None
                        and 0.68 <= float(tri_hit.get("length_ratio", 1.0)) <= 1.42
                        and float(tri_hit.get("score", 0.0)) >= 0.70
                    )
                    if (
                        tri_valid
                        and 0.72 <= float(tri_hit.get("length_ratio", 1.0)) <= 1.35
                        and float(tri_hit.get("score", 0.0)) >= 0.72
                    ):
                        result = tri_hit
                    else:
                        ms_hit = self._lookup_multi_sentence_in_db(raw, player_name=player_name)
                        if ms_hit is not None and ms_hit.get("match_kind") == "multi_sentence":
                            result = ms_hit
                        elif tri_valid:
                            result = tri_hit
                        else:
                            result = ms_hit

                if result is None and self._names_map:
                    cand_norms = [norm_raw]
                    if trimmed:
                        t_norm = normalize_key(trimmed)
                        if t_norm and t_norm != norm_raw:
                            cand_norms.append(t_norm)
                    for ck in cand_norms:
                        if not ck:
                            continue
                        if ck in self._names_map:
                            result = {
                                "translation": format_key_prompts(self._names_map[ck]),
                                "match_kind": "name",
                                "score": 0.95,
                                "source": "db",
                                "name_type": self._names_types.get(ck, "term"),
                            }
                            break
                        cb = bare_key(ck)
                        if cb and cb in self._names_bare_map:
                            result = {
                                "translation": format_key_prompts(self._names_bare_map[cb]),
                                "match_kind": "name",
                                "score": 0.94,
                                "source": "db",
                                "name_type": self._names_bare_types.get(cb, "term"),
                            }
                            break

            just_learned = False
            if result is not None and result.get("source") == "db":
                mk = str(result.get("match_kind") or "")
                if (
                    len(norm_raw) >= 4
                    and (mk in ("trigram", "fuzzy") or "+trimmed" in mk)
                    and norm_raw not in self._ocr_fixes_map
                ):
                    self._record_ocr_fix_locked(raw, mk, result["translation"])
                    just_learned = True

            if result is None and self._live_cache_map:
                cached = self._live_cache_map.get(norm_raw)
                if cached:
                    result = {
                        "translation": format_key_prompts(cached),
                        "match_kind": "exact",
                        "score": 1.0,
                        "source": "live_cache",
                    }

            if not just_learned:
                self._lru[cache_key] = result
                if len(self._lru) > LRU_CACHE_SIZE:
                    self._lru.popitem(last=False)
            return result

    _CHARACTER_NAME_TYPES = frozenset({"character", "char", "npc", "person", "speaker"})

    def is_character_name(self, text: str) -> bool:
        """Return True if ``text`` matches a character entry in names or a speaker in lines."""
        raw = (text or "").strip()
        if not raw:
            return False
        candidates = [raw]
        trimmed = strip_ocr_edge_noise(raw)
        if trimmed and trimmed != raw:
            candidates.append(trimmed)
        with self._lock:
            for cand in candidates:
                nk = normalize_key(cand)
                if not nk:
                    continue
                if self._names_types.get(nk) in self._CHARACTER_NAME_TYPES:
                    return True
                bk = bare_key(nk)
                if bk:
                    if self._names_bare_types.get(bk) in self._CHARACTER_NAME_TYPES:
                        return True
                    if bk in self._speaker_bare_set:
                        return True
        return False

    def lookup_name(self, speaker: str) -> Optional[str]:
        """Look up a character/speaker name in the DB names table or exact/folded lines."""
        nk = normalize_key(speaker or "")
        if not nk:
            return None
        with self._lock:
            if nk in self._names_map:
                return self._names_map[nk]
            hit = self._exact_map.get(nk) or self._literal_map.get(nk) or self._folded_map.get(fold_key(nk))
            if hit:
                return format_key_prompts(hit[0])
        return None

    def _save_live_cache(self, raw_text: str, translation: str, provider: str) -> None:
        key = normalize_key(raw_text)
        if not key or not translation:
            return
        with self._lock:
            self._live_cache_map[key] = translation
            self._lru.clear()
        try:
            with sqlite3.connect(str(self.live_cache_path), timeout=5.0) as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO live_cache (key, source_text, translation, provider, updated_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (key, raw_text[:MAX_TEXT_LEN], translation[:MAX_TEXT_LEN], provider, time.time()),
                )
                conn.commit()
        except Exception as exc:
            _LOG.warning("Failed to save live translation cache: %s", exc)

    def translate_live(self, text: str, speaker: Optional[str] = None) -> Optional[str]:
        """Optional fallback translation via local Ollama / OpenAI-compatible API or DeepL."""
        raw = (text or "").strip()
        if not raw or not _JP_CHAR_RE.search(raw):
            return None

        with self._lock:
            cfg = dict(self._translator_config)
        provider = cfg.get("provider", "none")
        if provider == "none":
            return None

        # Check live cache before making any network call
        lk = normalize_key(raw)
        with self._lock:
            cached = self._live_cache_map.get(lk)
        if cached:
            return cached

        timeout = float(cfg.get("timeout_sec", 6.0))
        api_key = str(cfg.get("api_key") or "").strip()

        try:
            if provider == "openai_compatible":
                base_url = str(cfg.get("base_url") or "http://127.0.0.1:11434/v1").rstrip("/")
                endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
                model = str(cfg.get("model") or "gemma3:4b")
                sys_prompt = (
                    "Translate the Japanese video game line naturally into concise English. "
                    "Return ONLY the English translation with no notes or quotation marks."
                )
                user_msg = f"Speaker: {speaker}\nLine: {raw}" if speaker else raw
                payload = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": user_msg},
                    ],
                    "temperature": 0.2,
                }
                headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
                if api_key:
                    headers["Authorization"] = f"Bearer {api_key}"
                req = urllib.request.Request(
                    endpoint,
                    data=json.dumps(payload).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
                choices = data.get("choices") or []
                content = str(((choices[0].get("message") or {}).get("content")) or "").strip() if choices else ""
                if content:
                    self._save_live_cache(raw, content, provider)
                    return content

            elif provider == "deepl":
                if not api_key:
                    _LOG.warning("DeepL translator selected but no API key is configured.")
                    return None
                base_url = str(cfg.get("base_url") or "").strip()
                if not base_url or "11434" in base_url:
                    base_url = (
                        "https://api-free.deepl.com/v2/translate"
                        if api_key.endswith(":fx")
                        else "https://api.deepl.com/v2/translate"
                    )
                form = urllib.parse.urlencode(
                    {"text": raw, "source_lang": "JA", "target_lang": "EN"}
                ).encode("utf-8")
                req = urllib.request.Request(
                    base_url,
                    data=form,
                    headers={
                        "Authorization": f"DeepL-Auth-Key {api_key}",
                        "Content-Type": "application/x-www-form-urlencoded",
                        "User-Agent": USER_AGENT,
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
                trs = data.get("translations") or []
                content = str(trs[0].get("text") or "").strip() if trs else ""
                if content:
                    self._save_live_cache(raw, content, provider)
                    return content
        except Exception as exc:
            _LOG.warning("Live translation (%s) failed: %s", provider, exc)
        return None

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "active_db": self._active_db_name or None,
                "loaded": bool(self._active_db_path and self._active_db_path.exists()),
                "line_count": self._line_count,
                "name_count": self._name_count,
                "live_cache_count": len(self._live_cache_map),
                "learned_ocr_count": len(self._ocr_fixes_map),
                "user_override_count": len(self._user_overrides_map),
                "translator": self.get_masked_translator_config(),
            }
