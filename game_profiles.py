"""Per-game screen layout presets, HUD noise filters, speaker-name splitting,
and opt-in community glossary import for LexiLens.

Azur Promilia 16:9 layout coordinates and curated starter glossary entries are
adapted from ph1-st/game-translation-hud (MIT License).
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Tuple

AZUR_PROMILIA_DRIVE_INDEX = (
    "https://drive.google.com/drive/folders/1kxJOPALzPs-75gMVhur73Qwe-cMIgiDE?usp=sharing"
)

GAME_PRESETS: Dict[str, Dict[str, Any]] = {
    "generic": {
        "id": "generic",
        "display_name": "Generic (Full Screen)",
        "game_slug": "generic",
        "database_index_url": "",
        "process_names": [],
        "process_patterns": [],
        "title_patterns": [],
        "aspect": 16 / 9,
        "regions": {},
        "ignore_zones": [],
        "has_glossary": False,
    },
    "azur-promilia": {
        "id": "azur-promilia",
        "display_name": "Azur Promilia (JP)",
        "game_slug": "azur-promilia",
        "database_index_url": AZUR_PROMILIA_DRIVE_INDEX,
        "process_names": [
            "AzurPromiliaJP.exe",
            "AzurPromilia.exe",
            "AzurPromilia_JP.exe",
            "アズールプロミリア.exe",
        ],
        "process_patterns": [r"azur\s*promilia", r"promilia", r"アズールプロミリア"],
        "title_patterns": [r"azur\s*promilia", r"promilia", r"アズールプロミリア"],
        "aspect": 16 / 9,
        "regions": {
            "dialogue_band": {"x": 0.14, "y": 0.675, "w": 0.72, "h": 0.305},
            "dialogue": {"x": 0.15, "y": 0.745, "w": 0.70, "h": 0.23},
            "speaker": {"x": 0.35, "y": 0.745, "w": 0.30, "h": 0.068},
            "speaker_npc": {"x": 0.35, "y": 0.685, "w": 0.30, "h": 0.050},
            "quest_tracker": {"x": 0.0, "y": 0.22, "w": 0.25, "h": 0.11},
            "interact_prompt": {"x": 0.50, "y": 0.45, "w": 0.32, "h": 0.09},
            "key_hints": {"x": 0.80, "y": 0.62, "w": 0.19, "h": 0.12},
        },
        "ignore_zones": [
            {"name": "cutscene_controls", "x": 0.83, "y": 0.015, "w": 0.16, "h": 0.05},
            {"name": "uid_strip", "x": 0.0, "y": 0.955, "w": 0.22, "h": 0.045},
            {"name": "ping_fps", "x": 0.88, "y": 0.0, "w": 0.12, "h": 0.04},
        ],
        "has_glossary": True,
        "glossary_profile_name": "azur_promilia",
    },
}

# MIT-licensed starter glossary from ph1-st/game-translation-hud (games/azur-promilia/glossary.yaml)
AZUR_PROMILIA_GLOSSARY_TERMS: List[Dict[str, str]] = [
    {"surface": "テララ", "meaning": "Terara", "pos": "character", "notes": ""},
    {"surface": "ルルカ", "meaning": "Luluka", "pos": "character", "notes": ""},
    {"surface": "ルミィ", "meaning": "Lumie", "pos": "character", "notes": ""},
    {"surface": "シンフォーリア", "meaning": "Symphoria", "pos": "character", "notes": ""},
    {"surface": "村長", "meaning": "Village Chief", "pos": "character", "notes": ""},
    {"surface": "アビイ", "meaning": "Abby", "pos": "character", "notes": ""},
    {"surface": "カタル", "meaning": "Katal", "pos": "character", "notes": ""},
    {"surface": "リリカ", "meaning": "Lilica", "pos": "character", "notes": ""},
    {"surface": "ソール", "meaning": "Sol", "pos": "character", "notes": ""},
    {"surface": "エンカク", "meaning": "Enkaku", "pos": "character", "notes": ""},
    {"surface": "ティティ", "meaning": "Titi", "pos": "character", "notes": ""},
    {"surface": "ポーヤ", "meaning": "Poya", "pos": "character", "notes": ""},
    {"surface": "ウーチ", "meaning": "Uchi", "pos": "character", "notes": ""},
    {"surface": "ラル", "meaning": "Lal", "pos": "character", "notes": ""},
    {"surface": "モモ", "meaning": "Momo", "pos": "character", "notes": ""},
    {"surface": "ティナナ", "meaning": "Tinana", "pos": "character", "notes": ""},
    {"surface": "ミィティ", "meaning": "Mitty", "pos": "character", "notes": ""},
    {"surface": "アダイヤ", "meaning": "Adaiya", "pos": "character", "notes": ""},
    {"surface": "村民たち", "meaning": "Villagers", "pos": "character", "notes": ""},
    {"surface": "シフォン", "meaning": "Chiffon", "pos": "character", "notes": ""},
    {"surface": "星臨者", "meaning": "Starfallen One", "pos": "term", "notes": "player character's title"},
    {"surface": "ソザンカ", "meaning": "Sozanka", "pos": "term", "notes": "deity / honorific 'Lady Sozanka'"},
    {"surface": "シャルル村", "meaning": "Charles Village", "pos": "place", "notes": ""},
    {"surface": "芽吹の谷", "meaning": "Budding Valley", "pos": "place", "notes": ""},
    {"surface": "キボ", "meaning": "Kibo", "pos": "term", "notes": "companion creatures"},
    {"surface": "スターリンク", "meaning": "Star Link", "pos": "term", "notes": ""},
    {"surface": "ステラカード", "meaning": "Stella Card", "pos": "item", "notes": ""},
    {"surface": "満腹度", "meaning": "Satiety", "pos": "term", "notes": ""},
    {"surface": "パモーラ", "meaning": "Pamora", "pos": "character", "notes": "a great bird of the Winged Folk"},
    {"surface": "スカイホーク", "meaning": "Skyhawk", "pos": "character", "notes": "the Winged Folk's hawks"},
    {"surface": "カニア", "meaning": "Kania", "pos": "character", "notes": ""},
    {"surface": "翼人", "meaning": "Winged Folk", "pos": "faction", "notes": ""},
    {"surface": "凶獣", "meaning": "fiendbeast", "pos": "term", "notes": "rampaging beasts plaguing the valley"},
    {"surface": "鷹主", "meaning": "Hawkmaster", "pos": "term", "notes": "a title"},
    {"surface": "パミー族", "meaning": "Pami", "pos": "faction", "notes": ""},
    {"surface": "ボアラーガ", "meaning": "Boaraga", "pos": "term", "notes": "a creature"},
    {"surface": "タキトビ", "meaning": "takitobi", "pos": "item", "notes": "a fish the Skyhawks love"},
    {"surface": "風隠れ岩", "meaning": "Windveil Rock", "pos": "place", "notes": ""},
    {"surface": "タナの火祭り", "meaning": "Tana Fire Festival", "pos": "term", "notes": ""},
]

# Noise regexes for game HUD clutter (HP counters, UID, ping, FPS, damage numbers)
_NOISE_PATTERNS = [
    re.compile(r"^UID[:\s]*\d+$", re.I),
    re.compile(r"^\d+\s*ms$", re.I),
    re.compile(r"^\d+\s*fps$", re.I),
    re.compile(r"^\d+\s*/\s*\d+$"),
    re.compile(r"^(?:Lv\.?)?\d+[kKmM%]?$", re.I),
    re.compile(r"^(?:AUTO|SKIP|x?\d(?:\.\d)?)$", re.I),
]


def get_preset(preset_id: str) -> Dict[str, Any]:
    return GAME_PRESETS.get(preset_id or "generic", GAME_PRESETS["generic"])


def list_presets_summary() -> List[Dict[str, Any]]:
    return [
        {
            "id": p["id"],
            "display_name": p["display_name"],
            "database_index_url": p["database_index_url"],
            "has_dialogue_band": "dialogue_band" in p.get("regions", {}),
            "has_glossary": bool(p.get("has_glossary")),
        }
        for p in GAME_PRESETS.values()
    ]


def _in_rect(cx: float, cy: float, rect: Dict[str, float], pad: float = 0.0) -> bool:
    x = rect["x"] - pad
    y = rect["y"] - pad
    w = rect["w"] + pad * 2
    h = rect["h"] + pad * 2
    return x <= cx <= x + w and y <= cy <= y + h


_TELEMETRY_NOISE_RE = re.compile(r"(?:MHz|GHz|FPS|GPU|CPU|RPM|LAT|°C|℃|UID[:\s]*\d{5,}|\d{9,})", re.I)
_TOP_TELEMETRY_RE = re.compile(r"(?:℃|°C|MHz|MH[=zZ]?|FPS|GPU|CPU|CPLI|GPLJ|RPM)", re.I)
_NOISY_2KANA = frozenset({"たた", "かか", "なな", "かな", "たか", "だな", "から", "けど", "のに", "まま", "よよ"})


def is_hud_noise(
    text: str,
    norm_box: Optional[Dict[str, float]],
    preset_id: str = "generic",
) -> bool:
    """Return True if an OCR region looks like HUD clutter (UID, ping, FPS, HP bar, etc.)."""
    clean = re.sub(r"\s+", "", str(text or "").strip())
    if not clean:
        return True
    for pat in _NOISE_PATTERNS:
        if pat.fullmatch(clean):
            return True
    if _TELEMETRY_NOISE_RE.search(clean):
        return True

    bare_kana = re.sub(r"[\s。、！？!?…・「」『』()（）.,\-_=+◆◇●○■□▲△▼▽★☆•※►▶→⇒]+", "", clean)
    if bare_kana in _NOISY_2KANA or (
        len(bare_kana) == 2 and bare_kana[0] == bare_kana[1] and "\u3040" <= bare_kana[0] <= "\u309f"
    ):
        return True

    if norm_box:
        ny = float(norm_box.get("y", 1.0))
        if ny < 0.048:
            alnum_cnt = len(re.findall(r"[0-9A-Za-z]", clean))
            jp_cnt = len(re.findall(r"[\u3040-\u30ff\u4e00-\u9fff]", clean))
            if _TOP_TELEMETRY_RE.search(clean) or (
                alnum_cnt >= 4 and (jp_cnt <= 4 or alnum_cnt >= jp_cnt)
            ):
                return True

    preset = get_preset(preset_id)
    if norm_box:
        cx = float(norm_box.get("x", 0.0)) + float(norm_box.get("w", 0.0)) / 2.0
        cy = float(norm_box.get("y", 0.0)) + float(norm_box.get("h", 0.0)) / 2.0
        ny = float(norm_box.get("y", 1.0))
        nh = float(norm_box.get("h", 0.0))
        jp_chars = re.findall(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]", clean)
        if len(jp_chars) == 1 and (len(clean) > 1 or (cx >= 0.72 and cy >= 0.72)):
            return True
        if nh > 0.065 and len(jp_chars) <= 3 and ny < 0.70:
            return True
        if preset.get("ignore_zones"):
            for zone in preset["ignore_zones"]:
                if _in_rect(cx, cy, zone):
                    return True
    return False


def _union_boxes(items: List[Dict[str, Any]]) -> Tuple[Optional[List[int]], Optional[Dict[str, float]]]:
    boxes = [r["box"] for r in items if isinstance(r.get("box"), list) and len(r["box"]) >= 4]
    norm_boxes = [r["norm_box"] for r in items if isinstance(r.get("norm_box"), dict)]

    union_box: Optional[List[int]] = None
    if boxes:
        x1 = min(int(b[0]) for b in boxes)
        y1 = min(int(b[1]) for b in boxes)
        x2 = max(int(b[0]) + int(b[2]) for b in boxes)
        y2 = max(int(b[1]) + int(b[3]) for b in boxes)
        union_box = [x1, y1, max(1, x2 - x1), max(1, y2 - y1)]

    union_norm: Optional[Dict[str, float]] = None
    if norm_boxes:
        nx1 = min(float(b["x"]) for b in norm_boxes)
        ny1 = min(float(b["y"]) for b in norm_boxes)
        nx2 = max(float(b["x"]) + float(b["w"]) for b in norm_boxes)
        ny2 = max(float(b["y"]) + float(b["h"]) for b in norm_boxes)
        union_norm = {
            "x": round(nx1, 4),
            "y": round(ny1, 4),
            "w": round(max(0.01, nx2 - nx1), 4),
            "h": round(max(0.01, ny2 - ny1), 4),
        }
    return union_box, union_norm


def _guess_alignment(cx: float, preset_id: str, cy: float, w: float = 0.0, x: float = 0.0) -> str:
    if preset_id == "azur-promilia":
        key_hints = GAME_PRESETS["azur-promilia"]["regions"].get("key_hints")
        if key_hints and _in_rect(cx, cy, key_hints, pad=0.04):
            # Keep wide right-side dialogue choice pills left-aligned so they stay inside the pill
            is_compact_right_hint = x >= 0.80 or (0.0 < w < 0.16 and (x + w) >= 0.86)
            return "right" if is_compact_right_hint else "left"
        quest = GAME_PRESETS["azur-promilia"]["regions"].get("quest_tracker")
        if quest and _in_rect(cx, cy, quest, pad=0.04):
            return "left"
        if x >= 0.82 or (cx >= 0.82 and (w == 0.0 or w < 0.18)):
            return "right"
        if 0.30 <= cx <= 0.70 and cy >= 0.68:
            return "center"
        return "left"
    if cx >= 0.72:
        return "right"
    if 0.30 <= cx <= 0.70 and cy >= 0.68:
        return "center"
    return "left"


_COUNTER_HEAD_RE = re.compile(r"^(?:層|階|個|回|秒|分|時間|日|枚|本|体|人|章|話|波|戦|勝|敗|連|倍|級|段|%|％)\b")
_BOTTOM_BAR_ICON_SEP_RE = re.compile(r"(?:[4AＢBＸXＹY]{0,2}[0０OＯ◎○〇①②③④⑤⑥⑦⑧⑨]+[AＢBＸXＹY・\-ー,、\s]*)")
_SHORTCUT_JP_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")


def _split_horizontal_shortcut_regions(
    kept: List[Tuple[Dict[str, Any], Optional[Dict[str, float]]]],
) -> List[Tuple[Dict[str, Any], Optional[Dict[str, float]]]]:
    """Split glued bottom-bar controller shortcut prompts separated by misread round button glyphs."""
    out: List[Tuple[Dict[str, Any], Optional[Dict[str, float]]]] = []
    for reg, snb in kept:
        if not (
            isinstance(snb, dict)
            and float(snb.get("y", 0.0)) >= 0.88
            and float(snb.get("h", 1.0)) <= 0.065
            and float(snb.get("w", 0.0)) >= 0.10
        ):
            out.append((reg, snb))
            continue

        txt = str(reg.get("text") or "").strip()
        if not txt:
            out.append((reg, snb))
            continue

        raw_chunks: List[Tuple[str, int, int, bool]] = []
        cursor = 0
        for m in _BOTTOM_BAR_ICON_SEP_RE.finditer(txt):
            if m.start() > cursor:
                raw_chunks.append((txt[cursor : m.start()], cursor, m.start(), cursor > 0))
            cursor = m.end()
        if cursor < len(txt):
            raw_chunks.append((txt[cursor:], cursor, len(txt), cursor > 0))

        valid_chunks: List[Tuple[str, int, int]] = []
        has_counter_collision = False
        for piece, s_idx, e_idx, after_sep in raw_chunks:
            cleaned = piece.strip(" ・-ー,、.。　")
            if not cleaned:
                continue
            if after_sep and _COUNTER_HEAD_RE.match(cleaned):
                has_counter_collision = True
                break
            if len(_SHORTCUT_JP_RE.findall(cleaned)) >= 2:
                left_trim = piece.find(cleaned)
                adj_s = s_idx + max(0, left_trim)
                adj_e = adj_s + len(cleaned)
                valid_chunks.append((cleaned, adj_s, adj_e))

        if has_counter_collision or len(valid_chunks) < 2:
            out.append((reg, snb))
            continue

        total_len = max(1, len(txt))
        orig_box = reg.get("box")
        orig_nb = reg.get("norm_box")
        for chunk_txt, s_idx, e_idx in valid_chunks:
            f0 = s_idx / total_len
            f1 = e_idx / total_len
            sub_snb = {
                "x": round(float(snb["x"]) + f0 * float(snb["w"]), 4),
                "y": float(snb["y"]),
                "w": round(max(0.02, (f1 - f0) * float(snb["w"])), 4),
                "h": float(snb["h"]),
            }
            sub_reg = dict(reg)
            sub_reg["text"] = chunk_txt
            if isinstance(orig_nb, dict):
                sub_reg["norm_box"] = {
                    "x": round(float(orig_nb["x"]) + f0 * float(orig_nb["w"]), 4),
                    "y": float(orig_nb["y"]),
                    "w": round(max(0.02, (f1 - f0) * float(orig_nb["w"])), 4),
                    "h": float(orig_nb["h"]),
                }
            if isinstance(orig_box, list) and len(orig_box) >= 4:
                bx, by, bw, bh = float(orig_box[0]), float(orig_box[1]), float(orig_box[2]), float(orig_box[3])
                sub_reg["box"] = [
                    int(round(bx + f0 * bw)),
                    int(round(by)),
                    max(12, int(round((f1 - f0) * bw))),
                    int(round(bh)),
                ]
            out.append((sub_reg, sub_snb))
    return out


def filter_and_group_regions(
    regions: List[Dict[str, Any]],
    preset_id: str = "generic",
    scan_mode: str = "all",
    capture_norm_offset: Optional[Dict[str, float]] = None,
    learned_dialogue_band: Optional[Dict[str, float]] = None,
) -> List[Dict[str, Any]]:
    """Filter HUD clutter, optionally restrict to the dialogue band, and merge dialogue
    rows + speaker name lines into clean structured regions.
    """
    if not regions:
        return []

    preset = get_preset(preset_id)
    preset_regions = preset.get("regions") or {}
    dialogue_band = preset_regions.get("dialogue_band") or learned_dialogue_band

    def _to_screen_norm(nb: Optional[Dict[str, float]]) -> Optional[Dict[str, float]]:
        if not nb:
            return None
        if not capture_norm_offset:
            return nb
        ox = float(capture_norm_offset.get("x", 0.0))
        oy = float(capture_norm_offset.get("y", 0.0))
        ow = float(capture_norm_offset.get("w", 1.0))
        oh = float(capture_norm_offset.get("h", 1.0))
        return {
            "x": ox + float(nb.get("x", 0.0)) * ow,
            "y": oy + float(nb.get("y", 0.0)) * oh,
            "w": float(nb.get("w", 0.0)) * ow,
            "h": float(nb.get("h", 0.0)) * oh,
        }

    kept: List[Tuple[Dict[str, Any], Optional[Dict[str, float]]]] = []
    for reg in regions:
        text = str(reg.get("text") or "").strip()
        screen_norm = _to_screen_norm(reg.get("norm_box"))
        if is_hud_noise(text, screen_norm, preset_id=preset_id):
            continue
        if scan_mode == "dialogue" and dialogue_band and screen_norm:
            cx = screen_norm["x"] + screen_norm["w"] / 2.0
            cy = screen_norm["y"] + screen_norm["h"] / 2.0
            if not _in_rect(cx, cy, dialogue_band, pad=0.025):
                continue
        kept.append((reg, screen_norm))

    kept = _split_horizontal_shortcut_regions(kept)
    if not kept:
        return []

    # In generic mode with scan_mode != "dialogue", keep regions flat with clean kind/align tags
    # (auto-promoting lines inside an auto-learned dialogue band when available).
    if preset_id != "azur-promilia":
        out: List[Dict[str, Any]] = []
        for idx, (reg, snb) in enumerate(kept):
            cx = (snb["x"] + snb["w"] / 2.0) if snb else 0.1
            cy = (snb["y"] + snb["h"] / 2.0) if snb else 0.1
            txt = str(reg.get("text") or "").strip()
            has_punct = any(p in txt for p in ("。", "！", "？", "…", "!", "?", "・・"))
            item = dict(reg)
            item["id"] = idx
            if (
                learned_dialogue_band
                and snb
                and not _is_ui_action_word(txt)
                and _in_rect(cx, cy, learned_dialogue_band, pad=0.02)
                and 0.20 <= cx <= 0.80
                and (len(txt) >= 12 or has_punct)
            ):
                item.setdefault("kind", "dialogue")
                item.setdefault("align", "center")
                item.setdefault("zone", "Dialogue")
            else:
                item.setdefault("kind", "hud")
                item.setdefault("align", _guess_alignment(cx, preset_id, cy))
            out.append(item)
        return out

    # Azur Promilia layout: separate dialogue rows + speaker name from HUD elements
    dialogue_rect = preset_regions.get("dialogue", {"x": 0.15, "y": 0.745, "w": 0.70, "h": 0.23})
    speaker_rect = preset_regions.get("speaker", {"x": 0.35, "y": 0.745, "w": 0.30, "h": 0.068})
    speaker_npc_rect = preset_regions.get("speaker_npc", {"x": 0.35, "y": 0.685, "w": 0.30, "h": 0.050})

    speaker_candidates: List[Tuple[Dict[str, Any], Dict[str, float]]] = []
    dialogue_rows: List[Tuple[Dict[str, Any], Dict[str, float]]] = []
    hud_items: List[Dict[str, Any]] = []

    for reg, snb in kept:
        if not snb:
            item = dict(reg)
            item["kind"] = "hud"
            item["align"] = "left"
            hud_items.append(item)
            continue

        cx = snb["x"] + snb["w"] / 2.0
        cy = snb["y"] + snb["h"] / 2.0
        text = str(reg.get("text") or "").strip()

        has_sentence_punct = any(p in text for p in ("。", "！", "？", "…", "!", "?", "・・"))
        has_internal_comma = "、" in text.strip("、.,・ ")
        has_dlg_punct = has_sentence_punct or has_internal_comma

        if _is_ui_action_word(text):
            item = dict(reg)
            item["kind"] = "hud"
            item["align"] = "center" if 0.30 <= cx <= 0.70 else _guess_alignment(cx, preset_id, cy)
            hud_items.append(item)
            continue

        is_centered_short = (
            len(text) <= 16
            and 0.30 <= cx <= 0.70
            and not has_dlg_punct
        )
        in_spk_band = _in_rect(cx, cy, speaker_npc_rect, pad=0.015) or _in_rect(
            cx, cy, speaker_rect, pad=0.015
        )
        in_dlg_band = _in_rect(cx, cy, dialogue_rect, pad=0.02)
        looks_like_dialogue = (
            scan_mode == "dialogue"
            or len(text) >= 10
            or has_dlg_punct
        )

        if is_centered_short and in_spk_band:
            speaker_candidates.append((reg, snb))
        elif (
            in_dlg_band
            and 0.18 <= cx <= 0.82
            and looks_like_dialogue
            and not _SHOP_COUNTER_RE.match(text)
        ):
            dialogue_rows.append((reg, snb))
        else:
            item = dict(reg)
            item["kind"] = "hud"
            item["align"] = _guess_alignment(cx, preset_id, cy, w=snb["w"], x=snb["x"])
            hud_items.append(item)

    if speaker_candidates:
        spk_y = min(p[1]["y"] for p in speaker_candidates)
        promoted_idxs: List[int] = []
        for h_idx, h_item in enumerate(hud_items):
            h_nb = h_item.get("norm_box")
            if not isinstance(h_nb, dict):
                continue
            h_txt = str(h_item.get("text") or "").strip()
            if _is_ui_action_word(h_txt) or _SHOP_COUNTER_RE.match(h_txt):
                continue
            h_cx = float(h_nb["x"]) + float(h_nb["w"]) / 2.0
            h_cy = float(h_nb["y"]) + float(h_nb["h"]) / 2.0
            if (
                _in_rect(h_cx, h_cy, dialogue_rect, pad=0.02)
                and 0.20 <= h_cx <= 0.80
                and float(h_nb["y"]) >= spk_y + 0.01
            ):
                promoted_idxs.append(h_idx)
        for h_idx in reversed(promoted_idxs):
            p_item = hud_items.pop(h_idx)
            dialogue_rows.append((p_item, p_item["norm_box"]))

    result: List[Dict[str, Any]] = []

    # Pair speaker name with dialogue rows strictly below it
    speaker_text = ""
    if speaker_candidates and dialogue_rows:
        speaker_candidates.sort(key=lambda pair: pair[1]["y"])
        spk_reg, spk_snb = speaker_candidates[0]
        min_dlg_y = min(p[1]["y"] for p in dialogue_rows)
        max_dlg_bottom = max(p[1]["y"] + p[1]["h"] for p in dialogue_rows)
        if spk_snb["y"] < min_dlg_y + 0.015:
            speaker_text = str(spk_reg.get("text") or "").strip()
            for extra_reg, extra_snb in speaker_candidates[1:]:
                extra_txt = str(extra_reg.get("text") or "").strip()
                extra_has_punct = any(p in extra_txt for p in ("。", "！", "？", "…", "!", "?"))
                extra_gap = extra_snb["y"] - max_dlg_bottom
                if (len(extra_txt) <= 6 and not extra_has_punct) or extra_gap > 0.035:
                    ecx = extra_snb["x"] + extra_snb["w"] / 2.0
                    ecy = extra_snb["y"] + extra_snb["h"] / 2.0
                    item = dict(extra_reg)
                    item["kind"] = "hud"
                    item["align"] = "center" if 0.30 <= ecx <= 0.70 else _guess_alignment(ecx, preset_id, ecy, w=extra_snb["w"], x=extra_snb["x"])
                    hud_items.append(item)
                else:
                    dialogue_rows.append((extra_reg, extra_snb))
        else:
            for extra_reg, extra_snb in speaker_candidates:
                extra_txt = str(extra_reg.get("text") or "").strip()
                extra_has_punct = any(p in extra_txt for p in ("。", "！", "？", "…", "!", "?"))
                extra_gap = extra_snb["y"] - max_dlg_bottom
                if (len(extra_txt) <= 6 and not extra_has_punct) or extra_gap > 0.035:
                    ecx = extra_snb["x"] + extra_snb["w"] / 2.0
                    ecy = extra_snb["y"] + extra_snb["h"] / 2.0
                    item = dict(extra_reg)
                    item["kind"] = "hud"
                    item["align"] = "center" if 0.30 <= ecx <= 0.70 else _guess_alignment(ecx, preset_id, ecy, w=extra_snb["w"], x=extra_snb["x"])
                    hud_items.append(item)
                else:
                    dialogue_rows.append((extra_reg, extra_snb))
    elif speaker_candidates and not dialogue_rows:
        # Short centered labels without dialogue below them: tag nameplates as "speaker"
        # while keeping known UI buttons (Close/Back/Confirm) as "hud".
        if scan_mode == "dialogue":
            dialogue_rows.extend(speaker_candidates)
        else:
            for spk_reg, spk_snb in speaker_candidates:
                cx = spk_snb["x"] + spk_snb["w"] / 2.0
                cy = spk_snb["y"] + spk_snb["h"] / 2.0
                item = dict(spk_reg)
                if _is_ui_action_word(str(spk_reg.get("text") or "")):
                    item["kind"] = "hud"
                    item["align"] = "center" if 0.30 <= cx <= 0.70 else _guess_alignment(cx, preset_id, cy, w=spk_snb["w"], x=spk_snb["x"])
                else:
                    item["kind"] = "speaker"
                    item["align"] = "center"
                hud_items.append(item)

    if dialogue_rows:
        # Promote non-action fragments sitting on the exact same vertical row as dialogue_rows
        same_row_promoted: List[int] = []
        for h_idx, h_item in enumerate(hud_items):
            if h_item.get("kind") == "speaker":
                continue
            h_nb = h_item.get("norm_box")
            if not isinstance(h_nb, dict):
                continue
            h_txt = str(h_item.get("text") or "").strip()
            if _is_ui_action_word(h_txt) or _SHOP_COUNTER_RE.match(h_txt):
                continue
            h_cx = float(h_nb["x"]) + float(h_nb["w"]) / 2.0
            h_cy = float(h_nb["y"]) + float(h_nb["h"]) / 2.0
            if 0.18 <= h_cx <= 0.82 and any(
                abs(h_cy - (float(d_nb["y"]) + float(d_nb["h"]) / 2.0)) <= 0.020
                for _, d_nb in dialogue_rows
            ):
                same_row_promoted.append(h_idx)
        for h_idx in reversed(same_row_promoted):
            p_item = hud_items.pop(h_idx)
            dialogue_rows.append((p_item, p_item["norm_box"]))

        # Pull contiguous centered tutorial/body lines sitting just above dialogue_rows (bottom-up)
        pulled_any = True
        while pulled_any:
            pulled_any = False
            min_dlg_y = min(p[1]["y"] for p in dialogue_rows)
            candidate_idxs: List[Tuple[float, int]] = []
            for h_idx, h_item in enumerate(hud_items):
                if h_item.get("kind") == "speaker":
                    continue
                h_nb = h_item.get("norm_box")
                if not isinstance(h_nb, dict):
                    continue
                h_txt = str(h_item.get("text") or "").strip()
                if _is_ui_action_word(h_txt):
                    continue
                h_cx = float(h_nb["x"]) + float(h_nb["w"]) / 2.0
                h_cy = float(h_nb["y"]) + float(h_nb["h"]) / 2.0
                h_bottom = float(h_nb["y"]) + float(h_nb["h"])
                h_has_punct = any(p in h_txt for p in ("。", "！", "？", "…", "!", "?")) or (
                    "、" in h_txt.strip("、.,・ ")
                )
                row_gap = min_dlg_y - h_bottom
                if (
                    0.66 <= h_cy <= 0.76
                    and 0.22 <= h_cx <= 0.78
                    and (len(h_txt) >= 14 or h_has_punct)
                    and 0.0 <= row_gap <= 0.025
                ):
                    candidate_idxs.append((h_bottom, h_idx))
            if candidate_idxs:
                candidate_idxs.sort(reverse=True)
                best_idx = candidate_idxs[0][1]
                pulled_item = hud_items.pop(best_idx)
                dialogue_rows.append((pulled_item, pulled_item["norm_box"]))
                pulled_any = True

        # Only merge stacked dialogue lines that sit close vertically (never side-by-side buttons)
        dialogue_rows.sort(key=lambda pair: (round(pair[1]["y"] / 0.025), pair[1]["x"]))
        groups: List[List[Tuple[Dict[str, Any], Dict[str, float]]]] = []
        for pair in dialogue_rows:
            reg, snb = pair
            if not groups:
                groups.append([pair])
                continue
            prev_group = groups[-1]
            prev_y = max(p[1]["y"] + p[1]["h"] for p in prev_group)
            same_row = abs(snb["y"] - prev_group[-1][1]["y"]) < 0.022
            prev_x_end = prev_group[-1][1]["x"] + prev_group[-1][1]["w"]
            horiz_gap = snb["x"] - prev_x_end
            row_gap = snb["y"] - prev_y
            grp_min_x = min(p[1]["x"] for p in prev_group)
            grp_max_x = max(p[1]["x"] + p[1]["w"] for p in prev_group)
            no_horiz_overlap = (
                snb["x"] + snb["w"] < grp_min_x - 0.02
                or snb["x"] > grp_max_x + 0.02
            )
            if (same_row and horiz_gap > 0.22) or (not same_row and (row_gap > 0.065 or no_horiz_overlap)):
                groups.append([pair])
            else:
                prev_group.append(pair)

        # Pick largest/lowest group as primary dialogue, keep any other separated items as HUD
        groups.sort(key=lambda g: (sum(len(str(p[0].get("text") or "")) for p in g), g[0][1]["y"]), reverse=True)
        main_grp = sorted(groups[0], key=lambda pair: (pair[1]["y"], pair[1]["x"]))
        # Peel off a narrow centered topmost speaker nameplate (e.g. カニア) accidentally grouped into dialogue
        if len(main_grp) >= 2 and not speaker_text:
            top_reg, top_snb = main_grp[0]
            top_cx = float(top_snb["x"]) + float(top_snb["w"]) / 2.0
            top_w = float(top_snb["w"])
            top_bare = _UI_STRIP_RE.sub("", str(top_reg.get("text") or ""))
            top_has_punct = any(p in str(top_reg.get("text") or "") for p in ("。", "！", "？", "!", "?"))
            max_other_w = max(float(p[1]["w"]) for p in main_grp[1:])
            if (
                top_w <= 0.22
                and 0.36 <= top_cx <= 0.64
                and 1 <= len(top_bare) <= 10
                and not top_has_punct
                and max_other_w >= top_w * 1.6
            ):
                speaker_text = str(top_reg.get("text") or "").strip()
                main_grp = main_grp[1:]
        regs_only = [p[0] for p in main_grp]
        union_box, union_norm = _union_boxes(regs_only)
        merged_text = "".join(str(r.get("text") or "").strip() for r in regs_only)
        entry: Dict[str, Any] = {
            "id": 0,
            "text": merged_text,
            "zone": "Dialogue",
            "kind": "dialogue",
            "align": "center",
            "box": union_box,
            "norm_box": union_norm,
        }
        if speaker_text:
            entry["speaker"] = speaker_text
        result.append(entry)

        # Drop stray OCR fragments sitting inside the dialogue box (e.g. おい / "Hey!")
        dlg_x = float(union_norm["x"])
        dlg_y = float(union_norm["y"])
        dlg_w = float(union_norm["w"])
        dlg_h = float(union_norm["h"])
        bare_dlg = _UI_STRIP_RE.sub("", merged_text)
        filtered_hud_items: List[Dict[str, Any]] = []
        for h_item in hud_items:
            h_nb = h_item.get("norm_box")
            h_txt = str(h_item.get("text") or "").strip()
            if (
                h_item.get("kind") == "hud"
                and isinstance(h_nb, dict)
                and not _is_ui_action_word(h_txt)
            ):
                h_cx = float(h_nb["x"]) + float(h_nb["w"]) / 2.0
                h_cy = float(h_nb["y"]) + float(h_nb["h"]) / 2.0
                bare_h = _UI_STRIP_RE.sub("", h_txt)
                inside_dlg = (
                    (dlg_x - 0.01) <= h_cx <= (dlg_x + dlg_w + 0.01)
                    and (dlg_y - 0.01) <= h_cy <= (dlg_y + dlg_h + 0.01)
                )
                if inside_dlg and bare_h and (bare_h in bare_dlg or len(bare_h) <= 8):
                    continue
            filtered_hud_items.append(h_item)
        hud_items = filtered_hud_items

        for extra_grp in groups[1:]:
            for er, esnb in extra_grp:
                ecx = esnb["x"] + esnb["w"] / 2.0
                ecy = esnb["y"] + esnb["h"] / 2.0
                item = dict(er)
                item["kind"] = "hud"
                item["align"] = _guess_alignment(ecx, preset_id, ecy, w=esnb["w"], x=esnb["x"])
                hud_items.append(item)

    hud_items = _merge_wrapped_quest_lines(hud_items, preset_id=preset_id)
    hud_items = _merge_wrapped_hud_paragraphs(hud_items, preset_id=preset_id)

    has_dialogue = any(r.get("kind") == "dialogue" for r in result)
    if not has_dialogue:
        for item in hud_items:
            if item.get("kind") != "hud":
                continue
            nb = item.get("norm_box")
            if not isinstance(nb, dict):
                continue
            txt = str(item.get("text") or "").strip()
            if _is_ui_action_word(txt):
                continue
            w = float(nb.get("w", 0.0))
            h = float(nb.get("h", 0.0))
            cx = float(nb.get("x", 0.0)) + w / 2.0
            cy = float(nb.get("y", 0.0)) + h / 2.0
            has_punct = any(p in txt for p in ("。", "！", "？", "…", "!", "?", "、"))
            is_long_narration = len(txt) >= 18 and (w >= 0.26 or h >= 0.08)
            is_short_black_screen = len(hud_items) <= 2 and len(txt) >= 8 and (has_punct or len(txt) >= 14)
            if 0.28 <= cx <= 0.72 and 0.25 <= cy <= 0.76 and (is_long_narration or is_short_black_screen):
                item["kind"] = "dialogue"
                item["align"] = "center"
                item["zone"] = "Narration"
                break

    for item in hud_items:
        item["id"] = len(result)
        result.append(item)

    return result


_SHOP_COUNTER_RE = re.compile(r"^(?:本日|累計|週間|月間)?の?(?:購入上限|購入制限|在庫数?|所持数?|残り?)")
_QUEST_BULLET_PREFIXES = ("◆", "◇", "・", "●", "★", "-", "=")
_PARAGRAPH_STOP_PREFIXES = _QUEST_BULLET_PREFIXES + ("十", "+", "◆", "◇", "・", "推奨", "Lv", "LV")
_UI_ACTION_WORDS = frozenset(
    {
        "閉じる", "閉しる", "とじる", "戻る", "もどる", "確認", "スキップ", "次へ",
        "続ける", "はい", "いいえ", "決定", "キャンセル", "詳細", "完了", "受け取る",
        "開始", "終了",
    }
)
_DAKUTEN_FOLD = str.maketrans("じづどばでぐごだ", "しつとはてくこた")
_UI_ACTION_WORDS_FOLDED = frozenset(w.translate(_DAKUTEN_FOLD) for w in _UI_ACTION_WORDS)
_UI_STRIP_RE = re.compile(r"[\s。、！？!?…・「」『』()（）.,\-_=+◆◇●○■□▲△▼▽★☆•※►▶→⇒]+")
_LEADING_BTN_LETTER_RE = re.compile(r"^[ABXYabxy](?=[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff])")


def _is_ui_action_word(text: str) -> bool:
    """Return True if text matches a common UI action button (tolerating missing dakuten / button glyph)."""
    bare = _UI_STRIP_RE.sub("", str(text or ""))
    if not bare:
        return False
    bare = _LEADING_BTN_LETTER_RE.sub("", bare)
    return bare.translate(_DAKUTEN_FOLD) in _UI_ACTION_WORDS_FOLDED


_COMPLETE_QUEST_ENDINGS = (
    "話す", "向かう", "移動", "倒す", "探す", "調べる", "集める", "渡す",
    "戻る", "入る", "出る", "使う", "見る", "聞く", "完了", "達成", "報告",
)
_MAP_PIN_PREFIX_RE = re.compile(r"^[0-9０-９。◎○O〇・◆◇●★]+\s*[\u30a0-\u30ff\u4e00-\u9fff]")


def _merge_wrapped_quest_lines(
    hud_items: List[Dict[str, Any]],
    preset_id: str,
) -> List[Dict[str, Any]]:
    """Merge short wrapped continuation lines (e.g. 'する') onto the previous quest objective."""
    if preset_id != "azur-promilia" or len(hud_items) < 2:
        return hud_items

    quest_idxs: List[int] = []
    for idx, item in enumerate(hud_items):
        nb = item.get("norm_box")
        if not isinstance(nb, dict):
            continue
        x = float(nb.get("x", 0.0))
        y = float(nb.get("y", 0.0))
        if x <= 0.32 and 0.15 <= y <= 0.58:
            quest_idxs.append(idx)

    if len(quest_idxs) < 2:
        return hud_items

    quest_idxs.sort(key=lambda i: float(hud_items[i]["norm_box"]["y"]))
    merged_out: List[Dict[str, Any]] = []
    removed: set[int] = set()
    replaced: Dict[int, Dict[str, Any]] = {}

    prev_idx = quest_idxs[0]
    for cur_idx in quest_idxs[1:]:
        prev_item = replaced.get(prev_idx, hud_items[prev_idx])
        cur_item = hud_items[cur_idx]
        p_nb = prev_item["norm_box"]
        c_nb = cur_item["norm_box"]
        p_txt = str(prev_item.get("text") or "").strip()
        c_txt = str(cur_item.get("text") or "").strip()
        bare_c = re.sub(r"[\s。、！？!?…・「」『』()（）.,\-_=+]", "", c_txt)

        row_gap = float(c_nb["y"]) - (float(p_nb["y"]) + float(p_nb["h"]))
        x_delta = abs(float(c_nb["x"]) - float(p_nb["x"]))
        looks_like_continuation = bool(bare_c) and (
            len(bare_c) <= 4 or ("\u3040" <= bare_c[0] <= "\u30ff")
        )

        is_separate_objective = bool(_MAP_PIN_PREFIX_RE.match(c_txt)) or (
            p_txt.endswith(_COMPLETE_QUEST_ENDINGS) and c_txt.endswith(_COMPLETE_QUEST_ENDINGS)
        )
        can_merge_short = (
            not is_separate_objective
            and bool(bare_c)
            and 1 <= len(bare_c) <= 6
            and looks_like_continuation
            and not c_txt.startswith(_QUEST_BULLET_PREFIXES)
            and not c_txt.endswith(("・", "◆", "◇"))
            and len(p_txt) >= 8
            and not p_txt.endswith(("。", "！", "？"))
            and 0.0 <= row_gap <= 0.016
            and x_delta <= 0.045
        )
        has_warning_kw = any(
            kw in p_txt for kw in ("メインスト", "クエスト", "進行中", "完了して", "できません", "解放")
        )
        is_quest_warning_cont = (
            not is_separate_objective
            and bool(bare_c)
            and 1 <= len(bare_c) <= 22
            and not c_txt.startswith(("◆", "◇", "●", "★", "本"))
            and not re.match(r"^(?:・|[0-9０-９]+[.\s・])", c_txt)
            and len(p_txt) >= 8
            and 0.0 <= row_gap <= 0.016
            and x_delta <= 0.04
            and (
                (
                    has_warning_kw
                    and (
                        not p_txt.endswith(("。", "！", "？"))
                        or c_txt.startswith(("ー", "リ", "スト", "クエ", "、"))
                        or ("\u3040" <= bare_c[0] <= "\u30ff")
                    )
                )
                or (
                    len(p_txt) >= 14
                    and not p_txt.endswith(("。", "！", "？") + _COMPLETE_QUEST_ENDINGS)
                )
            )
        )
        can_merge = can_merge_short or is_quest_warning_cont
        if can_merge:
            union_box, union_norm = _union_boxes([prev_item, cur_item])
            new_item = dict(prev_item)
            new_item["text"] = f"{p_txt}{c_txt}"
            new_item["box"] = union_box
            new_item["norm_box"] = union_norm
            replaced[prev_idx] = new_item
            removed.add(cur_idx)
        else:
            prev_idx = cur_idx

    for idx, item in enumerate(hud_items):
        if idx in removed:
            continue
        merged_out.append(replaced.get(idx, item))
    return merged_out


def _merge_wrapped_hud_paragraphs(
    hud_items: List[Dict[str, Any]],
    preset_id: str,
) -> List[Dict[str, Any]]:
    """Merge multi-line wrapped tutorial/tooltip paragraphs for Azur Promilia HUD items."""
    if preset_id != "azur-promilia" or len(hud_items) < 2:
        return hud_items

    eligible_idxs: List[int] = []
    for idx, item in enumerate(hud_items):
        if item.get("kind") == "speaker":
            continue
        nb = item.get("norm_box")
        if not isinstance(nb, dict):
            continue
        txt = str(item.get("text") or "").strip()
        if _is_ui_action_word(txt):
            continue
        x = float(nb.get("x", 0.0))
        y = float(nb.get("y", 0.0))
        if x >= 0.86:
            continue
        if x <= 0.32 and float(nb.get("w", 0.0)) < 0.28 and 0.15 <= y <= 0.58:
            continue
        eligible_idxs.append(idx)

    if len(eligible_idxs) < 2:
        return hud_items

    eligible_idxs.sort(key=lambda i: (float(hud_items[i]["norm_box"]["y"]), float(hud_items[i]["norm_box"]["x"])))
    removed: set[int] = set()
    replaced: Dict[int, Dict[str, Any]] = {}

    prev_idx = eligible_idxs[0]
    last_line_h = float(hud_items[prev_idx]["norm_box"].get("h", 0.0))
    for cur_idx in eligible_idxs[1:]:
        prev_item = replaced.get(prev_idx, hud_items[prev_idx])
        cur_item = hud_items[cur_idx]
        p_nb = prev_item["norm_box"]
        c_nb = cur_item["norm_box"]
        p_txt = str(prev_item.get("text") or "").strip()
        c_txt = str(cur_item.get("text") or "").strip()

        row_gap = float(c_nb["y"]) - (float(p_nb["y"]) + float(p_nb["h"]))
        p_x = float(p_nb["x"])
        c_x = float(c_nb["x"])
        dx = abs(c_x - p_x)
        p_cx = p_x + float(p_nb["w"]) / 2.0
        c_cx = c_x + float(c_nb["w"]) / 2.0
        is_right_choice = p_x >= 0.60 or c_x >= 0.60
        if is_right_choice:
            aligned = p_x >= 0.60 and c_x >= 0.60 and dx <= 0.025
            max_gap = 0.016
            min_p_len = 8
            min_c_len = 2 if c_txt.endswith(("。", "！", "？", "!", "?")) else 3
        else:
            aligned = dx <= 0.035 or (
                0.25 <= p_cx <= 0.75 and abs(c_cx - p_cx) <= 0.06 and float(p_nb["w"]) >= 0.18
            )
            max_gap = 0.018
            min_p_len = 10
            min_c_len = 3
        c_h = float(c_nb.get("h", 0.0))
        min_h = min(last_line_h, c_h)
        max_h = max(last_line_h, c_h)
        similar_height = min_h > 0.0 and (max_h / min_h) <= 1.55

        is_centered_narration = (
            0.32 <= p_cx <= 0.68
            and abs(c_cx - p_cx) <= 0.05
            and 0.25 <= float(p_nb["y"]) <= 0.72
            and len(p_txt) >= 8
            and len(c_txt) >= 8
            and not _is_ui_action_word(p_txt)
            and not _is_ui_action_word(c_txt)
            and not c_txt.startswith(_PARAGRAPH_STOP_PREFIXES)
            and 0.0 <= row_gap <= 0.024
            and similar_height
        )

        can_merge = is_centered_narration or (
            len(p_txt) >= min_p_len
            and not p_txt.endswith(("。", "！", "？", "!", "?"))
            and len(c_txt) >= min_c_len
            and not _is_ui_action_word(c_txt)
            and not c_txt.startswith(_PARAGRAPH_STOP_PREFIXES)
            and 0.0 <= row_gap <= max_gap
            and aligned
            and similar_height
        )
        if can_merge:
            union_box, union_norm = _union_boxes([prev_item, cur_item])
            new_item = dict(prev_item)
            new_item["text"] = f"{p_txt}{c_txt}"
            new_item["box"] = union_box
            new_item["norm_box"] = union_norm
            replaced[prev_idx] = new_item
            removed.add(cur_idx)
            last_line_h = c_h
        else:
            prev_idx = cur_idx
            last_line_h = c_h

    merged_out: List[Dict[str, Any]] = []
    for idx, item in enumerate(hud_items):
        if idx in removed:
            continue
        merged_out.append(replaced.get(idx, item))
    return merged_out


def compute_dialogue_capture_region(
    monitor: Dict[str, Any],
    preset_id: str = "azur-promilia",
) -> Optional[Dict[str, Any]]:
    """Convert the preset's dialogue band into monitor pixel coords (16:9 letterbox-aware)."""
    preset = get_preset(preset_id)
    band = (preset.get("regions") or {}).get("dialogue_band")
    if not band:
        return None

    mon_left = int(monitor.get("left", 0))
    mon_top = int(monitor.get("top", 0))
    mon_w = max(1, int(monitor.get("width", 1920)))
    mon_h = max(1, int(monitor.get("height", 1080)))
    target_aspect = float(preset.get("aspect", 16 / 9))

    actual_aspect = mon_w / mon_h
    if actual_aspect > target_aspect + 0.02:
        pic_h = mon_h
        pic_w = int(round(pic_h * target_aspect))
        pic_x = mon_left + (mon_w - pic_w) // 2
        pic_y = mon_top
    elif actual_aspect < target_aspect - 0.02:
        pic_w = mon_w
        pic_h = int(round(pic_w / target_aspect))
        pic_x = mon_left
        pic_y = mon_top + (mon_h - pic_h) // 2
    else:
        pic_x, pic_y, pic_w, pic_h = mon_left, mon_top, mon_w, mon_h

    x = int(round(pic_x + band["x"] * pic_w))
    y = int(round(pic_y + band["y"] * pic_h))
    w = max(16, int(round(band["w"] * pic_w)))
    h = max(16, int(round(band["h"] * pic_h)))
    return {
        "left": x,
        "top": y,
        "width": w,
        "height": h,
        "monitor_index": int(monitor.get("index", 1)),
        "norm_offset": {
            "x": round((x - mon_left) / mon_w, 4),
            "y": round((y - mon_top) / mon_h, 4),
            "w": round(w / mon_w, 4),
            "h": round(h / mon_h, 4),
        },
    }


