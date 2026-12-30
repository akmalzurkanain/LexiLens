"""Scalable NLP and linguistic enrichment pipeline for LexiLens.

Scoped strictly to Japanese (``ja``) for v1, built behind ``BaseLanguageAnalyzer``
and ``LanguageAnalyzerRegistry`` so future language pipelines can be added cleanly
without modifying the FastAPI routes, glossary engine, or UI.
"""

from __future__ import annotations

import copy
import ctypes
import json
import lzma
import re
import shutil
import sys
import tarfile
import tempfile
import threading
import urllib.request
from abc import ABC, abstractmethod
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

if sys.platform == "win32":
    try:
        # Suppress blocking OS 'Bad Image' modal dialogs if an optional C extension is blocked
        ctypes.windll.kernel32.SetErrorMode(0x8003)
    except Exception:
        pass

try:
    import fugashi  # type: ignore
except (ImportError, OSError):
    fugashi = None  # type: ignore

import pykakasi

from glossary_manager import GlossaryEntry, GlossaryManager

DEFAULT_LANGUAGE = "ja"
SUPPORTED_LANGUAGES: Tuple[str, ...] = ("ja",)

_KATAKANA_ONLY_RE = re.compile(r"^[\u30A0-\u30FFー]{2,}$")
_PUNCTUATION_POS = {"補助記号", "記号", "空白"}
_PUNCT_CHARS = set("。、！？・「」『』()（）[]【】…—―～〜.,!?/\\:;\"'")


def _find_local_jamdict_db() -> Optional[Path]:
    """Locate bundled or unpacked data/jamdict.db if present."""
    candidates = [
        Path(__file__).resolve().parent / "data" / "jamdict.db",
        Path(sys.executable).resolve().parent / "data" / "jamdict.db",
    ]
    for candidate in candidates:
        try:
            if candidate.exists() and candidate.stat().st_size > 1_000_000:
                return candidate
        except OSError:
            continue
    return None


def ensure_local_jamdict_db(
    target_db_path: Optional[Path] = None,
    sdist_url: Optional[str] = None,
) -> bool:
    """Download & unpack jamdict.db directly from PyPI sdist (bypasses setup.py WinError 32)."""
    db_path = (
        Path(target_db_path)
        if target_db_path is not None
        else (Path(__file__).resolve().parent / "data" / "jamdict.db")
    )
    if db_path.exists() and db_path.stat().st_size > 10_000_000:
        return True
    db_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        archive_url = sdist_url
        if not archive_url:
            req = urllib.request.Request(
                "https://pypi.org/pypi/jamdict-data/json",
                headers={"User-Agent": "LexiLens/1.0"},
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                meta = json.loads(resp.read().decode("utf-8"))
            for item in meta.get("urls") or []:
                if item.get("packagetype") == "sdist" and str(item.get("url", "")).endswith(".tar.gz"):
                    archive_url = str(item["url"])
                    break
        if not archive_url:
            return False

        with tempfile.TemporaryDirectory(prefix="lexilens_jmd_") as tmp_str:
            tmp_dir = Path(tmp_str)
            tar_path = tmp_dir / "jamdict_data.tar.gz"
            req_dl = urllib.request.Request(archive_url, headers={"User-Agent": "LexiLens/1.0"})
            with urllib.request.urlopen(req_dl, timeout=180) as src, tar_path.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 256)

            xz_path = tmp_dir / "jamdict.db.xz"
            with tarfile.open(tar_path, "r:gz") as tf:
                xz_member = next(
                    (m for m in tf.getmembers() if m.isfile() and m.name.endswith("jamdict.db.xz")),
                    None,
                )
                if xz_member is None:
                    return False
                extracted = tf.extractfile(xz_member)
                if extracted is None:
                    return False
                with extracted, xz_path.open("wb") as xz_dst:
                    shutil.copyfileobj(extracted, xz_dst, length=1024 * 256)

            tmp_db = db_path.with_suffix(".db.tmp")
            try:
                with lzma.open(xz_path, "rb") as lz_src, tmp_db.open("wb") as db_dst:
                    shutil.copyfileobj(lz_src, db_dst, length=1024 * 256)
                tmp_db.replace(db_path)
            finally:
                if tmp_db.exists():
                    tmp_db.unlink(missing_ok=True)
        print(f"LexiLens: Unpacked offline Japanese dictionary -> {db_path}")
        return db_path.exists() and db_path.stat().st_size > 0
    except Exception as exc:
        print(f"LexiLens: Offline dictionary unpack skipped ({exc})")
        return False


@dataclass
class _FallbackFeature:
    pos1: str = "名詞"
    pos2: str = ""
    lemma: Optional[str] = None
    kana: Optional[str] = None
    pron: Optional[str] = None


@dataclass
class _FallbackWord:
    surface: str
    feature: _FallbackFeature

POS_COLORS: Dict[str, str] = {
    "noun": "#38bdf8",
    "verb": "#34d399",
    "adjective": "#fbbf24",
    "particle": "#c084fc",
    "glossary": "#f43f5e",
    "other": "#94a3b8",
}

