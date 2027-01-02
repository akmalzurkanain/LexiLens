"""Pure-Python overlay stability engine for LexiLens:
- Sticky pixel-watched covers (prevents good DB covers from flickering or being
  downgraded to noisy OCR/gloss reads when 3D backgrounds shift slightly)
- Menu recall cache (recognizes previously seen menus from a compact 32x18
  luminance fingerprint and restores verified DB covers without re-running OCR)

Inspired by ph1-st/game-translation-hud (MIT License), implemented strictly with
Python stdlib so LexiLens stays 100% Smart App Control safe on Windows 11.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ocr_engine import SimpleRGBImage, compute_grid_change_ratio, compute_luma_grid
from overlay_hud import OverlayCover, resolve_cover_overlaps

try:
    from PIL import Image  # type: ignore
except ImportError:
    Image = None  # type: ignore

_SOURCE_PRIORITY = {"override": 4, "db": 3, "live": 2, "live_cache": 2, "gloss": 1}


def compute_max_tile_diff_ratio(
    grid_a: List[int],
    grid_b: List[int],
    grid_w: int = 32,
    grid_h: int = 18,
    tiles_x: int = 4,
    tiles_y: int = 3,
    luma_threshold: int = 22,
) -> float:
    """Return the maximum changed-cell fraction across a ``tiles_x x tiles_y`` grid partition."""
    if not grid_a or not grid_b or len(grid_a) != len(grid_b) or len(grid_a) != grid_w * grid_h:
        return 1.0
    max_ratio = 0.0
    for ty in range(tiles_y):
        y0 = (ty * grid_h) // tiles_y
        y1 = ((ty + 1) * grid_h) // tiles_y
        for tx in range(tiles_x):
            x0 = (tx * grid_w) // tiles_x
            x1 = ((tx + 1) * grid_w) // tiles_x
            total = 0
            changed = 0
            for y in range(y0, y1):
                row_off = y * grid_w
                for x in range(x0, x1):
                    idx = row_off + x
                    total += 1
                    if abs(grid_a[idx] - grid_b[idx]) >= luma_threshold:
                        changed += 1
            if total > 0:
                ratio = changed / total
                if ratio > max_ratio:
                    max_ratio = ratio
    return max_ratio


def compute_patch_stats(
    image: Any,
    norm_box: Dict[str, float],
    grid_w: int = 12,
    grid_h: int = 6,
) -> Tuple[List[int], float]:
    """Extract a contrast-normalized luminance signature and raw mean luma inside ``norm_box``.

    Tracking the mean luma alongside the contrast-normalized signature lets sticky covers
    stay alive under minor lighting shifts while expiring cleanly when a modal dims the screen.
    """
    if image is None or not isinstance(norm_box, dict):
        return [], 0.0

    nx = max(0.0, min(0.99, float(norm_box.get("x", 0.0))))
    ny = max(0.0, min(0.99, float(norm_box.get("y", 0.0))))
    nw = max(0.01, min(1.0 - nx, float(norm_box.get("w", 0.05))))
    nh = max(0.01, min(1.0 - ny, float(norm_box.get("h", 0.03))))

    raw_vals: List[int] = []
    if Image is not None and not isinstance(image, SimpleRGBImage):
        w, h = image.size
        if w <= 0 or h <= 0:
            return [], 0.0
        x0 = max(0, min(w - 1, int(round(nx * w))))
        y0 = max(0, min(h - 1, int(round(ny * h))))
        x1 = max(x0 + 1, min(w, int(round((nx + nw) * w))))
        y1 = max(y0 + 1, min(h, int(round((ny + nh) * h))))
        crop = image.crop((x0, y0, x1, y1)).convert("L").resize((grid_w, grid_h), Image.Resampling.BILINEAR)
        data = crop.get_flattened_data() if hasattr(crop, "get_flattened_data") else crop.getdata()
        raw_vals = [int(v) for v in data]
    else:
        w, h = getattr(image, "size", (0, 0))
        rgb = getattr(image, "rgb_bytes", b"")
        if w <= 0 or h <= 0 or not rgb:
            return [], 0.0
        x0 = nx * w
        y0 = ny * h
        cw = max(1.0, nw * w)
        ch = max(1.0, nh * h)
        for r in range(grid_h):
            sy = min(h - 1, max(0, int(y0 + ((r + 0.5) / grid_h) * ch)))
            row_off = sy * w * 3
            for c in range(grid_w):
                sx = min(w - 1, max(0, int(x0 + ((c + 0.5) / grid_w) * cw)))
                off = row_off + sx * 3
                lum = (rgb[off] * 77 + rgb[off + 1] * 150 + rgb[off + 2] * 29) >> 8
                raw_vals.append(lum)

    if not raw_vals:
        return [], 0.0
    mean = sum(raw_vals) / len(raw_vals)
    return [int(round(v - mean)) for v in raw_vals], float(mean)


def compute_patch_signature(
    image: Any,
    norm_box: Dict[str, float],
    grid_w: int = 12,
    grid_h: int = 6,
) -> List[int]:
    """Extract a contrast-normalized (mean-subtracted) luminance signature inside ``norm_box``."""
    return compute_patch_stats(image, norm_box, grid_w=grid_w, grid_h=grid_h)[0]


def patch_diff_ratio(
    sig_a: List[int],
    sig_b: List[int],
    threshold: int = 26,
) -> float:
    """Return fraction of cells whose contrast-normalized value shifted >= ``threshold``."""
    if not sig_a or not sig_b or len(sig_a) != len(sig_b):
        return 1.0
    changed = sum(1 for a, b in zip(sig_a, sig_b) if abs(a - b) >= threshold)
    return changed / len(sig_a)


def box_iou(a: Dict[str, float], b: Dict[str, float]) -> float:
    """Compute Intersection-over-Union between two normalized boxes {x, y, w, h}."""
    ax1, ay1 = float(a.get("x", 0.0)), float(a.get("y", 0.0))
    ax2, ay2 = ax1 + max(0.0, float(a.get("w", 0.0))), ay1 + max(0.0, float(a.get("h", 0.0)))
    bx1, by1 = float(b.get("x", 0.0)), float(b.get("y", 0.0))
    bx2, by2 = bx1 + max(0.0, float(b.get("w", 0.0))), by1 + max(0.0, float(b.get("h", 0.0)))

    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    denom = area_a + area_b - inter
    return (inter / denom) if denom > 0.0 else 0.0


def _center_inside(inner: Dict[str, float], outer: Dict[str, float]) -> bool:
    cx = float(inner.get("x", 0.0)) + float(inner.get("w", 0.0)) / 2.0
    cy = float(inner.get("y", 0.0)) + float(inner.get("h", 0.0)) / 2.0
    ox, oy = float(outer.get("x", 0.0)), float(outer.get("y", 0.0))
    ow, oh = float(outer.get("w", 0.0)), float(outer.get("h", 0.0))
    return ox <= cx <= ox + ow and oy <= cy <= oy + oh


@dataclass
class StickyCover:
    """A verified cover anchored to a contrast-normalized pixel patch on screen."""

    cover: OverlayCover
    norm_box: Dict[str, float]
    patch_sig: List[int]
    translation_source: str
    sentence: str
    last_seen: float
    mean_luma: float = 0.0


class StickyCoverTracker:
    """Keeps verified DB/Live covers locked while their underlying pixels stay stable."""

    def __init__(
        self,
        diff_threshold: float = 0.22,
        max_age_sec: float = 15.0,
        mean_shift_threshold: float = 34.0,
        hud_max_age_sec: float = 6.0,
    ) -> None:
        self.diff_threshold = float(diff_threshold)
        self.max_age_sec = float(max_age_sec)
        self.hud_max_age_sec = float(hud_max_age_sec)
        self.mean_shift_threshold = float(mean_shift_threshold)
        self._lock = threading.RLock()
        self._items: List[StickyCover] = []

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def clear_kind(self, kind: str) -> None:
        with self._lock:
            self._items = [sc for sc in self._items if sc.cover.kind != kind]

    def clear_dialogue_band(
        self,
        y_min: float = 0.76,
        x_min: float = 0.15,
        x_max: float = 0.85,
    ) -> None:
        with self._lock:
            kept: List[StickyCover] = []
            for sc in self._items:
                cx = float(sc.norm_box.get("x", 0.0)) + float(sc.norm_box.get("w", 0.0)) / 2.0
                cy = float(sc.norm_box.get("y", 0.0)) + float(sc.norm_box.get("h", 0.0)) / 2.0
                if x_min <= cx <= x_max and cy >= y_min:
                    continue
                kept.append(sc)
            self._items = kept

    def count(self) -> int:
        with self._lock:
            return len(self._items)

    def _filter_alive_locked(
        self,
        image: Any,
        ts: float,
        frame_change: float = 0.0,
    ) -> List[StickyCover]:
        alive: List[StickyCover] = []
        for sc in self._items:
            age = ts - sc.last_seen
            limit = self.hud_max_age_sec if sc.cover.kind == "hud" else self.max_age_sec
            if age > limit:
                continue
            cur_sig, cur_mean = compute_patch_stats(image, sc.norm_box)
            # Translucent dialogue over animated 3D characters can shift patch pixels without changing dialogue text
            if (
                sc.cover.kind == "dialogue"
                and _SOURCE_PRIORITY.get(sc.translation_source, 0) >= 2
                and frame_change < 0.35
                and age <= 2.8
                and (sc.mean_luma <= 0.0 or abs(cur_mean - sc.mean_luma) < 45.0)
            ):
                alive.append(sc)
                continue
            if sc.mean_luma > 0.0 and abs(cur_mean - sc.mean_luma) >= self.mean_shift_threshold:
                continue
            if patch_diff_ratio(sc.patch_sig, cur_sig) < self.diff_threshold:
                alive.append(sc)
        return alive

    def filter_alive(
        self,
        image: Any,
        now: Optional[float] = None,
        frame_change: float = 0.0,
    ) -> List[StickyCover]:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            alive = self._filter_alive_locked(image, ts, frame_change=frame_change)
            self._items = alive
            return list(alive)

    @staticmethod
    def _norm_containment_ratio(a: Dict[str, float], b: Dict[str, float]) -> float:
        ax1, ay1 = float(a.get("x", 0.0)), float(a.get("y", 0.0))
        aw, ah = max(0.0, float(a.get("w", 0.0))), max(0.0, float(a.get("h", 0.0)))
        bx1, by1 = float(b.get("x", 0.0)), float(b.get("y", 0.0))
        bw, bh = max(0.0, float(b.get("w", 0.0))), max(0.0, float(b.get("h", 0.0)))
        if aw <= 0.0 or ah <= 0.0 or bw <= 0.0 or bh <= 0.0:
            return 0.0
        ix1, iy1 = max(ax1, bx1), max(ay1, by1)
        ix2, iy2 = min(ax1 + aw, bx1 + bw), min(ay1 + ah, by1 + bh)
        inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
        if inter <= 0.0:
            return 0.0
        return inter / max(1e-9, min(aw * ah, bw * bh))

    @staticmethod
    def _strip_en_prefix(text: str) -> str:
        import re as _re

        return _re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()

    @classmethod
    def _dedupe_nearby_covers(cls, items: List[StickyCover]) -> List[StickyCover]:
        """Collapse duplicate covers with identical text in the same column or near-identical HUD variants."""
        deduped: List[StickyCover] = []
        for sc in items:
            txt = sc.cover.text.strip().lower()
            if not txt:
                deduped.append(sc)
                continue
            cx = float(sc.norm_box.get("x", 0.0)) + float(sc.norm_box.get("w", 0.0)) / 2.0
            cy = float(sc.norm_box.get("y", 0.0)) + float(sc.norm_box.get("h", 0.0)) / 2.0
            words = {w for w in cls._strip_en_prefix(txt).split() if len(w) >= 2}
            merged_idx: Optional[int] = None
            for idx, existing in enumerate(deduped):
                ex_txt = existing.cover.text.strip().lower()
                ex_cx = float(existing.norm_box.get("x", 0.0)) + float(existing.norm_box.get("w", 0.0)) / 2.0
                ex_cy = float(existing.norm_box.get("y", 0.0)) + float(existing.norm_box.get("h", 0.0)) / 2.0
                if ex_txt == txt:
                    # Same exact label in the same horizontal column (e.g. Quick Wheel / Map slid vertically)
                    if abs(cx - ex_cx) <= 0.16 and abs(cy - ex_cy) <= 0.35:
                        merged_idx = idx
                        break
                elif sc.cover.kind == "hud" and existing.cover.kind == "hud":
                    if abs(cx - ex_cx) <= 0.12 and abs(cy - ex_cy) <= 0.12 and words:
                        ex_words = {w for w in cls._strip_en_prefix(ex_txt).split() if len(w) >= 2}
                        if ex_words:
                            overlap = len(words & ex_words) / min(len(words), len(ex_words))
                            if overlap >= 0.60 and len(words & ex_words) >= 2:
                                # Only collapse when one is clearly fresher (stale variant lingering in column)
                                if abs(sc.last_seen - existing.last_seen) >= 0.05:
                                    merged_idx = idx
                                    break
            if merged_idx is None:
                deduped.append(sc)
            else:
                prev = deduped[merged_idx]
                prev_prio = _SOURCE_PRIORITY.get(prev.translation_source, 0)
                cur_prio = _SOURCE_PRIORITY.get(sc.translation_source, 0)
                # Prefer newer timestamp when priorities are equal (fixes stale shifted HUD slots)
                if sc.last_seen > prev.last_seen + 0.01 or (
                    abs(sc.last_seen - prev.last_seen) <= 0.01 and cur_prio > prev_prio
                ):
                    deduped[merged_idx] = sc

        # Also suppress stray HUD fragments overlapping or duplicating the prefix of a dialogue cover
        dlg_items = [sc for sc in deduped if sc.cover.kind == "dialogue"]
        if dlg_items:
            final_items: List[StickyCover] = []
            for sc in deduped:
                if sc.cover.kind == "hud":
                    sc_clean = cls._strip_en_prefix(sc.cover.text)
                    sx = float(sc.norm_box.get("x", 0.0))
                    sy = float(sc.norm_box.get("y", 0.0))
                    sw = max(0.0, float(sc.norm_box.get("w", 0.0)))
                    suppressed = False
                    for dlg in dlg_items:
                        if cls._norm_containment_ratio(sc.norm_box, dlg.norm_box) >= 0.50:
                            suppressed = True
                            break
                        dx = float(dlg.norm_box.get("x", 0.0))
                        dy = float(dlg.norm_box.get("y", 0.0))
                        dw = max(0.0, float(dlg.norm_box.get("w", 0.0)))
                        dh = max(0.0, float(dlg.norm_box.get("h", 0.0)))
                        dlg_clean = cls._strip_en_prefix(dlg.cover.text)
                        h_ov = min(sx + sw, dx + dw) - max(sx, dx)
                        if (
                            1 <= len(sc_clean) <= 16
                            and dlg_clean.startswith(sc_clean)
                            and h_ov > 0.0
                            and (dy - 0.02 <= sy <= dy + dh + 0.035)
                        ):
                            suppressed = True
                            break
                    if suppressed:
                        continue
                final_items.append(sc)
            return final_items
        return deduped

    def merge_with_new(
        self,
        image: Any,
        new_covers: List[OverlayCover],
        new_sources: List[str],
        now: Optional[float] = None,
        monitor_size: Tuple[int, int] = (1920, 1080),
        frame_change: float = 0.0,
    ) -> Tuple[List[OverlayCover], int]:
        """Merge newly OCR'd covers with alive sticky covers.

        Returns ``(merged_covers, preserved_count)``.
        Alive covers with higher-or-equal priority (e.g. DB vs gloss or noisy re-read)
        are kept locked until their underlying pixels or brightness change.
        """
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            alive = self._filter_alive_locked(image, ts, frame_change=frame_change)
            used_alive_idxs = set()
            merged_items: List[StickyCover] = []
            preserved = 0

            for idx, cov in enumerate(new_covers):
                src = str(new_sources[idx] if idx < len(new_sources) else "gloss").lower()
                new_prio = _SOURCE_PRIORITY.get(src, 0)
                nb = {
                    "x": float(cov.norm_x),
                    "y": float(cov.norm_y),
                    "w": float(cov.norm_w),
                    "h": float(cov.norm_h),
                }

                match_idx: Optional[int] = None
                for a_idx, sc in enumerate(alive):
                    if a_idx in used_alive_idxs:
                        continue
                    if box_iou(nb, sc.norm_box) >= 0.30 or _center_inside(nb, sc.norm_box) or _center_inside(sc.norm_box, nb):
                        match_idx = a_idx
                        break
                if match_idx is None and cov.kind == "dialogue":
                    cov_txt_l = cov.text.strip().lower()
                    if cov_txt_l:
                        for a_idx, sc in enumerate(alive):
                            if a_idx in used_alive_idxs or sc.cover.kind != "dialogue":
                                continue
                            if sc.cover.text.strip().lower() == cov_txt_l:
                                match_idx = a_idx
                                break

                if match_idx is not None:
                    sc = alive[match_idx]
                    used_alive_idxs.add(match_idx)
                    old_prio = _SOURCE_PRIORITY.get(sc.translation_source, 0)
                    same_text = cov.text.strip().lower() == sc.cover.text.strip().lower()
                    if cov.kind == "dialogue" and same_text and old_prio == new_prio:
                        old_bottom = sc.cover.y + sc.cover.h
                        new_bottom = cov.y + cov.h
                        expands = (
                            cov.y < sc.cover.y - 4
                            or new_bottom > old_bottom + 6
                            or cov.w > sc.cover.w + 24
                        )
                        if not expands:
                            sc.last_seen = ts
                            merged_items.append(sc)
                            preserved += 1
                            continue
                    elif old_prio > new_prio or (old_prio == new_prio and same_text):
                        # Keep existing verified cover to prevent downgrading to gloss or box jitter on identical text
                        sc.last_seen = ts
                        merged_items.append(sc)
                        preserved += 1
                        continue

                sig, mean_luma = compute_patch_stats(image, nb)
                merged_items.append(
                    StickyCover(
                        cover=cov,
                        norm_box=nb,
                        patch_sig=sig,
                        translation_source=src,
                        sentence=cov.source_jp,
                        last_seen=ts,
                        mean_luma=mean_luma,
                    )
                )

            # Also keep alive sticky covers that OCR missed completely on this frame
            # (except stale dialogue covers or fragments whose center lies inside a new dialogue cover)
            new_dlg_covers = [c for c in new_covers if c.kind == "dialogue"]
            new_dlg_texts = {c.text.strip().lower() for c in new_dlg_covers if c.text}
            for a_idx, sc in enumerate(alive):
                if a_idx not in used_alive_idxs:
                    if new_dlg_covers:
                        if sc.cover.kind == "dialogue":
                            continue
                        cx = float(sc.norm_box.get("x", 0.0)) + float(sc.norm_box.get("w", 0.0)) / 2.0
                        cy = float(sc.norm_box.get("y", 0.0)) + float(sc.norm_box.get("h", 0.0)) / 2.0
                        sc_txt = sc.cover.text.strip().lower()
                        if sc_txt not in new_dlg_texts and any(
                            (d.norm_x - 0.02 <= cx <= d.norm_x + d.norm_w + 0.02)
                            and (d.norm_y - 0.02 <= cy <= d.norm_y + d.norm_h + 0.035)
                            for d in new_dlg_covers
                        ):
                            continue
                    merged_items.append(sc)
                    preserved += 1

            merged_items = self._dedupe_nearby_covers(merged_items)
            self._items = merged_items
            out_covers = [sc.cover for sc in merged_items]

        if len(out_covers) > 1:
            mon_w, mon_h = max(1, int(monitor_size[0])), max(1, int(monitor_size[1]))
            out_covers = resolve_cover_overlaps(out_covers, mon_w=mon_w, mon_h=mon_h, gap=4)
        return out_covers, preserved


_RECALL_BLOCK_KEYS = (
    "sentence",
    "sentence_hiragana",
    "sentence_romaji",
    "sentence_translation",
    "display_translation",
    "gloss_translation",
    "translation_source",
    "match_kind",
    "kind",
    "align",
    "zone",
    "speaker",
    "speaker_en",
    "box",
    "norm_box",
    "tokens",
)
_COVER_FIELDS = (
    "x",
    "y",
    "w",
    "h",
    "text",
    "speaker",
    "source_jp",
    "kind",
    "align",
    "norm_x",
    "norm_y",
    "norm_w",
    "norm_h",
)


def is_fade_or_blank_grid(grid: List[int]) -> bool:
    """Return True for near-black fade-to-black or near-white flash luminance grids."""
    if not grid:
        return True
    n = len(grid)
    mean = sum(grid) / n
    edge_min = max(12, n // 16)
    if mean < 22.0 and sum(1 for v in grid if v >= 36) < edge_min:
        return True
    if mean > 235.0 and sum(1 for v in grid if v <= 215) < edge_min:
        return True
    return False


class MenuRecallCache:
    """Remembers menus with verified DB/Live/Override covers and restores them without OCR."""

    def __init__(
        self,
        max_entries: int = 64,
        grid_w: int = 32,
        grid_h: int = 18,
        storage_path: Optional[Path | str] = None,
    ) -> None:
        self.max_entries = max(1, int(max_entries))
        self.grid_w = int(grid_w)
        self.grid_h = int(grid_h)
        self.storage_path = Path(storage_path) if storage_path else None
        self._lock = threading.RLock()
        self._seq = 0
        self._entries: "OrderedDict[int, Dict[str, Any]]" = OrderedDict()
        if self.storage_path is not None:
            self._load_from_disk()

    @staticmethod
    def _trim_block(blk: Dict[str, Any]) -> Dict[str, Any]:
        return {k: blk[k] for k in _RECALL_BLOCK_KEYS if k in blk}

    def _save_to_disk_locked(self) -> None:
        if self.storage_path is None:
            return
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            serialized = []
            for entry in self._entries.values():
                serialized.append(
                    {
                        "grid": entry["grid"],
                        "covers": [c.to_dict() for c in entry["covers"]],
                        "blocks": [self._trim_block(b) for b in entry["blocks"]],
                        "primary_block_index": int(entry["primary_block_index"]),
                        "primary_analysis": self._trim_block(entry["primary_analysis"] or {}),
                    }
                )
            payload = {
                "grid_w": self.grid_w,
                "grid_h": self.grid_h,
                "entries": serialized,
            }
            tmp_path = self.storage_path.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp_path.replace(self.storage_path)
        except Exception:
            pass

    def _load_from_disk(self) -> None:
        if self.storage_path is None or not self.storage_path.exists():
            return
        try:
            raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            if int(raw.get("grid_w", 0)) != self.grid_w or int(raw.get("grid_h", 0)) != self.grid_h:
                return
            loaded: "OrderedDict[int, Dict[str, Any]]" = OrderedDict()
            seq = 0
            dropped_any = False
            for item in (raw.get("entries") or [])[-self.max_entries :]:
                grid = item.get("grid")
                cov_dicts = item.get("covers")
                if not isinstance(grid, list) or len(grid) != self.grid_w * self.grid_h:
                    continue
                if not isinstance(cov_dicts, list) or not cov_dicts:
                    continue
                int_grid = [int(v) for v in grid]
                if is_fade_or_blank_grid(int_grid):
                    dropped_any = True
                    continue
                covers: List[OverlayCover] = []
                for cd in cov_dicts:
                    if not isinstance(cd, dict):
                        continue
                    kwargs = {k: cd[k] for k in _COVER_FIELDS if k in cd}
                    covers.append(OverlayCover(**kwargs))
                if not covers:
                    continue
                seq += 1
                loaded[seq] = {
                    "grid": int_grid,
                    "covers": covers,
                    "blocks": list(item.get("blocks") or []),
                    "primary_block_index": int(item.get("primary_block_index", 0)),
                    "primary_analysis": dict(item.get("primary_analysis") or {}),
                    "saved_at": time.monotonic(),
                }
            with self._lock:
                self._entries = loaded
                self._seq = seq
                if dropped_any:
                    self._save_to_disk_locked()
        except Exception:
            pass

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            if self.storage_path is not None and self.storage_path.exists():
                try:
                    self.storage_path.unlink()
                except Exception:
                    pass

    def count(self) -> int:
        with self._lock:
            return len(self._entries)

    def remember(
        self,
        image: Any,
        covers: List[OverlayCover],
        blocks: List[Dict[str, Any]],
        primary_idx: int,
        primary_analysis: Dict[str, Any],
        min_verified: int = 3,
        dedupe_diff_ratio: float = 0.024,
        max_tile_diff_ratio: float = 0.20,
    ) -> bool:
        if image is None or not covers:
            return False
        verified_count = sum(
            1
            for b in (blocks or [])
            if str(b.get("translation_source") or "").lower() in ("override", "db", "live", "live_cache")
        )
        if verified_count < min_verified:
            return False

        grid = compute_luma_grid(image, grid_w=self.grid_w, grid_h=self.grid_h)
        if not grid or is_fade_or_blank_grid(grid):
            return False

        entry = {
            "grid": grid,
            "covers": list(covers),
            "blocks": [self._trim_block(b) for b in blocks],
            "primary_block_index": int(primary_idx),
            "primary_analysis": dict(primary_analysis or {}),
            "saved_at": time.monotonic(),
        }

        with self._lock:
            for eid, existing in list(self._entries.items()):
                diff = compute_grid_change_ratio(
                    existing["grid"], grid, grid_w=self.grid_w, grid_h=self.grid_h, luma_threshold=22
                )
                tile_diff = compute_max_tile_diff_ratio(
                    existing["grid"], grid, grid_w=self.grid_w, grid_h=self.grid_h, luma_threshold=22
                )
                if diff <= dedupe_diff_ratio and tile_diff < max_tile_diff_ratio:
                    self._entries[eid] = entry
                    self._entries.move_to_end(eid)
                    self._save_to_disk_locked()
                    return True

            self._seq += 1
            self._entries[self._seq] = entry
            self._entries.move_to_end(self._seq)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)
            self._save_to_disk_locked()
            return True

    def recall(
        self,
        image: Any,
        max_diff_ratio: float = 0.024,
        max_tile_diff_ratio: float = 0.20,
    ) -> Optional[Dict[str, Any]]:
        if image is None:
            return None
        with self._lock:
            if not self._entries:
                return None
            items = list(self._entries.items())

        grid = compute_luma_grid(image, grid_w=self.grid_w, grid_h=self.grid_h)
        if not grid or is_fade_or_blank_grid(grid):
            return None

        best_id: Optional[int] = None
        best_diff = 1.0
        best_entry: Optional[Dict[str, Any]] = None
        for eid, existing in items:
            diff = compute_grid_change_ratio(
                existing["grid"], grid, grid_w=self.grid_w, grid_h=self.grid_h, luma_threshold=22
            )
            if diff <= max_diff_ratio and diff < best_diff:
                tile_diff = compute_max_tile_diff_ratio(
                    existing["grid"], grid, grid_w=self.grid_w, grid_h=self.grid_h, luma_threshold=22
                )
                if tile_diff >= max_tile_diff_ratio:
                    continue
                best_diff = diff
                best_id = eid
                best_entry = existing

        if best_entry is None or best_id is None:
            return None

        with self._lock:
            if best_id in self._entries:
                self._entries.move_to_end(best_id)

        return {
            "covers": list(best_entry["covers"]),
            "blocks": list(best_entry["blocks"]),
            "primary_block_index": best_entry["primary_block_index"],
            "primary_analysis": dict(best_entry["primary_analysis"]),
            "diff_ratio": round(best_diff, 4),
        }


_ANCHOR_STRIP_RE = re.compile(r"[\s。、！？!?…・「」『』【】()（）.,\-_=+~〜:;|/\\◆◇●○■□▲△▼▽★☆•※►▶→⇒]+")


def _normalize_anchor_jp(text: str) -> str:
    return _ANCHOR_STRIP_RE.sub("", str(text or "")).strip()


class SceneLayoutLearner:
    """Pure-Python per-game scene & overlay layout learner (0% AI, 0% GPU).

    Learns two things automatically from verified DB/Live/Override covers:
    1. ``dialogue_band`` — vertical envelope where dialogue lines appear (useful for
       generic / unsupported games once >= 5 verified dialogue observations accrue).
    2. ``hud_anchors`` — canonical screen positions for recurring HUD labels keyed by
       ``<bare_jp>@<grid_x>:<grid_y>`` so minor OCR jitter snaps cleanly in place.
    """

    def __init__(
        self,
        storage_path: Optional[Path | str] = None,
        max_anchors_per_game: int = 200,
    ) -> None:
        self.storage_path = Path(storage_path) if storage_path else None
        self.max_anchors_per_game = max(16, int(max_anchors_per_game))
        self._lock = threading.RLock()
        self._games: Dict[str, Dict[str, Any]] = {}
        self._dirty_updates: int = 0
        self._last_save_ts: float = time.monotonic()
        if self.storage_path is not None:
            self._load_from_disk()

    @staticmethod
    def _clean_game_key(game_key: Optional[str]) -> str:
        raw = str(game_key or "generic").strip().lower()
        return raw[:64] if raw else "generic"

    def _load_from_disk(self) -> None:
        if self.storage_path is None or not self.storage_path.exists():
            return
        try:
            raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and int(raw.get("version", 1)) == 3 and isinstance(raw.get("games"), dict):
                with self._lock:
                    self._games = raw["games"]
        except Exception:
            pass

    def _save_to_disk_locked(self) -> None:
        if self.storage_path is None:
            return
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"version": 3, "games": self._games}
            tmp_path = self.storage_path.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp_path.replace(self.storage_path)
            self._dirty_updates = 0
            self._last_save_ts = time.monotonic()
        except Exception:
            pass

    def save(self) -> None:
        with self._lock:
            self._save_to_disk_locked()

    def clear(self) -> None:
        with self._lock:
            self._games.clear()
            self._dirty_updates = 0
            if self.storage_path is not None and self.storage_path.exists():
                try:
                    self.storage_path.unlink()
                except Exception:
                    pass

    def observe(
        self,
        game_key: Optional[str],
        covers: List[OverlayCover],
        cover_sources: List[str],
        now: Optional[float] = None,
    ) -> None:
        if not covers:
            return
        gk = self._clean_game_key(game_key)
        ts = time.time() if now is None else float(now)
        mono = time.monotonic()
        updated = False

        with self._lock:
            game_entry = self._games.setdefault(
                gk,
                {"dialogue_band": None, "hud_anchors": {}},
            )
            anchors: Dict[str, Dict[str, Any]] = game_entry.setdefault("hud_anchors", {})

            for idx, cov in enumerate(covers):
                src = str(cover_sources[idx] if idx < len(cover_sources) else "gloss").lower()
                if src not in ("override", "db", "live", "live_cache"):
                    continue

                nx = max(0.0, min(1.0, float(cov.norm_x)))
                ny = max(0.0, min(1.0, float(cov.norm_y)))
                nw = max(0.01, min(1.0, float(cov.norm_w)))
                nh = max(0.01, min(1.0, float(cov.norm_h)))

                if cov.kind == "dialogue":
                    db = game_entry.get("dialogue_band")
                    y_bottom = min(1.0, ny + nh)
                    cx = nx + nw / 2.0
                    if not isinstance(db, dict):
                        game_entry["dialogue_band"] = {
                            "obs": 1,
                            "y_min": round(ny, 4),
                            "y_max": round(y_bottom, 4),
                            "cx_avg": round(cx, 4),
                        }
                    else:
                        alpha = 0.15
                        obs = int(db.get("obs", 0)) + 1
                        prev_ymin = float(db.get("y_min", ny))
                        prev_ymax = float(db.get("y_max", y_bottom))
                        prev_cx = float(db.get("cx_avg", cx))
                        # Envelope tracks min/max gently with EMA so outliers don't blow up the band
                        new_ymin = min(prev_ymin, ny) if obs <= 5 else (prev_ymin * (1 - alpha) + min(prev_ymin, ny) * alpha)
                        new_ymax = max(prev_ymax, y_bottom) if obs <= 5 else (prev_ymax * (1 - alpha) + max(prev_ymax, y_bottom) * alpha)
                        db["obs"] = obs
                        db["y_min"] = round(max(0.0, new_ymin), 4)
                        db["y_max"] = round(min(1.0, new_ymax), 4)
                        db["cx_avg"] = round(prev_cx * (1 - alpha) + cx * alpha, 4)
                    updated = True
                elif cov.kind == "hud":
                    bare_jp = _normalize_anchor_jp(cov.source_jp)
                    if len(bare_jp) < 2:
                        continue
                    cx = nx + nw / 2.0
                    cy = ny + nh / 2.0
                    gx = min(15, max(0, int(cx * 16)))
                    gy = min(8, max(0, int(cy * 9)))
                    akey = f"{bare_jp}@{gx}:{gy}"
                    prev = anchors.get(akey)
                    if not isinstance(prev, dict):
                        anchors[akey] = {
                            "x": round(nx, 4),
                            "y": round(ny, 4),
                            "w": round(nw, 4),
                            "h": round(nh, 4),
                            "align": cov.align,
                            "hits": 1,
                            "last_seen": ts,
                        }
                    else:
                        hits = int(prev.get("hits", 1)) + 1
                        alpha = 0.25
                        prev["x"] = round(float(prev.get("x", nx)) * (1 - alpha) + nx * alpha, 4)
                        prev["y"] = round(float(prev.get("y", ny)) * (1 - alpha) + ny * alpha, 4)
                        prev["w"] = round(float(prev.get("w", nw)) * (1 - alpha) + nw * alpha, 4)
                        prev["h"] = round(float(prev.get("h", nh)) * (1 - alpha) + nh * alpha, 4)
                        prev["align"] = cov.align
                        prev["hits"] = hits
                        prev["last_seen"] = ts
                    updated = True

            if len(anchors) > self.max_anchors_per_game:
                ordered = sorted(
                    anchors.items(),
                    key=lambda kv: (int(kv[1].get("hits", 0)), float(kv[1].get("last_seen", 0.0))),
                    reverse=True,
                )
                game_entry["hud_anchors"] = dict(ordered[: self.max_anchors_per_game])

            if updated:
                self._dirty_updates += 1
                if self._dirty_updates >= 10 or (mono - self._last_save_ts) >= 15.0:
                    self._save_to_disk_locked()

    def get_dialogue_band(self, game_key: Optional[str]) -> Optional[Dict[str, float]]:
        gk = self._clean_game_key(game_key)
        with self._lock:
            db = (self._games.get(gk) or {}).get("dialogue_band")
            if not isinstance(db, dict) or int(db.get("obs", 0)) < 5:
                return None
            y_min = float(db.get("y_min", 0.78))
            y_max = float(db.get("y_max", 0.96))
            band_y = max(0.0, y_min - 0.03)
            band_h = min(0.35, max(0.08, (y_max - y_min) + 0.07))
            return {
                "x": 0.14,
                "y": round(band_y, 4),
                "w": 0.72,
                "h": round(band_h, 4),
            }

    def stabilize_covers(
        self,
        game_key: Optional[str],
        covers: List[OverlayCover],
        mon_w: int,
        mon_h: int,
        max_dist: float = 0.012,
    ) -> List[OverlayCover]:
        if not covers:
            return covers
        gk = self._clean_game_key(game_key)
        mw = max(1, int(mon_w))
        mh = max(1, int(mon_h))
        with self._lock:
            anchors = (self._games.get(gk) or {}).get("hud_anchors")
            if not isinstance(anchors, dict) or not anchors:
                return covers

            out: List[OverlayCover] = []
            for cov in covers:
                if cov.kind != "hud":
                    out.append(cov)
                    continue
                bare_jp = _normalize_anchor_jp(cov.source_jp)
                if len(bare_jp) < 2:
                    out.append(cov)
                    continue
                cx = float(cov.norm_x) + float(cov.norm_w) / 2.0
                cy = float(cov.norm_y) + float(cov.norm_h) / 2.0
                gx = min(15, max(0, int(cx * 16)))
                gy = min(8, max(0, int(cy * 9)))
                best_anchor: Optional[Dict[str, Any]] = None
                best_dist = max_dist + 1e-6
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        cand = anchors.get(f"{bare_jp}@{gx + dx}:{gy + dy}")
                        if not isinstance(cand, dict) or int(cand.get("hits", 0)) < 3:
                            continue
                        acx = float(cand.get("x", 0.0)) + float(cand.get("w", 0.0)) / 2.0
                        acy = float(cand.get("y", 0.0)) + float(cand.get("h", 0.0)) / 2.0
                        dist = ((cx - acx) ** 2 + (cy - acy) ** 2) ** 0.5
                        if dist <= max_dist and dist < best_dist:
                            best_dist = dist
                            best_anchor = cand
                if best_anchor is not None:
                    snapped_x = max(0, min(mw - cov.w, int(round(float(best_anchor["x"]) * mw))))
                    snapped_y = max(0, min(mh - cov.h, int(round(float(best_anchor["y"]) * mh))))
                    out.append(
                        OverlayCover(
                            x=snapped_x,
                            y=snapped_y,
                            w=cov.w,
                            h=cov.h,
                            text=cov.text,
                            speaker=cov.speaker,
                            source_jp=cov.source_jp,
                            kind=cov.kind,
                            align=cov.align,
                            norm_x=round(snapped_x / mw, 4),
                            norm_y=round(snapped_y / mh, 4),
                            norm_w=cov.norm_w,
                            norm_h=cov.norm_h,
                        )
                    )
                else:
                    out.append(cov)
            return out

    def get_summary(self, game_key: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            total_anchors = sum(
                len((g or {}).get("hud_anchors") or {})
                for g in self._games.values()
            )
            gk = self._clean_game_key(game_key) if game_key else None
            g_entry = self._games.get(gk) if gk else None
            db = (g_entry or {}).get("dialogue_band") if isinstance(g_entry, dict) else None
            band = self.get_dialogue_band(gk) if gk else None
            return {
                "games_learned": len(self._games),
                "anchor_count": total_anchors,
                "dialogue_obs": int(db.get("obs", 0)) if isinstance(db, dict) else 0,
                "dialogue_band": band,
            }

