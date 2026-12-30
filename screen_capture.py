"""Multi-monitor, high-DPI screen capture and global hotkey bridge for LexiLens.

Designed specifically for the dual-monitor workflow:
- Game runs fullscreen or borderless on Monitor 1.
- LexiLens runs on Monitor 2 and silently captures Monitor 1 (either the
  entire Monitor 1 screen or a snipped region) via ``mss`` without attaching
  to game processes, injecting overlays, or stealing window focus.
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from logger_utils import get_logger
from ocr_engine import (
    compute_dhash,
    compute_grid_change_ratio,
    compute_luma_grid,
    hamming_distance,
    open_image_from_rgb,
)

_LOG = get_logger("capture")


def enable_windows_dpi_awareness() -> str:
    """Configure Per-Monitor V2 DPI awareness on Windows to prevent coordinate skew."""
    if sys.platform != "win32":
        return "non-windows"
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return "per-monitor-v2"
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return "per-monitor-v1"
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
        return "system-aware"
    except Exception:
        return "unavailable"


@dataclass
class CaptureRegion:
    """Screen coordinates for a Monitor 1 capture (full monitor or snipped region)."""

    left: int
    top: int
    width: int
    height: int
    monitor_index: int = 1
    dpi_scale: float = 1.0
    mode: str = "region"

    def to_mss_dict(self) -> Dict[str, int]:
        return {
            "left": int(self.left),
            "top": int(self.top),
            "width": max(10, int(self.width)),
            "height": max(10, int(self.height)),
        }

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ScreenCaptureManager:
    """Manages DPI-aware full-screen & region captures, Auto-Watch, and global hotkeys."""

    def __init__(
        self,
        region_file: Path | str = "data/last_region.json",
        snip_hotkey: str = "<alt>+q",
        recapture_hotkey: str = "<alt>+r",
        overlay_hotkey: str = "<alt>+o",
        snapshot_hotkey: str = "<alt>+b",
        record_hotkey: str = "<alt>+<shift>+b",
    ) -> None:
        self.dpi_mode = enable_windows_dpi_awareness()
        self.region_file = Path(region_file)
        self.region_file.parent.mkdir(parents=True, exist_ok=True)
        self.snip_hotkey = snip_hotkey
        self.recapture_hotkey = recapture_hotkey
        self.overlay_hotkey = overlay_hotkey
        self.snapshot_hotkey = snapshot_hotkey
        self.record_hotkey = record_hotkey
        self._lock = threading.RLock()

        self._on_capture_callback: Optional[Callable[[Any, CaptureRegion, str], None]] = None
        self._on_toggle_overlay_callback: Optional[Callable[[], None]] = None
        self._on_snapshot_callback: Optional[Callable[[], None]] = None
        self._on_record_callback: Optional[Callable[[], None]] = None
        self._capture_region_provider: Optional[Callable[[], Optional[CaptureRegion]]] = None
        self._hotkey_listener: Any = None
        self._hotkey_error: Optional[str] = None

        self._auto_watch_enabled = False
        self._auto_watch_interval = 0.8
        self._performance_mode = "balanced"
        self._force_recheck_at: float = 0.0
        self._last_change_ratio: float = 1.0
        self._consecutive_zero_regions: int = 0
        self._auto_watch_thread: Optional[threading.Thread] = None
        self._auto_watch_stop = threading.Event()
        self._last_dhash: Optional[int] = None
        self._last_luma_grid: Optional[List[int]] = None
        self._last_error: Optional[str] = None

    def has_display(self) -> bool:
        if sys.platform == "win32":
            return True
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))

    def get_monitors(self) -> List[Dict[str, Any]]:
        """Enumerate monitors including virtual desktop bounds (supports negative offsets)."""
        if not self.has_display():
            return [
                {"index": 0, "role": "virtual_desktop", "left": 0, "top": 0, "width": 3840, "height": 1080},
                {"index": 1, "role": "primary_game_monitor", "left": 0, "top": 0, "width": 1920, "height": 1080},
                {"index": 2, "role": "secondary_companion_monitor", "left": 1920, "top": 0, "width": 1920, "height": 1080},
            ]
        try:
            import mss

            with mss.mss() as sct:
                results: List[Dict[str, Any]] = []
                for idx, mon in enumerate(sct.monitors):
                    role = (
                        "virtual_desktop"
                        if idx == 0
                        else ("primary_game_monitor" if idx == 1 else f"secondary_monitor_{idx}")
                    )
                    results.append(
                        {
                            "index": idx,
                            "role": role,
                            "left": int(mon["left"]),
                            "top": int(mon["top"]),
                            "width": int(mon["width"]),
                            "height": int(mon["height"]),
                        }
                    )
                return results
        except Exception:
            return [
                {"index": 0, "role": "virtual_desktop", "left": 0, "top": 0, "width": 1920, "height": 1080},
                {"index": 1, "role": "primary_game_monitor", "left": 0, "top": 0, "width": 1920, "height": 1080},
            ]

    def save_last_region(self, region: CaptureRegion) -> CaptureRegion:
        with self._lock:
            tmp = self.region_file.with_suffix(".json.tmp")
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(region.to_dict(), fh, indent=2)
            tmp.replace(self.region_file)
            return region

    def load_last_region(self) -> Optional[CaptureRegion]:
        with self._lock:
            if not self.region_file.exists():
                return None
            try:
                with self.region_file.open("r", encoding="utf-8") as fh:
                    data = json.load(fh)
                return CaptureRegion(
                    left=int(data["left"]),
                    top=int(data["top"]),
                    width=int(data["width"]),
                    height=int(data["height"]),
                    monitor_index=int(data.get("monitor_index", 1)),
                    dpi_scale=float(data.get("dpi_scale", 1.0)),
                    mode=str(data.get("mode", "region")),
                )
            except Exception:
                return None

    def capture_region(self, region: CaptureRegion) -> Any:
        """Capture pixels from ``region`` via mss without stealing focus from Monitor 1."""
        if not self.has_display():
            raise RuntimeError(
                "No native graphical display detected in this headless environment. "
                "Use Ctrl+V paste, image upload, or Try Full Screen."
            )
        import mss

        with mss.mss() as sct:
            shot = sct.grab(region.to_mss_dict())
            return open_image_from_rgb(shot.size, shot.rgb)

    def capture_full_monitor(
        self,
        monitor_index: int = 1,
        source: str = "fullscreen_capture",
        invoke_callback: bool = True,
    ) -> Tuple[Any, CaptureRegion]:
        """Capture an entire Monitor (default Monitor 1) without stealing game focus."""
        monitors = self.get_monitors()
        mon = next((m for m in monitors if m["index"] == monitor_index), monitors[0])
        region = CaptureRegion(
            left=int(mon["left"]),
            top=int(mon["top"]),
            width=int(mon["width"]),
            height=int(mon["height"]),
            monitor_index=int(mon["index"]),
            mode="fullscreen",
        )
        self.save_last_region(region)
        img = self.capture_region(region)
        if invoke_callback and self._on_capture_callback is not None:
            self._on_capture_callback(img, region, source)
        return img, region

    def recapture_last_region(self, source: str = "hotkey_recapture") -> Any:
        """Grab the persisted Monitor 1 capture (full screen or snipped region)."""
        region = self.load_last_region()
        if region is None:
            img, _ = self.capture_full_monitor(monitor_index=1, source=source)
            return img

        img = self.capture_region(region)
        if self._on_capture_callback is not None:
            self._on_capture_callback(img, region, source)
        return img

    def open_snip_overlay(self) -> Optional[CaptureRegion]:
        """Launch a translucent multi-monitor snipping selector across the virtual desktop."""
        if not self.has_display():
            return None
        try:
            import tkinter as tk

            monitors = self.get_monitors()
            vscreen = monitors[0]
            selected: Dict[str, Any] = {}

            root = tk.Tk()
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            root.attributes("-alpha", 0.30)
            root.configure(bg="#020617")
            root.geometry(
                f"{vscreen['width']}x{vscreen['height']}+{vscreen['left']}+{vscreen['top']}"
            )

            canvas = tk.Canvas(root, cursor="cross", bg="#020617", highlightthickness=0)
            canvas.pack(fill=tk.BOTH, expand=True)

            state = {"x0": 0, "y0": 0, "rect": None}

            def on_press(event: Any) -> None:
                state["x0"] = event.x_root
                state["y0"] = event.y_root
                lx = event.x_root - vscreen["left"]
                ly = event.y_root - vscreen["top"]
                state["rect"] = canvas.create_rectangle(
                    lx, ly, lx, ly, outline="#38bdf8", width=2, fill="#0ea5e9"
                )

            def on_drag(event: Any) -> None:
                if state["rect"] is None:
                    return
                lx0 = state["x0"] - vscreen["left"]
                ly0 = state["y0"] - vscreen["top"]
                lx1 = event.x_root - vscreen["left"]
                ly1 = event.y_root - vscreen["top"]
                canvas.coords(state["rect"], lx0, ly0, lx1, ly1)

            def on_release(event: Any) -> None:
                x1, x2 = sorted([state["x0"], event.x_root])
                y1, y2 = sorted([state["y0"], event.y_root])
                if (x2 - x1) >= 12 and (y2 - y1) >= 12:
                    selected["region"] = CaptureRegion(
                        left=int(x1),
                        top=int(y1),
                        width=int(x2 - x1),
                        height=int(y2 - y1),
                        monitor_index=1,
                        mode="region",
                    )
                root.destroy()

            def on_escape(_event: Any) -> None:
                root.destroy()

            canvas.bind("<ButtonPress-1>", on_press)
            canvas.bind("<B1-Motion>", on_drag)
            canvas.bind("<ButtonRelease-1>", on_release)
            root.bind("<Escape>", on_escape)
            root.mainloop()

            region = selected.get("region")
            if region is not None:
                self.save_last_region(region)
                img = self.capture_region(region)
                if self._on_capture_callback is not None:
                    self._on_capture_callback(img, region, "hotkey_snip")
            return region
        except Exception as exc:
            self._hotkey_error = str(exc)
            return None

    def set_capture_callback(
        self, callback: Callable[[Any, CaptureRegion, str], None]
    ) -> None:
        self._on_capture_callback = callback

    def set_overlay_toggle_callback(
        self, callback: Optional[Callable[[], None]]
    ) -> None:
        self._on_toggle_overlay_callback = callback

    def set_capture_region_provider(
        self, provider: Optional[Callable[[], Optional[CaptureRegion]]]
    ) -> None:
        self._capture_region_provider = provider

    def set_snapshot_callback(self, callback: Optional[Callable[[], None]]) -> None:
        self._on_snapshot_callback = callback

    def set_record_callback(self, callback: Optional[Callable[[], None]]) -> None:
        self._on_record_callback = callback

    def set_performance_mode(self, mode: str) -> str:
        norm = str(mode or "balanced").strip().lower()
        if norm not in ("eco", "balanced", "fast"):
            norm = "balanced"
        with self._lock:
            self._performance_mode = norm
            if norm == "eco":
                self._auto_watch_interval = 1.2
            elif norm == "fast":
                self._auto_watch_interval = 0.55
            else:
                self._auto_watch_interval = 0.8
        return norm

    def request_settle_recheck(self, delay_sec: float = 1.15) -> None:
        """Schedule a one-shot Auto-Watch re-OCR even if screen pixels remain static (fixes dialogue settle hang)."""
        target = time.monotonic() + max(0.25, min(3.0, float(delay_sec)))
        with self._lock:
            if self._force_recheck_at <= 0.0 or target < self._force_recheck_at:
                self._force_recheck_at = target

    def report_ocr_region_count(self, count: int) -> None:
        with self._lock:
            if int(count) <= 0:
                self._consecutive_zero_regions += 1
            else:
                self._consecutive_zero_regions = 0

    def reset_change_state(self) -> None:
        """Force the next Auto-Watch frame to run OCR even if pixels look similar."""
        with self._lock:
            self._last_dhash = None
            self._last_luma_grid = None
            self._last_change_ratio = 1.0
            self._consecutive_zero_regions = 0
            self._force_recheck_at = 0.0

    def get_last_change_ratio(self) -> float:
        """Return the luminance-grid change ratio for the most recent Auto-Watch frame."""
        with self._lock:
            return float(self._last_change_ratio)

    def start_hotkeys(self) -> bool:
        """Register global Alt+Q / Alt+R / Alt+O / Alt+B / Alt+Shift+B hotkeys if a desktop display session is active."""
        if not self.has_display():
            self._hotkey_error = "Headless environment (no DISPLAY); hotkeys inactive."
            return False
        if self._hotkey_listener is not None:
            return True
        try:
            from pynput import keyboard  # type: ignore

            def _trigger_snip() -> None:
                threading.Thread(target=self.open_snip_overlay, daemon=True).start()

            def _trigger_recapture() -> None:
                threading.Thread(
                    target=self.recapture_last_region,
                    kwargs={"source": "hotkey_recapture"},
                    daemon=True,
                ).start()

            def _trigger_overlay() -> None:
                if self._on_toggle_overlay_callback is not None:
                    threading.Thread(target=self._on_toggle_overlay_callback, daemon=True).start()

            def _trigger_snapshot() -> None:
                if self._on_snapshot_callback is not None:
                    threading.Thread(target=self._on_snapshot_callback, daemon=True).start()

            def _trigger_record() -> None:
                if self._on_record_callback is not None:
                    threading.Thread(target=self._on_record_callback, daemon=True).start()

            listener = keyboard.GlobalHotKeys(
                {
                    self.snip_hotkey: _trigger_snip,
                    self.recapture_hotkey: _trigger_recapture,
                    self.overlay_hotkey: _trigger_overlay,
                    self.snapshot_hotkey: _trigger_snapshot,
                    self.record_hotkey: _trigger_record,
                }
            )
            listener.start()
            self._hotkey_listener = listener
            self._hotkey_error = None
            return True
        except Exception as exc:
            self._hotkey_error = str(exc)
            return False

    def stop_hotkeys(self) -> None:
        if self._hotkey_listener is not None:
            try:
                self._hotkey_listener.stop()
            except Exception:
                pass
            self._hotkey_listener = None

    def set_auto_watch(self, enabled: bool, interval_sec: float = 0.8) -> Dict[str, Any]:
        """Enable or disable non-focus-stealing Monitor 1 Auto-Watch polling."""
        with self._lock:
            self._auto_watch_interval = max(0.5, min(10.0, float(interval_sec)))
            if not enabled:
                self._auto_watch_enabled = False
                self._auto_watch_stop.set()
                return self.get_status()

            if not self.has_display():
                self._auto_watch_enabled = False
                return {
                    **self.get_status(),
                    "warning": (
                        "Auto-Watch requires an active desktop display for Monitor 1 screen capture. "
                        "Use Ctrl+V paste, image upload, or Try Full Screen in cloud/headless mode."
                    ),
                }

            self._auto_watch_enabled = True
            self._auto_watch_stop.clear()
            if self._auto_watch_thread is None or not self._auto_watch_thread.is_alive():
                self._auto_watch_thread = threading.Thread(
                    target=self._auto_watch_loop,
                    daemon=True,
                    name="lexilens-autowatch",
                )
                self._auto_watch_thread.start()
            return self.get_status()

    def set_auto_watch_interval(self, interval_sec: float) -> float:
        """Update Auto-Watch polling interval without toggling enabled state."""
        with self._lock:
            self._auto_watch_interval = max(0.5, min(10.0, float(interval_sec)))
            return self._auto_watch_interval

    def _auto_watch_loop(self) -> None:
        _LOG.info("Auto-Watch started (interval=%.2fs, mode=%s).", self._auto_watch_interval, self._performance_mode)
        while not self._auto_watch_stop.is_set() and self._auto_watch_enabled:
            iter_start = time.monotonic()
            try:
                provided = self._capture_region_provider() if self._capture_region_provider else None
                if isinstance(provided, dict):
                    if provided.get("skip"):
                        self._auto_watch_stop.wait(self._auto_watch_interval)
                        continue
                    region = provided.get("region")
                else:
                    region = provided
                region = region or self.load_last_region()
                if region is None:
                    _LOG.info("Auto-Watch capturing full Monitor 1 screen (no saved region).")
                    img, region = self.capture_full_monitor(monitor_index=1, source="auto_watch")
                    with self._lock:
                        self._last_luma_grid = compute_luma_grid(img)
                        self._last_change_ratio = 1.0
                        self._last_error = None
                else:
                    img = self.capture_region(region)
                    current_grid = compute_luma_grid(img)
                    now_mono = time.monotonic()
                    with self._lock:
                        prev_grid = self._last_luma_grid
                        force_due = self._force_recheck_at > 0.0 and now_mono >= self._force_recheck_at
                        if force_due:
                            self._force_recheck_at = 0.0
                    change_ratio = compute_grid_change_ratio(prev_grid, current_grid)
                    ratio_threshold = 0.008 if region.mode == "fullscreen" else 0.005
                    if prev_grid is None or change_ratio >= ratio_threshold or force_due:
                        _LOG.info(
                            "Auto-Watch detected %s (grid=%.2f%%, thr=%.2f%%, mode=%s, %dx%d).",
                            "settle re-check" if (force_due and change_ratio < ratio_threshold) else "screen change",
                            change_ratio * 100.0,
                            ratio_threshold * 100.0,
                            region.mode,
                            region.width,
                            region.height,
                        )
                        with self._lock:
                            self._last_luma_grid = current_grid
                            self._last_change_ratio = float(change_ratio)
                            self._last_error = None
                        if self._on_capture_callback is not None:
                            self._on_capture_callback(img, region, "auto_watch")
            except Exception as exc:
                self._last_error = str(exc)
                _LOG.exception("Auto-Watch capture failed: %s", exc)
            elapsed = time.monotonic() - iter_start
            with self._lock:
                base_interval = self._auto_watch_interval
                perf_mode = self._performance_mode
                backoff_cap = 2.0 if perf_mode == "eco" else (1.0 if perf_mode == "fast" else 1.5)
                if self._consecutive_zero_regions >= 3 and self._last_change_ratio < 0.25:
                    effective_interval = min(backoff_cap, max(base_interval, base_interval * 1.45))
                else:
                    effective_interval = base_interval
                recheck_at = self._force_recheck_at
            wait_sec = max(0.12, effective_interval - elapsed)
            if recheck_at > 0.0:
                until_recheck = max(0.12, recheck_at - time.monotonic())
                wait_sec = min(wait_sec, until_recheck)
            self._auto_watch_stop.wait(wait_sec)
        _LOG.info("Auto-Watch stopped.")

    def get_status(self) -> Dict[str, Any]:
        region = self.load_last_region()
        return {
            "dpi_mode": self.dpi_mode,
            "has_display": self.has_display(),
            "hotkeys_active": self._hotkey_listener is not None,
            "hotkey_snip": "Alt + Q",
            "hotkey_recapture": "Alt + R",
            "hotkey_overlay": "Alt + O",
            "hotkey_snapshot": "Alt + B",
            "hotkey_record": "Alt + Shift + B",
            "hotkey_error": self._hotkey_error,
            "auto_watch_enabled": self._auto_watch_enabled,
            "auto_watch_interval": self._auto_watch_interval,
            "performance_mode": self._performance_mode,
            "last_error": self._last_error,
            "last_region": region.to_dict() if region else None,
            "monitors": self.get_monitors(),
        }