PARTICLE_GRAMMAR_HINTS: Dict[str, Dict[str, str]] = {
    "は": {
        "role": "Topic Marker",
        "summary": "Marks the sentence topic ('as for...', 'speaking of...'). Pronounced 'wa'.",
        "grammar_tip": (
            "Sets the frame or theme of the sentence rather than strictly the grammatical subject. "
            "Often contrasts two characters or states in RPG dialogue."
        ),
        "example": "勇者は魔王を倒した (As for the hero, [he] defeated the Demon King.)",
    },
    "が": {
        "role": "Subject Marker",
        "summary": "Identifies the grammatical subject or new information; emphasizes who/what acts.",
        "grammar_tip": (
            "Highlights the specific doer of an action or introduces new entities ('THIS person/monster...'). "
            "Also used before adjectives of skill/desire (好き, できる)."
        ),
        "example": "敵が近づいている (An enemy is approaching!)",
    },
    "を": {
        "role": "Direct Object Marker",
        "summary": "Marks the direct object receiving the verb's action. Pronounced 'o'.",
        "grammar_tip": (
            "Points directly to what is being attacked, used, opened, or spoken in combat and exploration prompts."
        ),
        "example": "回復薬を使った ([I] used a healing potion.)",
    },
    "に": {
        "role": "Target / Time / Location",
        "summary": "Marks destination, specific time, indirect target ('to/at/in/for'), or existence location.",
        "grammar_tip": (
            "Used for moving toward a place, targeting an ally/enemy with a skill, or static existence with いる/ある."
        ),
        "example": "仲間に話しかける (Speak to an ally.)",
    },
    "で": {
        "role": "Means / Location of Action",
        "summary": "Marks where an active event takes place ('at/in') or the tool/method used ('with/by').",
        "grammar_tip": (
            "Distinguish from に: で marks the arena/stage of action or the weapon/spell used to act."
        ),
        "example": "必殺技で倒す (Defeat with a special move.)",
    },
    "も": {
        "role": "Inclusive Marker",
        "summary": "Means 'also', 'too', or 'even' (replaces は/が/を).",
        "grammar_tip": (
            "Adds another item to an existing statement, or emphasizes an extreme ('even a single HP')."
        ),
        "example": "私も行く (I'm going too.)",
    },
    "へ": {
        "role": "Direction Marker",
        "summary": "Indicates direction or orientation ('toward', 'to'). Pronounced 'e'.",
        "grammar_tip": (
            "Emphasizes the heading or journey toward a destination (often softer/more literary than に)."
        ),
        "example": "次の街へ進む (Head toward the next town.)",
    },
    "から": {
        "role": "Origin / Reason",
        "summary": "Means 'from' (place/time/source) or 'because/since' after a clause.",
        "grammar_tip": (
            "At the end of a clause, explains motivation or warning ('Because the boss is strong...')."
        ),
        "example": "ここからは危険だ (From here on, it's dangerous.)",
    },
    "まで": {
        "role": "Limit / Endpoint",
        "summary": "Means 'until', 'up to', or 'as far as' (spatial, temporal, or degree limit).",
        "grammar_tip": (
            "Often pairs with から ('from A to B') or marks a deadline/threshold."
        ),
        "example": "朝まで休む (Rest until morning.)",
    },
    "の": {
        "role": "Possessive / Nominalizer",
        "summary": "Links nouns ('of', ''s') or turns a clause/question into a noun phrase.",
        "grammar_tip": (
            "Works in reverse order from English 'of': A の B means 'B of A' or 'A's B'. "
            "At sentence end, adds explanatory tone or soft question."
        ),
        "example": "心の怪盗団 (Phantom Thieves of Hearts)",
    },
    "と": {
        "role": "Conjunctive / Quotative",
        "summary": "Means 'and' (exhaustive list), 'with' (companion), 'if/when', or marks a quote.",
        "grammar_tip": (
            "Before 言う/思う/聞く, wraps spoken dialogue or thoughts. With people, means acting together."
        ),
        "example": "仲間と戦う (Fight together with allies.)",
    },
}

KATAKANA_ORIGINS: Dict[str, str] = {
    "ステータス": "status",
    "クエスト": "quest",
    "スキル": "skill",
    "ダメージ": "damage",
    "アイテム": "item",
    "パーティー": "party",
    "パーティ": "party",
    "モンスター": "monster",
    "マジック": "magic",
    "レベル": "level",
    "セーブ": "save",
    "データ": "data",
    "ボス": "boss",
    "エネルギー": "energy",
    "シールド": "shield",
    "クリティカル": "critical",
    "カウンター": "counter",
    "コマンド": "command",
    "キャラクター": "character",
    "キャラ": "character",
    "システム": "system",
    "イベント": "event",
    "バトル": "battle",
    "ゲーム": "game",
    "プレイヤー": "player",
    "ポーション": "potion",
    "アーマー": "armor",
    "ソード": "sword",
    "ダンジョン": "dungeon",
    "マップ": "map",
    "ミッション": "mission",
    "ストーリー": "story",
    "クリア": "clear",
    "ロード": "load",
    "メニュー": "menu",
    "オプション": "option",
    "チェック": "check",
    "スタート": "start",
    "セレクト": "select",
    "ターゲット": "target",
    "チャンス": "chance",
    "ガード": "guard",
    "アタック": "attack",
    "ヒール": "heal",
    "バフ": "buff",
    "デバフ": "debuff",
    "ペナルティ": "penalty",
    "パレス": "palace",
    "ペルソナ": "persona",
    "ナビ": "navigator",
    "メギドラオン": "Megidolaon (Megiddo + -on)",
    "パワー": "power",
    "スピード": "speed",
    "ランク": "rank",
    "ポイント": "point",
    "ギルド": "guild",
    "ドラゴン": "dragon",
    "ナイト": "knight",
    "タワー": "tower",
    "ゲート": "gate",
    "エリア": "area",
    "フィールド": "field",
    "ターン": "turn",
    "アクション": "action",
    "ゲージ": "gauge",
    "コンボ": "combo",
    "ボーナス": "bonus",
    "レア": "rare",
    "ショップ": "shop",
    "コイン": "coin",
    "ゴールド": "gold",
    "アクセス": "access",
    "モード": "mode",
    "リンク": "link",
    "スター": "star",
    "スターリンク": "Star Link",
    "ピーチィ": "Peachy",
    "キボ": "Kibo",
    "ログ": "log",
    "ロック": "lock",
}