def import_preset_glossary(
    preset_id: str,
    glossary_manager: Any,
    romaji_fn: Optional[Callable[[str], str]] = None,
) -> Dict[str, Any]:
    """Import a game preset's curated MIT-licensed glossary into ``glossary_manager``."""
    preset = get_preset(preset_id)
    if preset_id != "azur-promilia" or not preset.get("has_glossary"):
        raise ValueError(f"No built-in glossary available for preset '{preset_id}'.")

    profile_name = preset.get("glossary_profile_name", "azur_promilia")
    try:
        glossary_manager.create_profile(
            profile_name=profile_name,
            display_name="Azur Promilia (JP)",
            description="Curated community terms adapted from ph1-st/game-translation-hud (MIT License).",
        )
    except FileExistsError:
        pass

    added = 0
    for term in AZUR_PROMILIA_GLOSSARY_TERMS:
        surface = term["surface"]
        romaji = romaji_fn(surface) if romaji_fn else ""
        glossary_manager.add_term(
            profile_name=profile_name,
            surface=surface,
            reading=surface,
            meaning=term["meaning"],
            romaji=romaji,
            pos=term.get("pos", "glossary"),
            notes=term.get("notes", ""),
        )
        added += 1

    return {"profile_name": profile_name, "imported_count": added}
