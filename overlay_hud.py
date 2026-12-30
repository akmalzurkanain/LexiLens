"""Pure-Python Win32 transparent click-through HUD overlay for Monitor 1.

Uses ONLY Python stdlib ``ctypes`` and Microsoft-signed Windows OS DLLs
(``user32.dll``, ``gdi32.dll``, ``kernel32.dll``) so it stays 100% compatible
with Windows 11 Smart App Control (zero unsigned third-party binaries).

On Windows 10 2004+ / Windows 11, ``SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)``
keeps the overlay invisible to screen capture so LexiLens never OCRs its own English.
"""

from __future__ import annotations

import ctypes
import sys
import threading
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

from logger_utils import get_logger

_LOG = get_logger("overlay")

# Win32 constants
WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

LWA_COLORKEY = 0x00000001
LWA_ALPHA = 0x00000002
WDA_EXCLUDEFROMCAPTURE = 0x00000011
SRCCOPY = 0x00CC0020

SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010

WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_PAINT = 0x000F
WM_ERASEBKGND = 0x0014
WM_APP = 0x8000
WM_LEXI_SHOW = WM_APP + 1
WM_LEXI_REFRESH = WM_APP + 2
WM_LEXI_MOVE = WM_APP + 3

TRANSPARENT_BK = 1
DT_LEFT = 0x0000
DT_CENTER = 0x0001
DT_RIGHT = 0x0002
DT_WORDBREAK = 0x0010
DT_CALCRECT = 0x0400
DT_NOPREFIX = 0x0800

NONANTIALIASED_QUALITY = 3
CLEARTYPE_QUALITY = 5
FW_SEMIBOLD = 600
FW_BOLD = 700
DEFAULT_CHARSET = 1
OUT_DEFAULT_PRECIS = 0
CLIP_DEFAULT_PRECIS = 0
DEFAULT_PITCH = 0
PS_SOLID = 0
NULL_PEN = 8

# Chroma-key color (COLORREF is 0x00BBGGRR; magenta = 0x00FF00FF)
COLORKEY_MAGENTA = 0x00FF00FF
COLOR_BOX_BG = 0x00221612  # RGB(18, 22, 34) dark slate
COLOR_BOX_BORDER = 0x00F16663  # RGB(99, 102, 241) indigo accent
COLOR_TEXT_LIGHT = 0x00FCF7F5  # RGB(245, 247, 252)
COLOR_TEXT_WHITE = 0x00FFFFFF
COLOR_OUTLINE_DARK = 0x00120C0A  # RGB(10, 12, 18)
COLOR_SPEAKER_GOLD = 0x0015CCFA  # RGB(250, 204, 21)


def _rgb(r: int, g: int, b: int) -> int:
    return (b << 16) | (g << 8) | r


@dataclass
class OverlayCover:
    """One English translation cover placed over a Japanese game text region."""

    x: int
    y: int
    w: int
    h: int
    text: str
    speaker: str = ""
    source_jp: str = ""
    kind: str = "hud"  # "dialogue" | "hud"
    align: str = "left"  # "left" | "center" | "right"
    norm_x: float = 0.0
    norm_y: float = 0.0
    norm_w: float = 0.0
    norm_h: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


import re

_TRAILING_KEYBIND_RE = re.compile(r"\s+\[[A-Za-z][A-Za-z0-9 _/+.:-]{1,48}\]\s*$")
_KEYBIND_REQUIRED_TAIL_RE = re.compile(
    r"(?:\b(?:press|hold|tap|use|with|or|and)|[+/:])\s*$",
    re.I,
)


def clean_hud_keybind_label(text: str, kind: str = "hud") -> str:
    """Strip redundant trailing engine action tags (e.g. ``[Hide Show Pet]``) on compact HUD labels."""
    raw = str(text or "")
    if kind != "hud" or len(raw) > 72:
        return raw
    m = _TRAILING_KEYBIND_RE.search(raw)
    if not m:
        return raw
    prefix = raw[: m.start()].rstrip()
    if len(re.findall(r"[A-Za-z]", prefix)) < 3:
        return raw
    if _KEYBIND_REQUIRED_TAIL_RE.search(prefix):
        return raw
    return prefix