CORE_JP_DICTIONARY: Dict[str, str] = {
    # Particles & auxiliaries
    "は": "topic marker (as for)",
    "が": "subject marker",
    "を": "direct object marker",
    "に": "to / at / in / target",
    "で": "at / by / with (means)",
    "も": "also / too / even",
    "へ": "toward / to",
    "から": "from / because",
    "まで": "until / up to",
    "の": "of / 's (possessive)",
    "と": "and / with / quote",
    "か": "question marker / or",
    "よ": "emphasis particle (!)",
    "ね": "confirmation particle (right?)",
    "な": "prohibition / emphasis",
    "だ": "is / am / are (plain copula)",
    "です": "is / am / are (polite copula)",
    "ます": "polite verb ending",
    "た": "past tense marker",
    "ない": "not / does not exist",
    "ぬ": "archaic negative",
    "ん": "explanatory / negative contraction",
    "て": "conjunctive (-te form)",
    "でる": "to come out",
    "いる": "to exist (animate) / -ing",
    "ある": "to exist (inanimate) / to have",
    "する": "to do / make",
    "なる": "to become",
    "れる": "passive / potential auxiliary",
    "られる": "passive / potential auxiliary",
    "せる": "causative auxiliary",
    "たい": "want to...",
    "べき": "should / must",
    "よう": "volitional / looks like",
    "そう": "seems / appears",
    # Pronouns & demonstratives
    "私": "I / me",
    "僕": "I / me (casual male)",
    "俺": "I / me (rough male)",
    "あなた": "you",
    "君": "you",
    "お前": "you (blunt)",
    "彼": "he / him",
    "彼女": "she / her",
    "彼ら": "they",
    "みんな": "everyone",
    "誰": "who",
    "何": "what",
    "どこ": "where",
    "いつ": "when",
    "なぜ": "why",
    "どう": "how",
    "これ": "this",
    "それ": "that",
    "あれ": "that over there",
    "ここ": "here",
    "そこ": "there",
    "あそこ": "over there",
    "この": "this (noun)",
    "その": "that (noun)",
    "あの": "that (over there)",
    # Common RPG / Visual Novel nouns
    "心": "heart / mind / spirit",
    "力": "power / strength",
    "体": "body / health",
    "魂": "soul",
    "命": "life",
    "死": "death",
    "世界": "world",
    "異世界": "another world / parallel world",
    "人間": "human",
    "仲間": "ally / companion / party member",
    "敵": "enemy / foe",
    "味方": "ally / friendly side",
    "攻撃": "attack",
    "防御": "defense",
    "魔法": "magic",
    "技": "technique / skill",
    "剣": "sword",
    "盾": "shield",
    "鎧": "armor",
    "武器": "weapon",
    "道具": "item / tool",
    "鍵": "key",
    "扉": "door / gate",
    "道": "road / path / way",
    "街": "town / city",
    "村": "village",
    "城": "castle",
    "森": "forest",
    "山": "mountain",
    "海": "sea / ocean",
    "空": "sky / empty",
    "光": "light",
    "闇": "darkness",
    "炎": "flame / fire",
    "氷": "ice",
    "雷": "lightning / thunder",
    "風": "wind",
    "水": "water",
    "記憶": "memory",
    "運命": "fate / destiny",
    "約束": "promise",
    "真実": "truth",
    "秘密": "secret",
    "希望": "hope",
    "絶望": "despair",
    "勝利": "victory",
    "敗北": "defeat",
    "名前": "name",
    "言葉": "word / language",
    "声": "voice",
    "目": "eye",
    "手": "hand",
    "時間": "time",
    "今日": "today",
    "明日": "tomorrow",
    "昨日": "yesterday",
    "今": "now",
    "次": "next",
    "最後": "last / final",
    "最初": "first / beginning",
    "前": "before / front",
    "後": "after / behind",
    "中": "inside / during",
    "上": "above / up",
    "下": "below / down",
    "場所": "place / location",
    "危険": "danger / dangerous",
    "探索": "exploration",
    "確認": "confirmation / check",
    "準備": "preparation",
    "開始": "start / beginning",
    "終了": "end / finish",
    "状態": "state / condition",
    "能力": "ability",
    "効果": "effect",
    "対象": "target",
    "範囲": "range / area",
    "消費": "consumption / cost",
    "回復": "recovery / healing",
    "強化": "enhancement / buff",
    "弱体": "weakening / debuff",
    "覚醒": "awakening",
    "召喚": "summon / summoning",
    "契約": "contract / pact",
    "真": "true",
    "偽": "fake",
    # Common verbs
    "行く": "to go",
    "来る": "to come",
    "帰る": "to return home",
    "見る": "to see / look / watch",
    "聞く": "to hear / listen / ask",
    "言う": "to say",
    "話す": "to speak / talk",
    "話しかける": "to speak to / address",
    "知る": "to know",
    "分かる": "to understand",
    "思う": "to think / feel",
    "考える": "to think / consider",
    "信じる": "to believe / trust",
    "忘れる": "to forget",
    "思い出す": "to remember / recall",
    "戦う": "to fight / battle",
    "倒す": "to defeat / knock down",
    "勝つ": "to win",
    "負ける": "to lose / be defeated",
    "守る": "to protect / defend",
    "逃げる": "to flee / escape",
    "助ける": "to help / save",
    "使う": "to use",
    "開く": "to open",
    "開ける": "to open (something)",
    "閉める": "to close",
    "入る": "to enter",
    "出る": "to exit / appear",
    "進む": "to advance / proceed",
    "戻る": "to go back / return",
    "止まる": "to stop",
    "始める": "to begin",
    "終わる": "to end",
    "見つける": "to find / discover",
    "探す": "to search / look for",
    "取る": "to take / pick up",
    "渡す": "to hand over",
    "受ける": "to receive / take (damage)",
    "放つ": "to unleash / fire",
    "発動": "to activate",
    "発動する": "to activate",
    "休む": "to rest",
    "寝る": "to sleep",
    "起きる": "to wake up / happen",
    "食べる": "to eat",
    "飲む": "to drink",
    "買う": "to buy",
    "売る": "to sell",
    "作る": "to make / craft",
    "壊す": "to break / destroy",
    "選ぶ": "to choose / select",
    "決める": "to decide",
    "急ぐ": "to hurry",
    "待つ": "to wait",
    "走る": "to run",
    "歩く": "to walk",
    "飛ぶ": "to fly / jump",
    "落ちる": "to fall",
    "消える": "to disappear",
    "現れる": "to appear",
    "変える": "to change",
    "変わる": "to change (intransitive)",
    "読む": "to read",
    "書く": "to write",
    "覚える": "to learn / memorize",
    "試す": "to try / test",
    # Adjectives & adverbs
    "強い": "strong",
    "弱い": "weak",
    "新しい": "new",
    "古い": "old",
    "大きい": "big / large",
    "小さい": "small",
    "高い": "high / expensive",
    "低い": "low",
    "良い": "good",
    "いい": "good",
    "悪い": "bad",
    "すごい": "amazing / intense",
    "やばい": "dangerous / crazy",
    "大丈夫": "all right / okay",
    "必要": "necessary",
    "可能": "possible",
    "不可能": "impossible",
    "特別": "special",
    "重要": "important",
    "同じ": "same",
    "違う": "different / wrong",
    "遠い": "far",
    "近い": "near / close",
    "早い": "fast / early",
    "遅い": "slow / late",
    "多い": "many",
    "少ない": "few",
    "暗い": "dark",
    "明るい": "bright",
    "美しい": "beautiful",
    "楽しい": "fun",
    "悲しい": "sad",
    "怖い": "scary",
    "もう": "already / anymore",
    "まだ": "still / not yet",
    "すぐ": "soon / immediately",
    "とても": "very",
    "少し": "a little",
    "全部": "all / everything",
    "必ず": "surely / without fail",
    "絶対": "absolutely",
    "本当": "real / true",
    "本当に": "really / truly",
    "やはり": "as expected",
    "やっぱり": "as expected",
    # Open-world RPG quests, counters & HUD prompts
    "はじめて": "first time / for the first time",
    "初めて": "first time / for the first time",
    "芽": "bud / sprout",
    "吹": "sprout / blow",
    "吹き": "sprouting / blowing",
    "芽吹": "budding / sprouting",
    "芽吹く": "to bud / sprout",
    "谷": "valley",
    "星": "star",
    "絆": "bond / connection",
    "道のり": "journey / path",
    "道程": "journey / path",
    "序": "prologue / prelude",
    "体": "creature counter (unit)",
    "人": "person counter",
    "為る": "to do / make",
    "編成": "party formation / team setup",
    "乗る": "to ride / mount",
    "呼び戻す": "to call back / recall",
    "キボ": "Kibo (companion)",
    "ピーチィ": "Peachy",
    "スター": "star",
    "リンク": "link",
    "スターリンク": "Star Link",
}


