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
        max_age_sec: float = 45.0,
        mean_shift_threshold: float = 34.0,
    ) -> None:
        self.diff_threshold = float(diff_threshold)
        self.max_age_sec = float(max_age_sec)
        self.mean_shift_threshold = float(mean_shift_threshold)
        self._lock = threading.RLock()
        self._items: List[StickyCover] = []

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def clear_kind(self, kind: str) -> None:
        with self._lock:
            self._items = [sc for sc in self._items if sc.cover.kind != kind]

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
            if age > self.max_age_sec:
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
    def _dedupe_nearby_covers(items: List[StickyCover]) -> List[StickyCover]:
        """Collapse duplicate covers with identical English text within a small screen radius."""
        deduped: List[StickyCover] = []
        for sc in items:
            txt = sc.cover.text.strip().lower()
            if not txt:
                deduped.append(sc)
                continue
            cx = float(sc.norm_box.get("x", 0.0)) + float(sc.norm_box.get("w", 0.0)) / 2.0
            cy = float(sc.norm_box.get("y", 0.0)) + float(sc.norm_box.get("h", 0.0)) / 2.0
            merged_idx: Optional[int] = None
            for idx, existing in enumerate(deduped):
                if existing.cover.text.strip().lower() != txt:
                    continue
                ex_cx = float(existing.norm_box.get("x", 0.0)) + float(existing.norm_box.get("w", 0.0)) / 2.0
                ex_cy = float(existing.norm_box.get("y", 0.0)) + float(existing.norm_box.get("h", 0.0)) / 2.0
                if abs(cx - ex_cx) <= 0.14 and abs(cy - ex_cy) <= 0.10:
                    merged_idx = idx
                    break
            if merged_idx is None:
                deduped.append(sc)
            else:
                prev = deduped[merged_idx]
                prev_prio = _SOURCE_PRIORITY.get(prev.translation_source, 0)
                cur_prio = _SOURCE_PRIORITY.get(sc.translation_source, 0)
                if cur_prio > prev_prio or (cur_prio == prev_prio and sc.last_seen > prev.last_seen):
                    deduped[merged_idx] = sc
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

                if match_idx is not None:
                    sc = alive[match_idx]
                    used_alive_idxs.add(match_idx)
                    old_prio = _SOURCE_PRIORITY.get(sc.translation_source, 0)
                    same_text = cov.text.strip().lower() == sc.cover.text.strip().lower()
                    if old_prio > new_prio or (old_prio == new_prio and same_text):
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
            for a_idx, sc in enumerate(alive):
                if a_idx not in used_alive_idxs:
                    merged_items.append(sc)
                    preserved += 1

            merged_items = self._dedupe_nearby_covers(merged_items)
            self._items = merged_items
            out_covers = [sc.cover for sc in merged_items]

        if len(out_covers) > 1:
            mon_w, mon_h = max(1, int(monitor_size[0])), max(1, int(monitor_size[1]))
            out_covers = resolve_cover_overlaps(out_covers, mon_w=mon_w, mon_h=mon_h, gap=6)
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


class MenuRecallCache:
    """Remembers menus with >=3 verified DB/Live/Override covers and restores them without OCR."""

    def __init__(
        self,
        max_entries: int = 32,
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
            for item in (raw.get("entries") or [])[-self.max_entries :]:
                grid = item.get("grid")
                cov_dicts = item.get("covers")
                if not isinstance(grid, list) or len(grid) != self.grid_w * self.grid_h:
                    continue
                if not isinstance(cov_dicts, list) or not cov_dicts:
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
                    "grid": [int(v) for v in grid],
                    "covers": covers,
                    "blocks": list(item.get("blocks") or []),
                    "primary_block_index": int(item.get("primary_block_index", 0)),
                    "primary_analysis": dict(item.get("primary_analysis") or {}),
                    "saved_at": time.monotonic(),
                }
            with self._lock:
                self._entries = loaded
                self._seq = seq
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
        if not grid:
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
        if not grid:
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