def _box_containment_ratio(
    a: tuple[int, int, int, int],
    b: tuple[int, int, int, int],
) -> float:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    if aw <= 0 or ah <= 0 or bw <= 0 or bh <= 0:
        return 0.0
    ix1 = max(ax1, bx1)
    iy1 = max(ay1, by1)
    ix2 = min(ax1 + aw, bx1 + bw)
    iy2 = min(ay1 + ah, by1 + bh)
    iw = max(0, ix2 - ix1)
    ih = max(0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    return inter / max(1, min(aw * ah, bw * bh))


def _strip_alpha_lower(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def estimate_cover_box(
    x: int,
    y: int,
    w: int,
    h: int,
    text: str,
    kind: str,
    align: str,
    font_scale: float,
    mon_w: int,
    mon_h: int,
    placement: str = "cover",
    max_width_override: Optional[int] = None,
) -> tuple[int, int, int, int]:
    """Size cover snugly around English text without clipping or blocking adjacent icons."""
    import math

    is_dlg = kind == "dialogue"
    base_px = int(round((24 if is_dlg else 16) * max(0.7, min(1.5, float(font_scale)))))
    font_px = max(12, min(40, base_px))
    if not is_dlg and max_width_override is not None and max_width_override < 200:
        font_px = max(11, min(40, base_px))
    char_w = max(7.0, font_px * 0.56)

    text_len = max(1, len(text or ""))
    # Estimate natural single-line width plus horizontal padding
    pad_est = 24 if is_dlg else 16
    desired_text_w = int(math.ceil(text_len * char_w)) + pad_est
    if is_dlg:
        max_w = int(mon_w * 0.58)
        min_w = int(mon_w * 0.42)
        target_w = max(w, min_w, min(max_w, desired_text_w))
        cx = x + w / 2.0
        if align == "center" and 0.38 <= (cx / max(1, mon_w)) <= 0.62:
            cx = mon_w / 2.0
        nx = max(8, min(mon_w - target_w - 8, int(round(cx - target_w / 2.0))))
        nw = min(target_w, mon_w - nx - 8)
    else:
        max_w = int(mon_w * 0.28)
        if max_width_override is not None:
            max_w = min(max_w, max(64, int(max_width_override)))
        min_w = 36
        target_w = max(min(w, max_w), min_w, min(max_w, desired_text_w))
        if align == "right":
            right_edge = min(mon_w - 6, x + w)
            nx = max(6, right_edge - target_w)
            nw = max(min_w, right_edge - nx)
        elif align == "center":
            cx = x + w / 2.0
            nx = max(6, min(mon_w - target_w - 6, int(round(cx - target_w / 2.0))))
            nw = min(target_w, mon_w - nx - 6)
        else:
            nx = max(6, min(mon_w - 42, x))
            nw = min(target_w, mon_w - nx - 6)

    chars_per_line = max(6, int((nw - pad_est) / char_w))
    explicit_lines = (text or "").splitlines() or [text or ""]
    wrapped_lines = 0
    for line in explicit_lines:
        wrapped_lines += max(1, int(math.ceil(max(1, len(line)) / chars_per_line)))
    line_h = max(16, int(round(font_px * 1.38)))
    if is_dlg:
        needed_h = wrapped_lines * line_h + 14
        max_dlg_h = max(140, int(mon_h * 0.24))
        nh = max(min(h, max_dlg_h), 42, needed_h)
        nh = min(nh, max(28, mon_h - 16))
        ny = max(4, min(mon_h - nh - 4, y))
    else:
        needed_h = wrapped_lines * line_h + (6 if wrapped_lines == 1 else 10)
        nh = max(22, min(max(22, mon_h - 16), needed_h))
        if placement == "above" and wrapped_lines <= 2 and nh <= 48:
            ny = y - nh - 4
            if ny < 4:
                ny = min(mon_h - nh - 4, y + h + 4)
        else:
            ny = int(round(y + (h - nh) / 2.0))
        ny = max(4, min(mon_h - nh - 4, ny))
    return nx, ny, nw, nh


def resolve_cover_overlaps(
    covers: List[OverlayCover],
    mon_w: int,
    mon_h: int,
    gap: int = 4,
    max_nudge: int = 56,
) -> List[OverlayCover]:
    """Nudge colliding boxes vertically so English labels never stack far from their source text."""
    if len(covers) <= 1:
        return covers

    ordered = sorted(covers, key=lambda c: (c.y, c.x))
    placed: List[OverlayCover] = []
    for cur in ordered:
        orig_y = cur.y
        for prev in placed:
            horiz_overlap = min(cur.x + cur.w, prev.x + prev.w) - max(cur.x, prev.x)
            if horiz_overlap <= 4:
                continue
            prev_bottom = prev.y + prev.h
            if cur.y < prev_bottom + gap and prev.y < cur.y + cur.h + gap:
                pair_max_nudge = (
                    min(max_nudge, 14)
                    if (prev.kind == "hud" and cur.kind == "hud" and prev.h <= 32 and cur.h <= 32)
                    else max_nudge
                )
                new_y = min(orig_y + pair_max_nudge, prev_bottom + gap)
                if new_y + cur.h <= mon_h - 4:
                    cur.y = new_y
                else:
                    cur.y = max(4, mon_h - cur.h - 4)
        cur.norm_y = round(cur.y / max(1, mon_h), 4)
        placed.append(cur)
    return placed


def build_overlay_covers(
    blocks: List[Dict[str, Any]],
    capture_region: Optional[Dict[str, Any]],
    monitor: Dict[str, Any],
    show_hud_covers: bool = True,
    show_speaker: bool = True,
    font_scale: float = 1.0,
    placement: str = "cover",
    apply_overlap_resolution: bool = True,
) -> List[OverlayCover]:
    """Project analyzed OCR blocks from ``capture_region`` coordinates onto ``monitor``."""
    mon_left = int(monitor.get("left", 0))
    mon_top = int(monitor.get("top", 0))
    mon_w = max(1, int(monitor.get("width", 1920)))
    mon_h = max(1, int(monitor.get("height", 1080)))

    cap_left = int(capture_region.get("left", mon_left)) if capture_region else mon_left
    cap_top = int(capture_region.get("top", mon_top)) if capture_region else mon_top
    cap_w = max(1, int(capture_region.get("width", mon_w))) if capture_region else mon_w
    cap_h = max(1, int(capture_region.get("height", mon_h))) if capture_region else mon_h
    safe_placement = "above" if placement == "above" else "cover"

    # Pass 1: filter blocks and compute raw monitor-space bounds
    prepared: List[tuple[Dict[str, Any], str, str, str, int, int, int, int]] = []
    for blk in blocks:
        kind = str(blk.get("kind") or "hud")
        if kind == "speaker" and not show_speaker:
            continue
        if not show_hud_covers and kind != "dialogue":
            continue

        text = str(blk.get("display_translation") or blk.get("sentence_translation") or "").strip()
        text = clean_hud_keybind_label(text, kind=kind)
        if not text:
            continue

        nb = blk.get("norm_box")
        box = blk.get("box")
        if isinstance(nb, dict) and {"x", "y", "w", "h"}.issubset(nb.keys()):
            abs_x = cap_left + float(nb["x"]) * cap_w
            abs_y = cap_top + float(nb["y"]) * cap_h
            abs_w = float(nb["w"]) * cap_w
            abs_h = float(nb["h"]) * cap_h
        elif isinstance(box, list) and len(box) >= 4:
            abs_x = cap_left + float(box[0])
            abs_y = cap_top + float(box[1])
            abs_w = float(box[2])
            abs_h = float(box[3])
        else:
            continue

        align = str(blk.get("align") or ("center" if kind == "dialogue" else "left"))
        if align not in ("left", "center", "right"):
            align = "left"

        if kind == "dialogue":
            pad_x, pad_top, pad_bottom = 10, 6, 14
            raw_x = max(0, int(round(abs_x - mon_left - pad_x)))
            raw_y = max(0, int(round(abs_y - mon_top - pad_top)))
            raw_w = max(40, int(round(abs_w + pad_x * 2)))
            raw_h = max(24, int(round(abs_h + pad_top + pad_bottom)))
        else:
            # Icon-safe inward padding: keep right edge tight against keycaps/icons
            pad_x, pad_y = 2, 2
            if align == "left":
                raw_x = max(0, int(round(abs_x - mon_left)))
                raw_w = max(28, int(round(abs_w + pad_x)))
            elif align == "right":
                # Trim trailing icon-glyph dot/circle artifacts on edge-right prompts so (A)/(X) icons stay clear
                src_jp = str(blk.get("sentence") or "").strip()
                eff_w = abs_w
                if (
                    src_jp
                    and src_jp.endswith(("・", "。", "0", "O", "◎", "○", "●", "."))
                    and (abs_x - mon_left + abs_w) >= mon_w * 0.952
                ):
                    icon_trim = min(int(round(abs_w * 0.25)), max(22, int(round(mon_w * 0.016))))
                    eff_w = max(24.0, abs_w - icon_trim)
                # Expand strictly leftward so leading JP glyph is covered while [RB]+[Y] stays clear
                left_pad = max(14, int(round(abs_h * 0.7)))
                raw_x = max(0, int(round(abs_x - mon_left - left_pad)))
                raw_w = max(28, int(round(eff_w + left_pad + pad_x)))
            else:
                raw_x = max(0, int(round(abs_x - mon_left - pad_x)))
                raw_w = max(28, int(round(abs_w + pad_x * 2)))
            raw_y = max(0, int(round(abs_y - mon_top - pad_y)))
            raw_h = max(20, int(round(abs_h + pad_y * 2)))

        prepared.append((blk, kind, text, align, raw_x, raw_y, raw_w, raw_h))

    # Pass 2: clamp same-row HUD covers so shop/menu grid labels don't spill into adjacent columns
    default_hud_max_w = int(mon_w * 0.28)
    covers: List[OverlayCover] = []
    for i, (blk, kind, text, align, raw_x, raw_y, raw_w, raw_h) in enumerate(prepared):
        max_w_override: Optional[int] = None
        if kind == "hud":
            cx_i = raw_x + raw_w / 2.0
            spans: List[int] = []
            half_gaps: List[int] = []
            for j, (_b2, k2, _t2, _a2, rx_j, ry_j, rw_j, rh_j) in enumerate(prepared):
                if i == j or k2 != "hud":
                    continue
                v_overlap = min(raw_y + raw_h, ry_j + rh_j) - max(raw_y, ry_j)
                if v_overlap < 0.40 * min(raw_h, rh_j):
                    continue
                if align == "left":
                    if rx_j >= raw_x + max(96, raw_w - 12):
                        spans.append(rx_j - raw_x - 4)
                elif align == "right":
                    if rx_j + rw_j <= raw_x + raw_w - max(96, raw_w - 12):
                        spans.append((raw_x + raw_w) - (rx_j + rw_j) - 4)
                else:
                    if rx_j > cx_i + 12:
                        half_gaps.append(int(round(rx_j - cx_i - 4)))
                    elif rx_j + rw_j < cx_i - 12:
                        half_gaps.append(int(round(cx_i - (rx_j + rw_j) - 4)))
            if align in ("left", "right") and spans:
                max_w_override = max(110, min(default_hud_max_w, min(spans)))
            elif align == "center" and half_gaps:
                max_w_override = max(110, min(default_hud_max_w, 2 * min(half_gaps)))

        lx, ly, lw, lh = estimate_cover_box(
            raw_x,
            raw_y,
            raw_w,
            raw_h,
            text,
            kind,
            align,
            font_scale,
            mon_w,
            mon_h,
            placement=safe_placement,
            max_width_override=max_w_override,
        )
        if lw <= 0 or lh <= 0:
            continue

        speaker = ""
        if show_speaker:
            speaker = str(blk.get("speaker_en") or blk.get("speaker") or "").strip()

        covers.append(
            OverlayCover(
                x=lx,
                y=ly,
                w=lw,
                h=lh,
                text=text,
                speaker=speaker,
                source_jp=str(blk.get("sentence") or ""),
                kind=kind,
                align=align,
                norm_x=round(lx / mon_w, 4),
                norm_y=round(ly / mon_h, 4),
                norm_w=round(lw / mon_w, 4),
                norm_h=round(lh / mon_h, 4),
            )
        )

    # Drop stray HUD fragments contained inside or duplicating the start of a dialogue box
    dlg_covers = [c for c in covers if c.kind == "dialogue"]
    if dlg_covers:
        filtered_covers: List[OverlayCover] = []
        for cov in covers:
            if cov.kind == "hud":
                c_clean = _strip_alpha_lower(cov.text)
                suppressed = False
                for dlg in dlg_covers:
                    if _box_containment_ratio((cov.x, cov.y, cov.w, cov.h), (dlg.x, dlg.y, dlg.w, dlg.h)) >= 0.50:
                        suppressed = True
                        break
                    d_clean = _strip_alpha_lower(dlg.text)
                    h_ov = min(cov.x + cov.w, dlg.x + dlg.w) - max(cov.x, dlg.x)
                    if (
                        1 <= len(c_clean) <= 16
                        and d_clean.startswith(c_clean)
                        and h_ov > 0
                        and (dlg.y - 16 <= cov.y <= dlg.y + dlg.h + 24)
                    ):
                        suppressed = True
                        break
                if suppressed:
                    continue
            filtered_covers.append(cov)
        covers = filtered_covers

    if not apply_overlap_resolution:
        return covers
    return resolve_cover_overlaps(covers, mon_w=mon_w, mon_h=mon_h, gap=4)


class OverlayHUDManager:
    """Manages an optional click-through, always-on-top English HUD overlay on Monitor 1."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.supported: bool = sys.platform == "win32"
        self.enabled: bool = False
        self.monitor_index: int = 1
        self.style: str = "dark_box"  # "dark_box" | "outlined_text"
        self.placement: str = "cover"  # "cover" | "above"
        self.opacity: float = 0.90  # 0.55..1.0
        self.font_scale: float = 1.0
        self.show_speaker: bool = True
        self.show_hud_covers: bool = True
        self.display_affinity_active: bool = False
        self.temporarily_hidden: bool = False
        self.last_error: Optional[str] = None
        self._covers: List[OverlayCover] = []
        self._last_covers_sig: Optional[Tuple[Any, ...]] = None
        self._monitor: Dict[str, Any] = {"left": 0, "top": 0, "width": 1920, "height": 1080, "index": 1}

        # Win32 runtime handles (created lazily on Windows when enabled)
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._hwnd: Optional[int] = None
        self._wndproc_ref: Any = None
        self._user32: Any = None
        self._gdi32: Any = None
        self._kernel32: Any = None

    def configure(
        self,
        enabled: Optional[bool] = None,
        style: Optional[str] = None,
        placement: Optional[str] = None,
        opacity: Optional[float] = None,
        font_scale: Optional[float] = None,
        monitor_index: Optional[int] = None,
        show_speaker: Optional[bool] = None,
        show_hud_covers: Optional[bool] = None,
        monitor: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            if style in ("dark_box", "outlined_text"):
                self.style = style
            if placement in ("cover", "above"):
                self.placement = placement
            if opacity is not None:
                self.opacity = max(0.55, min(1.0, float(opacity)))
            if font_scale is not None:
                self.font_scale = max(0.7, min(1.5, float(font_scale)))
            if monitor_index is not None:
                self.monitor_index = max(1, int(monitor_index))
            if show_speaker is not None:
                self.show_speaker = bool(show_speaker)
            if show_hud_covers is not None:
                self.show_hud_covers = bool(show_hud_covers)
            if monitor is not None:
                self._monitor = dict(monitor)
            if enabled is not None:
                self.enabled = bool(enabled)
                if not self.enabled:
                    self.temporarily_hidden = False
            self._last_covers_sig = None
            should_show = self.enabled and not self.temporarily_hidden

        if self.supported:
            if self.enabled:
                self._ensure_window()
                if self._hwnd:
                    self._user32.PostMessageW(self._hwnd, WM_LEXI_MOVE, 0, 0)
                    self._user32.PostMessageW(self._hwnd, WM_LEXI_SHOW, 1 if should_show else 0, 0)
                    self._user32.PostMessageW(self._hwnd, WM_LEXI_REFRESH, 0, 0)
            elif self._hwnd:
                self._user32.PostMessageW(self._hwnd, WM_LEXI_SHOW, 0, 0)

        return self.get_status()

    def set_temporarily_hidden(self, hidden: bool) -> None:
        """Temporarily hide or restore the overlay (e.g. when user Alt+Tabs out of game)."""
        with self._lock:
            target_hidden = bool(hidden)
            if self.temporarily_hidden == target_hidden:
                return
            self.temporarily_hidden = target_hidden
            should_show = self.enabled and not self.temporarily_hidden
            hwnd = self._hwnd
        if self.supported and hwnd and self._user32:
            try:
                self._user32.PostMessageW(hwnd, WM_LEXI_SHOW, 1 if should_show else 0, 0)
            except Exception as exc:
                self.last_error = str(exc)

    def update_covers(self, covers: List[OverlayCover]) -> bool:
        """Update active overlay covers; returns False and skips repaint if unchanged."""
        sig = tuple(
            (c.x, c.y, c.w, c.h, c.text, c.speaker, c.kind, c.align)
            for c in covers
        )
        with self._lock:
            if sig == self._last_covers_sig:
                return False
            self._covers = list(covers)
            self._last_covers_sig = sig
            visible = self.enabled and not self.temporarily_hidden
        if self.supported and self._hwnd and visible:
            try:
                self._user32.PostMessageW(self._hwnd, WM_LEXI_REFRESH, 0, 0)
            except Exception as exc:
                self.last_error = str(exc)
        return True

    def get_covers(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [c.to_dict() for c in self._covers]

    def get_monitor(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._monitor)

    def stop(self) -> None:
        with self._lock:
            self.enabled = False
            self.temporarily_hidden = False
            hwnd = self._hwnd
        if self.supported and hwnd and self._user32:
            try:
                self._user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "supported": self.supported,
                "enabled": self.enabled,
                "temporarily_hidden": self.temporarily_hidden,
                "monitor_index": self.monitor_index,
                "style": self.style,
                "placement": self.placement,
                "opacity": round(self.opacity, 2),
                "font_scale": round(self.font_scale, 2),
                "show_speaker": self.show_speaker,
                "show_hud_covers": self.show_hud_covers,
                "display_affinity_active": self.display_affinity_active,
                "cover_count": len(self._covers),
                "last_error": self.last_error,
            }

    # ------------------------------------------------------------------
    # Windows Win32 overlay thread (64-bit safe ctypes declarations)
    # ------------------------------------------------------------------

    def _ensure_window(self) -> None:
        if not self.supported:
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._ready.clear()
            self._thread = threading.Thread(
                target=self._run_win32_loop,
                daemon=True,
                name="lexilens-overlay",
            )
            self._thread.start()
        self._ready.wait(timeout=3.0)

    def _run_win32_loop(self) -> None:
        try:
            from ctypes import wintypes

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._user32 = user32
            self._gdi32 = gdi32
            self._kernel32 = kernel32

            LRESULT = ctypes.c_ssize_t
            WPARAM = ctypes.c_size_t
            LPARAM = ctypes.c_ssize_t

            WNDPROC = ctypes.WINFUNCTYPE(
                LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM
            )

            class WNDCLASSEXW(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.UINT),
                    ("style", wintypes.UINT),
                    ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE),
                    ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE),
                    ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR),
                    ("hIconSm", wintypes.HICON),
                ]

            class PAINTSTRUCT(ctypes.Structure):
                _fields_ = [
                    ("hdc", wintypes.HDC),
                    ("fErase", wintypes.BOOL),
                    ("rcPaint", wintypes.RECT),
                    ("fRestore", wintypes.BOOL),
                    ("fIncUpdate", wintypes.BOOL),
                    ("rgbReserved", wintypes.BYTE * 32),
                ]

            # Explicit 64-bit safe signatures
            kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            kernel32.GetModuleHandleW.restype = wintypes.HMODULE

            user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
            user32.RegisterClassExW.restype = wintypes.ATOM
            user32.CreateWindowExW.argtypes = [
                wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
            ]
            user32.CreateWindowExW.restype = wintypes.HWND
            user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
            user32.DefWindowProcW.restype = LRESULT
            user32.SetLayeredWindowAttributes.argtypes = [
                wintypes.HWND, wintypes.DWORD, ctypes.c_ubyte, wintypes.DWORD
            ]
            user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
            user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
            user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
            user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.ShowWindow.restype = wintypes.BOOL
            user32.SetWindowPos.argtypes = [
                wintypes.HWND, wintypes.HWND,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
            ]
            user32.SetWindowPos.restype = wintypes.BOOL
            user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT), wintypes.BOOL]
            user32.InvalidateRect.restype = wintypes.BOOL
            user32.UpdateWindow.argtypes = [wintypes.HWND]
            user32.UpdateWindow.restype = wintypes.BOOL
            user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
            user32.PostMessageW.restype = wintypes.BOOL
            user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
            user32.GetMessageW.restype = wintypes.BOOL
            user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
            user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
            user32.DispatchMessageW.restype = LRESULT
            user32.PostQuitMessage.argtypes = [ctypes.c_int]
            user32.DestroyWindow.argtypes = [wintypes.HWND]
            user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
            user32.BeginPaint.restype = wintypes.HDC
            user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
            user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
            user32.DrawTextW.argtypes = [
                wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT
            ]
            user32.DrawTextW.restype = ctypes.c_int

            gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
            gdi32.CreateCompatibleDC.restype = wintypes.HDC
            gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
            gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
            gdi32.DeleteDC.argtypes = [wintypes.HDC]
            gdi32.DeleteDC.restype = wintypes.BOOL
            gdi32.BitBlt.argtypes = [
                wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
            ]
            gdi32.BitBlt.restype = wintypes.BOOL
            gdi32.CreateSolidBrush.argtypes = [wintypes.DWORD]
            gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
            gdi32.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.DWORD]
            gdi32.CreatePen.restype = wintypes.HPEN
            gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
            gdi32.SelectObject.restype = wintypes.HGDIOBJ
            gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
            gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
            gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.DWORD]
            gdi32.RoundRect.argtypes = [
                wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int
            ]
            gdi32.CreateFontW.argtypes = [
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
            ]
            gdi32.CreateFontW.restype = wintypes.HFONT

            def _apply_window_opacity(target_hwnd: int) -> None:
                with self._lock:
                    op = self.opacity
                alpha_byte = max(140, min(255, int(round(op * 255))))
                if op < 0.999:
                    user32.SetLayeredWindowAttributes(
                        target_hwnd, COLORKEY_MAGENTA, alpha_byte, LWA_COLORKEY | LWA_ALPHA
                    )
                else:
                    user32.SetLayeredWindowAttributes(
                        target_hwnd, COLORKEY_MAGENTA, 255, LWA_COLORKEY
                    )

            def _paint_overlay(hwnd: int) -> None:
                ps = PAINTSTRUCT()
                screen_hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
                if not screen_hdc:
                    return
                mem_dc = None
                mem_bmp = None
                old_bmp = None
                try:
                    rc = wintypes.RECT()
                    user32.GetClientRect(hwnd, ctypes.byref(rc))
                    cw = int(rc.right - rc.left)
                    ch = int(rc.bottom - rc.top)

                    hdc = screen_hdc
                    if cw > 0 and ch > 0:
                        cand_dc = gdi32.CreateCompatibleDC(screen_hdc)
                        cand_bmp = gdi32.CreateCompatibleBitmap(screen_hdc, cw, ch) if cand_dc else None
                        if cand_dc and cand_bmp:
                            mem_dc = cand_dc
                            mem_bmp = cand_bmp
                            old_bmp = gdi32.SelectObject(mem_dc, mem_bmp)
                            hdc = mem_dc
                        elif cand_dc:
                            gdi32.DeleteDC(cand_dc)

                    key_brush = gdi32.CreateSolidBrush(COLORKEY_MAGENTA)
                    user32.FillRect(hdc, ctypes.byref(rc), key_brush)
                    gdi32.DeleteObject(key_brush)

                    with self._lock:
                        covers = list(self._covers)
                        style = self.style
                        font_scale = self.font_scale

                    gdi32.SetBkMode(hdc, TRANSPARENT_BK)

                    for cov in covers:
                        is_dlg = cov.kind == "dialogue"
                        base_px = int(round((24 if is_dlg else 16) * font_scale))
                        font_px = max(12, min(40, base_px))
                        quality = CLEARTYPE_QUALITY if style == "dark_box" else NONANTIALIASED_QUALITY

                        align_flag = DT_LEFT
                        if cov.align == "center":
                            align_flag = DT_CENTER
                        elif cov.align == "right":
                            align_flag = DT_RIGHT
                        dt_flags = align_flag | DT_WORDBREAK | DT_NOPREFIX

                        pad_x = (10 if is_dlg else 6) if style == "dark_box" else 2
                        pad_y = (6 if is_dlg else 4) if style == "dark_box" else 2
                        draw_x = max(0, min(max(0, int(rc.right) - 32), cov.x))
                        draw_y = max(0, min(max(0, int(rc.bottom) - 20), cov.y))
                        draw_w = max(32, min(int(rc.right) - draw_x, cov.w))
                        draw_h = max(20, min(int(rc.bottom) - draw_y, cov.h))
                        inner_w = max(20, draw_w - pad_x * 2)
                        max_box_h = max(draw_h, int(rc.bottom) - draw_y - 4)

                        # Measure text with DT_CALCRECT; expand height or step font down to 12px
                        hfont = None
                        old_font = None
                        measured_h = 0
                        while True:
                            cand_font = gdi32.CreateFontW(
                                -font_px, 0, 0, 0, FW_SEMIBOLD, 0, 0, 0,
                                DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                                quality, DEFAULT_PITCH, "Segoe UI",
                            )
                            prev_f = gdi32.SelectObject(hdc, cand_font)
                            if old_font is None:
                                old_font = prev_f
                            elif hfont is not None:
                                gdi32.DeleteObject(hfont)
                            hfont = cand_font

                            calc_rc = wintypes.RECT(0, 0, inner_w, 0)
                            user32.DrawTextW(hdc, cov.text, -1, ctypes.byref(calc_rc), dt_flags | DT_CALCRECT)
                            measured_h = int(calc_rc.bottom - calc_rc.top)
                            needed_h = measured_h + pad_y * 2
                            if needed_h <= draw_h:
                                break
                            if needed_h <= max_box_h:
                                draw_h = needed_h
                                break
                            if font_px <= 12:
                                draw_h = min(max_box_h, needed_h)
                                break
                            font_px = max(12, font_px - 2)

                        if style == "dark_box":
                            box_brush = gdi32.CreateSolidBrush(COLOR_BOX_BG)
                            border_pen = gdi32.CreatePen(PS_SOLID, 1, COLOR_BOX_BORDER)
                            old_brush = gdi32.SelectObject(hdc, box_brush)
                            old_pen = gdi32.SelectObject(hdc, border_pen)
                            gdi32.RoundRect(hdc, draw_x, draw_y, draw_x + draw_w, draw_y + draw_h, 10, 10)
                            gdi32.SelectObject(hdc, old_brush)
                            gdi32.SelectObject(hdc, old_pen)
                            gdi32.DeleteObject(box_brush)
                            gdi32.DeleteObject(border_pen)

                            inner_h = max(1, draw_h - pad_y * 2)
                            v_off = max(0, (inner_h - measured_h) // 2)
                            trc = wintypes.RECT(draw_x + pad_x, draw_y + pad_y + v_off, draw_x + draw_w - pad_x, draw_y + draw_h - pad_y)
                            gdi32.SetTextColor(hdc, COLOR_TEXT_LIGHT)
                            user32.DrawTextW(hdc, cov.text, -1, ctypes.byref(trc), dt_flags)
                        else:
                            # Outlined white text directly over chroma-key (no alpha halo)
                            gdi32.SetTextColor(hdc, COLOR_OUTLINE_DARK)
                            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                                orc = wintypes.RECT(draw_x + dx, draw_y + dy, draw_x + draw_w + dx, draw_y + draw_h + dy)
                                user32.DrawTextW(hdc, cov.text, -1, ctypes.byref(orc), dt_flags)
                            gdi32.SetTextColor(hdc, COLOR_TEXT_WHITE)
                            trc = wintypes.RECT(draw_x, draw_y, draw_x + draw_w, draw_y + draw_h)
                            user32.DrawTextW(hdc, cov.text, -1, ctypes.byref(trc), dt_flags)

                        if cov.speaker:
                            spk_px = max(12, font_px - 3)
                            spk_font = gdi32.CreateFontW(
                                -spk_px, 0, 0, 0, FW_BOLD, 0, 0, 0,
                                DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                                quality, DEFAULT_PITCH, "Segoe UI",
                            )
                            gdi32.SelectObject(hdc, spk_font)
                            sy = max(0, draw_y - spk_px - 8)
                            if style == "dark_box":
                                calc_spk = wintypes.RECT(0, 0, max(80, draw_w), 0)
                                user32.DrawTextW(hdc, cov.speaker, -1, ctypes.byref(calc_spk), DT_LEFT | DT_NOPREFIX | DT_CALCRECT)
                                sw = min(draw_w, max(90, int(calc_spk.right - calc_spk.left) + 20))
                                sx = draw_x + (draw_w - sw) // 2 if cov.align == "center" else draw_x
                                sbrush = gdi32.CreateSolidBrush(COLOR_BOX_BG)
                                spen = gdi32.CreatePen(PS_SOLID, 1, COLOR_SPEAKER_GOLD)
                                ob = gdi32.SelectObject(hdc, sbrush)
                                op = gdi32.SelectObject(hdc, spen)
                                gdi32.RoundRect(hdc, sx, sy, sx + sw, sy + spk_px + 8, 8, 8)
                                gdi32.SelectObject(hdc, ob)
                                gdi32.SelectObject(hdc, op)
                                gdi32.DeleteObject(sbrush)
                                gdi32.DeleteObject(spen)
                                src = wintypes.RECT(sx + 6, sy + 3, sx + sw - 6, sy + spk_px + 5)
                                gdi32.SetTextColor(hdc, COLOR_SPEAKER_GOLD)
                                user32.DrawTextW(hdc, cov.speaker, -1, ctypes.byref(src), DT_CENTER | DT_NOPREFIX)
                            else:
                                gdi32.SetTextColor(hdc, COLOR_OUTLINE_DARK)
                                for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                                    orc = wintypes.RECT(draw_x + dx, sy + dy, draw_x + draw_w + dx, sy + spk_px + 6 + dy)
                                    user32.DrawTextW(hdc, cov.speaker, -1, ctypes.byref(orc), align_flag | DT_NOPREFIX)
                                src = wintypes.RECT(draw_x, sy, draw_x + draw_w, sy + spk_px + 6)
                                gdi32.SetTextColor(hdc, COLOR_SPEAKER_GOLD)
                                user32.DrawTextW(hdc, cov.speaker, -1, ctypes.byref(src), align_flag | DT_NOPREFIX)
                            gdi32.SelectObject(hdc, hfont)
                            gdi32.DeleteObject(spk_font)

                        if old_font is not None:
                            gdi32.SelectObject(hdc, old_font)
                        if hfont is not None:
                            gdi32.DeleteObject(hfont)

                    if mem_dc is not None and cw > 0 and ch > 0:
                        gdi32.BitBlt(screen_hdc, 0, 0, cw, ch, mem_dc, 0, 0, SRCCOPY)
                finally:
                    if mem_dc is not None:
                        if old_bmp is not None:
                            gdi32.SelectObject(mem_dc, old_bmp)
                        if mem_bmp is not None:
                            gdi32.DeleteObject(mem_bmp)
                        gdi32.DeleteDC(mem_dc)
                    user32.EndPaint(hwnd, ctypes.byref(ps))

            def _wndproc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
                if msg == WM_PAINT:
                    _paint_overlay(hwnd)
                    return 0
                if msg == WM_ERASEBKGND:
                    return 1
                if msg == WM_LEXI_SHOW:
                    user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE if wparam else SW_HIDE)
                    if wparam:
                        user32.InvalidateRect(hwnd, None, False)
                        user32.UpdateWindow(hwnd)
                    return 0
                if msg == WM_LEXI_REFRESH:
                    _apply_window_opacity(hwnd)
                    user32.InvalidateRect(hwnd, None, False)
                    user32.UpdateWindow(hwnd)
                    return 0
                if msg == WM_LEXI_MOVE:
                    with self._lock:
                        mon = dict(self._monitor)
                    user32.SetWindowPos(
                        hwnd,
                        wintypes.HWND(-1),  # HWND_TOPMOST
                        int(mon.get("left", 0)),
                        int(mon.get("top", 0)),
                        int(mon.get("width", 1920)),
                        int(mon.get("height", 1080)),
                        SWP_NOACTIVATE,
                    )
                    return 0
                if msg == WM_CLOSE:
                    user32.DestroyWindow(hwnd)
                    return 0
                if msg == WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            self._wndproc_ref = WNDPROC(_wndproc)
            hinst = kernel32.GetModuleHandleW(None)
            cls_name = "LexiLensHUDOverlayClass"

            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._wndproc_ref
            wc.hInstance = hinst
            wc.lpszClassName = cls_name
            user32.RegisterClassExW(ctypes.byref(wc))

            with self._lock:
                mon = dict(self._monitor)

            ex_style = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            hwnd = user32.CreateWindowExW(
                ex_style,
                cls_name,
                "LexiLens HUD Overlay",
                WS_POPUP,
                int(mon.get("left", 0)),
                int(mon.get("top", 0)),
                int(mon.get("width", 1920)),
                int(mon.get("height", 1080)),
                None,
                None,
                hinst,
                None,
            )
            if not hwnd:
                self.last_error = f"CreateWindowExW failed (winerr={ctypes.get_last_error()})."
                _LOG.warning(self.last_error)
                self._ready.set()
                return

            _apply_window_opacity(hwnd)
            aff_ok = bool(user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE))
            with self._lock:
                self._hwnd = hwnd
                self.display_affinity_active = aff_ok
                self.last_error = None if aff_ok else "WDA_EXCLUDEFROMCAPTURE not supported on this OS build."

            _LOG.info(
                "HUD overlay window created (%dx%d at %d,%d, exclude_from_capture=%s).",
                int(mon.get("width", 1920)),
                int(mon.get("height", 1080)),
                int(mon.get("left", 0)),
                int(mon.get("top", 0)),
                aff_ok,
            )
            if self.enabled:
                user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
            self._ready.set()

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:
            with self._lock:
                self.last_error = str(exc)
            _LOG.exception("HUD overlay thread crashed: %s", exc)
        finally:
            with self._lock:
                self._hwnd = None
            self._ready.set()