class UnsupportedLanguageError(ValueError):
    """Raised when an unsupported language code is requested."""


class BaseLanguageAnalyzer(ABC):
    """Abstract base interface for language-specific NLP & active-recall analyzers."""

    @abstractmethod
    def get_language_code(self) -> str:
        """Return ISO language code handled by this analyzer."""

    @abstractmethod
    def analyze_sentence(
        self,
        text: str,
        profile_name: str = "general",
        reveal_all: bool = False,
    ) -> Dict[str, Any]:
        """Analyze text and return tokens, readings, hints, and masked meanings."""


class JapaneseNLPAnalyzer(BaseLanguageAnalyzer):
    """Japanese-only (``ja``) morphological analyzer, reading aid, and hint engine."""

    def __init__(
        self,
        glossary_manager: Optional[GlossaryManager] = None,
        use_fugashi: bool = True,
    ) -> None:
        self.glossary_manager = glossary_manager or GlossaryManager()
        self._tagger: Any = None
        if use_fugashi and fugashi is not None:
            try:
                self._tagger = fugashi.Tagger()
            except Exception:
                self._tagger = None
        self._kakasi = pykakasi.kakasi()
        self._jamdict = self._init_jamdict()
        self._fallback_lexicon: Tuple[str, ...] = tuple(
            sorted(
                set(CORE_JP_DICTIONARY.keys())
                | set(PARTICLE_GRAMMAR_HINTS.keys())
                | set(KATAKANA_ORIGINS.keys()),
                key=lambda s: (-len(s), s),
            )
        )
        self._sentence_cache: "OrderedDict[Tuple[str, str, int, bool], Dict[str, Any]]" = OrderedDict()
        self._sentence_cache_max: int = 512
        self._sentence_cache_lock = threading.RLock()

    @staticmethod
    def _classify_fallback_pos(term: str) -> str:
        if term in PARTICLE_GRAMMAR_HINTS:
            return "助詞"
        if term in {"た", "ない", "ます", "ました", "だ", "です", "ぬ", "れる", "られる", "せる", "たい", "べき", "よう", "そう"}:
            return "助動詞"
        if term in {"する", "なる", "いる", "ある", "行く", "来る", "見る", "聞く", "言う", "話す", "倒す", "戦う", "使う", "守る", "乗る", "呼び戻す", "芽吹く"}:
            return "動詞"
        if len(term) >= 2 and term.endswith("い") and any("\u4e00" <= c <= "\u9fff" for c in term):
            return "形容詞"
        if term in _PUNCT_CHARS:
            return "補助記号"
        return "名詞"

    def _pure_python_tokenize(self, text: str) -> List[_FallbackWord]:
        """Pure-Python Japanese tokenizer used when fugashi C extensions are unavailable."""
        words: List[_FallbackWord] = []
        n = len(text)
        i = 0

        def _is_kanji(ch: str) -> bool:
            return "\u4e00" <= ch <= "\u9fff"

        def _is_katakana(ch: str) -> bool:
            return "\u30A0" <= ch <= "\u30FF" or ch == "ー"

        def _is_hiragana(ch: str) -> bool:
            return "\u3040" <= ch <= "\u309F"

        while i < n:
            ch = text[i]
            if ch.isspace():
                i += 1
                continue

            if ch in _PUNCT_CHARS:
                words.append(_FallbackWord(surface=ch, feature=_FallbackFeature(pos1="補助記号", lemma=ch, kana=ch)))
                i += 1
                continue

            if ch.isdigit():
                j = i
                while j < n and text[j].isdigit():
                    j += 1
                tok = text[i:j]
                words.append(_FallbackWord(surface=tok, feature=_FallbackFeature(pos1="名詞", lemma=tok)))
                i = j
                continue

            if ch.isascii() and ch.isalpha():
                j = i
                while j < n and text[j].isascii() and text[j].isalpha():
                    j += 1
                tok = text[i:j]
                words.append(_FallbackWord(surface=tok, feature=_FallbackFeature(pos1="名詞", lemma=tok, kana=tok)))
                i = j
                continue

            # Greedy match against known Japanese vocabulary, particles, and loanwords
            matched: Optional[str] = None
            for cand in self._fallback_lexicon:
                if text.startswith(cand, i):
                    matched = cand
                    break

            if matched is not None:
                # Don't split a single kanji off a real multi-kanji compound (e.g. 真紅)
                if len(matched) == 1 and _is_kanji(matched) and i + 1 < n and _is_kanji(text[i + 1]):
                    kj = i
                    while kj < n and _is_kanji(text[kj]):
                        kj += 1
                    compound_kana = self._lookup_jamdict_kana(text[i:kj])
                    if compound_kana:
                        matched = None
                if matched is not None:
                    pos1 = self._classify_fallback_pos(matched)
                    words.append(
                        _FallbackWord(
                            surface=matched,
                            feature=_FallbackFeature(pos1=pos1, lemma=matched, kana=matched),
                        )
                    )
                    i += len(matched)
                    continue

            # Group contiguous Katakana
            if _is_katakana(ch):
                j = i
                while j < n and _is_katakana(text[j]):
                    j += 1
                tok = text[i:j]
                words.append(_FallbackWord(surface=tok, feature=_FallbackFeature(pos1="名詞", lemma=tok, kana=tok)))
                i = j
                continue

            # Group contiguous Kanji + resolve okurigana/inflections & compounds via jamdict
            if _is_kanji(ch):
                j = i
                while j < n and _is_kanji(text[j]):
                    j += 1
                resolved = self._resolve_kanji_inflection(text, i, j)
                if resolved is not None:
                    surf, lem, kana_read, pos1 = resolved
                    words.append(
                        _FallbackWord(
                            surface=surf,
                            feature=_FallbackFeature(pos1=pos1, lemma=lem, kana=kana_read),
                        )
                    )
                    i += len(surf)
                    continue
                tok = text[i:j]
                kana_tok = self._lookup_jamdict_kana(tok) or tok
                words.append(_FallbackWord(surface=tok, feature=_FallbackFeature(pos1="名詞", lemma=tok, kana=kana_tok)))
                i = j
                continue

            # Group contiguous Hiragana stopping before known particles or multi-char matches
            if _is_hiragana(ch):
                j = i + 1
                while j < n and _is_hiragana(text[j]):
                    if any(text.startswith(cand, j) for cand in self._fallback_lexicon):
                        break
                    j += 1
                tok = text[i:j]
                pos1 = self._classify_fallback_pos(tok)
                words.append(_FallbackWord(surface=tok, feature=_FallbackFeature(pos1=pos1, lemma=tok, kana=tok)))
                i = j
                continue

            words.append(_FallbackWord(surface=ch, feature=_FallbackFeature(pos1="名詞", lemma=ch, kana=ch)))
            i += 1

        return words

    _DEINFLECT_RULES: Tuple[Tuple[str, Tuple[Tuple[str, int, str, str], ...]], ...] = (
        ("じられた", (("じる", 2, "じられた", "動詞"),)),
        ("じられて", (("じる", 2, "じられて", "動詞"),)),
        ("しられた", (("じる", 2, "しられた", "動詞"),)),
        ("しられて", (("じる", 2, "しられて", "動詞"),)),
        ("られた", (("る", 1, "られた", "動詞"),)),
        ("られて", (("る", 1, "られて", "動詞"),)),
        ("られる", (("る", 1, "られる", "動詞"),)),
        ("かった", (("い", 1, "かった", "形容詞"),)),
        ("くない", (("い", 1, "くない", "形容詞"),)),
        ("くて", (("い", 1, "くて", "形容詞"),)),
        ("えない", (("える", 2, "えない", "動詞"),)),
        ("えた", (("える", 2, "えた", "動詞"),)),
        ("えて", (("える", 2, "えて", "動詞"),)),
        ("いた", (("く", 1, "いた", "動詞"), ("ぐ", 1, "いた", "動詞"))),
        ("いて", (("く", 1, "いて", "動詞"), ("ぐ", 1, "いて", "動詞"))),
        ("んだ", (("む", 1, "んだ", "動詞"), ("ぶ", 1, "んだ", "動詞"), ("ぬ", 1, "んだ", "動詞"))),
        ("んで", (("む", 1, "んで", "動詞"), ("ぶ", 1, "んで", "動詞"), ("ぬ", 1, "んで", "動詞"))),
        ("んた", (("む", 1, "んた", "動詞"), ("ぶ", 1, "んた", "動詞"))),
        ("った", (("る", 1, "った", "動詞"), ("う", 1, "った", "動詞"), ("つ", 1, "った", "動詞"))),
        ("って", (("る", 1, "って", "動詞"), ("う", 1, "って", "動詞"), ("つ", 1, "って", "動詞"))),
        ("した", (("す", 1, "した", "動詞"),)),
        ("して", (("す", 1, "して", "動詞"),)),
    )

    @staticmethod
    def _kata_to_hira(text: str) -> str:
        return "".join(
            chr(ord(c) - 0x60) if "\u30A1" <= c <= "\u30F6" else c
            for c in (text or "")
        )

    @lru_cache(maxsize=4096)
    def _lookup_jamdict_kana(self, word: str) -> Optional[str]:
        if self._jamdict is None or not word:
            return None
        try:
            result = self._jamdict.lookup(word)
            if result and getattr(result, "entries", None):
                for entry in result.entries:
                    kforms = getattr(entry, "kana_forms", None) or []
                    if kforms:
                        raw_k = str(kforms[0]).strip()
                        if raw_k:
                            return self._kata_to_hira(raw_k)
        except Exception:
            return None
        return None

    def _resolve_kanji_inflection(
        self,
        text: str,
        start: int,
        k_end: int,
    ) -> Optional[Tuple[str, str, str, str]]:
        """Resolve kanji+okurigana direct dictionary hits or common verb/adj inflections via jamdict."""
        if self._jamdict is None:
            return None
        stem = text[start:k_end]
        max_ext = min(len(text), k_end + 4)
        ext_end = k_end
        while ext_end < max_ext and "\u3040" <= text[ext_end] <= "\u309F":
            ext_end += 1
        okuri = text[k_end:ext_end]
        if not okuri:
            return None

        # 1. Longest direct dictionary match (e.g. 細い -> ほそい, 燃える -> もえる)
        for length in range(len(okuri), 0, -1):
            cand = stem + okuri[:length]
            if length == 1 and okuri[0] in {"は", "が", "を", "に", "で", "と", "の", "へ", "も", "や"}:
                continue
            kana = self._lookup_jamdict_kana(cand)
            if kana and kana.endswith(okuri[:length]):
                if cand.endswith("る") and length >= 1 and self._lookup_jamdict_kana(cand):
                    pos1 = "動詞"
                elif cand.endswith("い") and length == 1:
                    pos1 = "形容詞"
                else:
                    pos1 = self._classify_fallback_pos(cand)
                return (cand, cand, kana, pos1)

        # 2. De-inflection rules (e.g. 生えた -> 生える -> はえた, 気付いた -> 気付く -> きづいた)
        for suffix, rules in self._DEINFLECT_RULES:
            if not okuri.startswith(suffix):
                continue
            for dict_end, strip_len, repl_okuri, pos1 in rules:
                lemma = stem + dict_end
                dict_kana = self._lookup_jamdict_kana(lemma)
                if dict_kana and len(dict_kana) > strip_len and dict_kana.endswith(dict_end):
                    reading = dict_kana[:-strip_len] + repl_okuri
                    return (stem + suffix, lemma, reading, pos1)

        return None

    @staticmethod
    def _init_jamdict() -> Any:
        """Initialize jamdict using local data/jamdict.db or installed jamdict_data."""
        try:
            from jamdict import Jamdict  # type: ignore

            local_db = _find_local_jamdict_db()
            jmd = Jamdict(db_file=str(local_db)) if local_db is not None else Jamdict()
            # Probe whether the SQLite dictionary DB actually exists
            if jmd.jmdict is not None:
                res = jmd.lookup("猫")
                if res and getattr(res, "entries", None) is not None:
                    return jmd
        except Exception:
            return None
        return None

    def get_language_code(self) -> str:
        return DEFAULT_LANGUAGE

    def _to_hiragana_and_romaji(self, text: str) -> Tuple[str, str]:
        if not text:
            return "", ""
        chunks = self._kakasi.convert(text)
        hira = "".join(c.get("hira", "") for c in chunks)
        hepburn = " ".join(c.get("hepburn", "") for c in chunks if c.get("hepburn"))
        # Normalize spaces around Japanese-style Hepburn output
        hepburn_compact = "".join(c.get("hepburn", "") for c in chunks)
        result_hira = hira or text
        result_romaji = hepburn_compact or hepburn or text
        if result_hira.endswith("っ") and result_romaji.endswith("tsu"):
            result_romaji = result_romaji[:-3] + "t"
        return result_hira, result_romaji

    @staticmethod
    def _classify_pos(pos1: str, pos2: str = "") -> str:
        if pos1 in {"名詞", "代名詞"}:
            return "noun"
        if pos1 == "動詞":
            return "verb"
        if pos1 in {"形容詞", "形状詞", "連体詞"}:
            return "adjective"
        if pos1 == "助詞":
            return "particle"
        if pos1 in _PUNCTUATION_POS:
            return "punctuation"
        return "other"

    @staticmethod
    def _is_katakana_loanword(surface: str, pos_category: str) -> bool:
        if pos_category == "punctuation":
            return False
        if not _KATAKANA_ONLY_RE.match(surface):
            return False
        return any("\u30A1" <= ch <= "\u30F6" for ch in surface)

    def _katakana_origin_hint(self, surface: str, romaji: str, dict_meaning: str) -> Optional[str]:
        if surface in KATAKANA_ORIGINS:
            return KATAKANA_ORIGINS[surface]
        # Strip trailing long vowel or common gaming suffixes for heuristic lookup
        if dict_meaning and dict_meaning != "No dictionary definition found":
            first_gloss = dict_meaning.split(";")[0].split(",")[0].strip()
            if first_gloss and first_gloss.isascii():
                return first_gloss
        if romaji:
            return f"Loanword phonetics: '{romaji}'"
        return None

    @lru_cache(maxsize=4096)
    def _lookup_english(self, base_form: str, surface: str) -> str:
        candidates = (
            (surface, base_form)
            if surface in PARTICLE_GRAMMAR_HINTS
            else (base_form, surface)
        )
        for candidate in candidates:
            if candidate in CORE_JP_DICTIONARY:
                return CORE_JP_DICTIONARY[candidate]

        if self._jamdict is not None:
            for candidate in candidates:
                if not candidate:
                    continue
                try:
                    result = self._jamdict.lookup(candidate)
                    if result and result.entries:
                        glosses: List[str] = []
                        for sense in result.entries[0].senses[:3]:
                            sense_text = ", ".join(str(g) for g in sense.gloss[:3])
                            if sense_text:
                                glosses.append(sense_text)
                        if glosses:
                            return "; ".join(glosses)
                except Exception:
                    pass

        if surface in KATAKANA_ORIGINS:
            return KATAKANA_ORIGINS[surface]

        return "No dictionary definition found"

    @staticmethod
    def _normalize_particle_reading(surface: str, pos_cat: str, hira: str, romaji: str) -> Tuple[str, str]:
        if pos_cat == "particle":
            if surface == "は":
                return "は", "wa"
            if surface == "へ":
                return "へ", "e"
            if surface == "を":
                return "を", "o"
        return hira, romaji

    @staticmethod
    def _build_sentence_translation(tokens: List[Dict[str, Any]]) -> str:
        """Build a readable contextual English gloss for Monitor 2 reading assistance."""
        meaningful_parts: List[str] = []
        idx = 0
        while idx < len(tokens):
            tok = tokens[idx]
            if tok["pos"] == "punctuation":
                if tok["surface"] in {"・", "/"}:
                    meaningful_parts.append(tok["surface"])
                idx += 1
                continue

            surface = tok["surface"]
            base = tok["base_form"]
            meaning = tok["meaning"]
            pos = tok["pos"]

            short_meaning = meaning.split(";")[0].split("/")[0].strip()

            if surface in {"ます", "ました"}:
                idx += 1
                continue
            if surface == "た" and idx > 0:
                meaningful_parts.append("(past)")
                idx += 1
                continue
            if surface == "ない":
                meaningful_parts.append("not")
                idx += 1
                continue
            if surface == "か" and pos == "particle":
                meaningful_parts.append("?")
                idx += 1
                continue
            if pos == "particle":
                particle_gloss = {
                    "は": "—",
                    "が": "",
                    "を": "",
                    "に": "to/on",
                    "で": "with/at",
                    "も": "also",
                    "へ": "toward",
                    "から": "from",
                    "まで": "until",
                    "の": "of",
                    "と": "with",
                }.get(surface, "")
                if particle_gloss:
                    meaningful_parts.append(particle_gloss)
                idx += 1
                continue

            if tok["is_glossary"]:
                meaningful_parts.append(short_meaning)
            elif short_meaning and short_meaning != "No dictionary definition found":
                meaningful_parts.append(short_meaning)
            elif base:
                meaningful_parts.append(surface)
            idx += 1

        if not meaningful_parts:
            return "Translation unavailable for the current input."

        joined = " ".join(part for part in meaningful_parts if part)
        joined = re.sub(r"\s+([?/・])", r"\1", joined)
        joined = re.sub(r"([・/])\s+", r"\1", joined)
        joined = re.sub(r"\s+", " ", joined).strip()
        return joined

    def _entry_to_token(self, entry: GlossaryEntry, reveal_all: bool) -> Dict[str, Any]:
        hira, auto_romaji = self._to_hiragana_and_romaji(entry.reading or entry.surface)
        romaji = entry.romaji or auto_romaji
        is_loanword = self._is_katakana_loanword(entry.surface, "glossary")
        return {
            "surface": entry.surface,
            "base_form": entry.surface,
            "reading": entry.reading or hira,
            "romaji": romaji,
            "meaning": entry.meaning,
            "masked": not reveal_all,
            "pos": "glossary",
            "pos_raw": "glossary",
            "pos_color": POS_COLORS["glossary"],
            "is_glossary": True,
            "glossary_profile": entry.source_profile,
            "glossary_notes": entry.notes,
            "grammar_hint": None,
            "is_katakana_loanword": is_loanword,
            "katakana_origin": (
                self._katakana_origin_hint(entry.surface, romaji, entry.meaning)
                if is_loanword
                else None
            ),
            "lang": DEFAULT_LANGUAGE,
        }

    def analyze_sentence(
        self,
        text: str,
        profile_name: str = "general",
        reveal_all: bool = False,
    ) -> Dict[str, Any]:
        """Segment ``text`` using glossary pre-tokenization + fugashi + pykakasi + jamdict."""
        cleaned = (text or "").strip()
        if not cleaned:
            return {
                "language": DEFAULT_LANGUAGE,
                "profile": profile_name,
                "sentence": "",
                "sentence_hiragana": "",
                "sentence_romaji": "",
                "sentence_translation": "",
                "sentence_masked": not reveal_all,
                "tokens": [],
                "token_count": 0,
            }

        g_ver = int(getattr(self.glossary_manager, "version", 0))
        cache_key = (cleaned, profile_name, g_ver, bool(reveal_all))
        with self._sentence_cache_lock:
            cached = self._sentence_cache.get(cache_key)
            if cached is not None:
                self._sentence_cache.move_to_end(cache_key)
                return copy.deepcopy(cached)

        segments = self.glossary_manager.pre_tokenize(cleaned, profile_name=profile_name)
        tokens: List[Dict[str, Any]] = []
        sentence_hira_parts: List[str] = []
        sentence_romaji_parts: List[str] = []

        _small_kana = {"ァ", "ィ", "ゥ", "ェ", "ォ", "ャ", "ュ", "ョ", "ッ", "ー"}

        for seg in segments:
            if seg.is_glossary and seg.entry is not None:
                tok = self._entry_to_token(seg.entry, reveal_all=reveal_all)
                tokens.append(tok)
                sentence_hira_parts.append(tok["reading"])
                sentence_romaji_parts.append(tok["romaji"])
                continue

            grouped_words: List[Tuple[str, Any]] = []
            raw_tokens = (
                self._tagger(seg.text)
                if self._tagger is not None
                else self._pure_python_tokenize(seg.text)
            )
            for word in raw_tokens:
                surface = word.surface
                if not surface or surface.isspace():
                    continue
                if (
                    grouped_words
                    and surface in _small_kana
                    and any("\u30A1" <= ch <= "\u30F6" for ch in grouped_words[-1][0])
                ):
                    prev_surface, prev_word = grouped_words[-1]
                    grouped_words[-1] = (prev_surface + surface, prev_word)
                else:
                    grouped_words.append((surface, word))

            for surface, word in grouped_words:
                feat = word.feature
                pos1 = getattr(feat, "pos1", "") or ""
                pos2 = getattr(feat, "pos2", "") or ""
                pos_cat = self._classify_pos(pos1, pos2)

                if surface.isdigit():
                    tokens.append(
                        {
                            "surface": surface,
                            "base_form": surface,
                            "reading": surface,
                            "romaji": surface,
                            "meaning": surface,
                            "masked": False,
                            "pos": "other",
                            "pos_raw": "数詞",
                            "pos_color": POS_COLORS["other"],
                            "is_glossary": False,
                            "glossary_profile": None,
                            "glossary_notes": "",
                            "grammar_hint": None,
                            "is_katakana_loanword": False,
                            "katakana_origin": None,
                            "lang": DEFAULT_LANGUAGE,
                        }
                    )
                    sentence_hira_parts.append(surface)
                    sentence_romaji_parts.append(surface)
                    continue

                if pos_cat == "punctuation":
                    tokens.append(
                        {
                            "surface": surface,
                            "base_form": surface,
                            "reading": surface,
                            "romaji": surface,
                            "meaning": "punctuation",
                            "masked": False,
                            "pos": "punctuation",
                            "pos_raw": pos1,
                            "pos_color": POS_COLORS["other"],
                            "is_glossary": False,
                            "glossary_profile": None,
                            "glossary_notes": "",
                            "grammar_hint": None,
                            "is_katakana_loanword": False,
                            "katakana_origin": None,
                            "lang": DEFAULT_LANGUAGE,
                        }
                    )
                    sentence_hira_parts.append(surface)
                    sentence_romaji_parts.append(surface)
                    continue

                lemma = getattr(feat, "lemma", None) or surface
                if "-" in lemma and not surface.startswith("-"):
                    lemma = lemma.split("-")[0]

                if surface != word.surface:
                    # Merged katakana token (e.g. ピーチ + ィ -> ピーチィ)
                    lemma = surface
                    kana = surface
                else:
                    kana = getattr(feat, "kana", None) or getattr(feat, "pron", None) or surface

                hira, romaji = self._to_hiragana_and_romaji(kana)
                if not hira or hira == surface and any("\u4e00" <= c <= "\u9fff" for c in surface):
                    hira, romaji = self._to_hiragana_and_romaji(surface)

                hira, romaji = self._normalize_particle_reading(surface, pos_cat, hira, romaji)
                meaning = self._lookup_english(lemma, surface)
                grammar_hint = PARTICLE_GRAMMAR_HINTS.get(surface) if pos_cat == "particle" else None
                is_loanword = self._is_katakana_loanword(surface, pos_cat)
                katakana_origin = (
                    self._katakana_origin_hint(surface, romaji, meaning) if is_loanword else None
                )

                tokens.append(
                    {
                        "surface": surface,
                        "base_form": lemma,
                        "reading": hira,
                        "romaji": romaji,
                        "meaning": meaning,
                        "masked": not reveal_all,
                        "pos": pos_cat,
                        "pos_raw": pos1,
                        "pos_color": POS_COLORS.get(pos_cat, POS_COLORS["other"]),
                        "is_glossary": False,
                        "glossary_profile": None,
                        "glossary_notes": "",
                        "grammar_hint": grammar_hint,
                        "is_katakana_loanword": is_loanword,
                        "katakana_origin": katakana_origin,
                        "lang": DEFAULT_LANGUAGE,
                    }
                )
                sentence_hira_parts.append(hira)
                sentence_romaji_parts.append(romaji)

        sentence_translation = self._build_sentence_translation(tokens)

        result = {
            "language": DEFAULT_LANGUAGE,
            "profile": profile_name,
            "sentence": cleaned,
            "sentence_hiragana": "".join(sentence_hira_parts),
            "sentence_romaji": " ".join(p for p in sentence_romaji_parts if p).strip(),
            "sentence_translation": sentence_translation,
            "sentence_masked": not reveal_all,
            "tokens": tokens,
            "token_count": sum(1 for t in tokens if t["pos"] != "punctuation"),
        }
        with self._sentence_cache_lock:
            self._sentence_cache[cache_key] = copy.deepcopy(result)
            self._sentence_cache.move_to_end(cache_key)
            while len(self._sentence_cache) > self._sentence_cache_max:
                self._sentence_cache.popitem(last=False)
        return result

    @staticmethod
    def _select_primary_block(analyzed_blocks: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], int]:
        """Rank substantive dialogue/prompt blocks above tiny corner HUD artifacts."""
        best_idx = 0
        best_score = -1
        for idx, block in enumerate(analyzed_blocks):
            sentence = str(block.get("sentence") or "")
            zone = str(block.get("zone") or "")
            score = min(len(sentence), 40) * 3
            if "Dialogue" in zone:
                score += 30
            elif "Prompt" in zone:
                score += 20
            elif "Quest" in zone:
                score += 10
            if int(block.get("token_count", 0)) >= 2:
                score += 15
            if score > best_score:
                best_score = score
                best_idx = idx
        return analyzed_blocks[best_idx], best_idx

    def analyze_blocks(
        self,
        regions: List[Dict[str, Any]],
        profile_name: str = "general",
        reveal_all: bool = False,
    ) -> Dict[str, Any]:
        """Analyze every detected text region from a full-screen game capture."""
        analyzed_blocks: List[Dict[str, Any]] = []
        for idx, region in enumerate(regions):
            text = str(region.get("text") or "").strip()
            if not text:
                continue
            analysis = self.analyze_sentence(
                text=text,
                profile_name=profile_name,
                reveal_all=reveal_all,
            )
            analyzed_blocks.append(
                {
                    "id": region.get("id", idx),
                    "zone": region.get("zone", "Screen"),
                    "box": region.get("box"),
                    "norm_box": region.get("norm_box"),
                    **analysis,
                }
            )

        combined_sentence = "\n".join(b["sentence"] for b in analyzed_blocks)
        if analyzed_blocks:
            primary, primary_idx = self._select_primary_block(analyzed_blocks)
        else:
            primary = self.analyze_sentence("", profile_name=profile_name, reveal_all=reveal_all)
            primary_idx = 0
        return {
            "language": DEFAULT_LANGUAGE,
            "profile": profile_name,
            "block_count": len(analyzed_blocks),
            "blocks": analyzed_blocks,
            "combined_sentence": combined_sentence,
            "primary_analysis": primary,
            "primary_block_index": primary_idx,
        }


class LanguageAnalyzerRegistry:
    """Scalable registry of language analyzers (hardcoded to 'ja' in v1)."""

    _factories: Dict[str, Callable[..., BaseLanguageAnalyzer]] = {
        "ja": JapaneseNLPAnalyzer,
    }

    @classmethod
    def supported_languages(cls) -> Tuple[str, ...]:
        return tuple(cls._factories.keys())

    @classmethod
    def register(cls, lang_code: str, factory: Callable[..., BaseLanguageAnalyzer]) -> None:
        normalized = lang_code.strip().lower()
        if not normalized:
            raise ValueError("Language code cannot be empty.")
        cls._factories[normalized] = factory

    @classmethod
    def get_analyzer(
        cls,
        lang_code: str = DEFAULT_LANGUAGE,
        **kwargs: Any,
    ) -> BaseLanguageAnalyzer:
        normalized = (lang_code or DEFAULT_LANGUAGE).strip().lower()
        if normalized not in SUPPORTED_LANGUAGES or normalized not in cls._factories:
            raise UnsupportedLanguageError(
                f"Language '{lang_code}' is not enabled in LexiLens v1. "
                f"Supported languages: {', '.join(SUPPORTED_LANGUAGES)}."
            )
        return cls._factories[normalized](**kwargs)

