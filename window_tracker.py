"""Pure-Python Win32 window enumeration, Smart Auto-Detect matching, and foreground
gating for LexiLens.

Uses ONLY Python stdlib ``ctypes`` and Microsoft-signed Windows OS DLLs
(``user32.dll``, ``kernel32.dll``, optional ``dwmapi.dll``) so it stays 100%
compatible with Windows 11 Smart App Control (zero unsigned third-party binaries).
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
DWMWA_CLOAKED = 14
IGNORED_TITLES = {"LexiLens HUD Overlay", "Program Manager", "Default IME", "MSCTFIME UI"}
_LAUNCHER_PROC_RE = re.compile(r"(?:launcher|updater|patcher|installer|setup)", re.I)
_NON_GAME_TITLE_PROCS = frozenset(
    {
        # Web browsers
        "opera.exe", "opera_gx.exe", "chrome.exe", "msedge.exe", "firefox.exe",
        "brave.exe", "vivaldi.exe", "arc.exe", "waterfox.exe", "zen.exe",
        "thorium.exe", "chromium.exe", "iexplore.exe", "safari.exe",
        # Chat / social / communication
        "discord.exe", "discordptb.exe", "discordcanary.exe",
        "whatsapp.root.exe", "whatsapp.exe", "telegram.exe", "slack.exe",
        "teams.exe", "ms-teams.exe", "line.exe",
        # File managers, shells, terminals, editors, capture tools
        "explorer.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
        "windowsterminal.exe", "code.exe", "notepad.exe", "notepad++.exe",
        "obs64.exe", "obs32.exe", "steamwebhelper.exe",
    }
)


@dataclass
class WindowInfo:
    """Metadata and client-area screen coordinates of an open desktop window."""

    hwnd: int
    title: str
    process_name: str
    left: int
    top: int
    width: int
    height: int
    is_foreground: bool = False
    is_minimized: bool = False

    def display_label(self, tag: str = "") -> str:
        proc = self.process_name or "window"
        base = f"{self.title} — {proc} ({self.width}×{self.height})"
        return f"{base} [{tag}]" if tag else base

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["label"] = self.display_label()
        return data


def _read_window_info(
    hwnd: int,
    user32: Any,
    kernel32: Any,
    dwmapi: Any,
    fg_hwnd: int,
    wintypes: Any,
) -> Optional[WindowInfo]:
    if not hwnd or not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd):
        return None

    # Skip cloaked UWP/background shell windows when DWM is available
    if dwmapi is not None:
        try:
            cloaked = wintypes.DWORD(0)
            hr = dwmapi.DwmGetWindowAttribute(
                hwnd,
                DWMWA_CLOAKED,
                ctypes.byref(cloaked),
                ctypes.sizeof(cloaked),
            )
            if hr == 0 and cloaked.value != 0:
                return None
        except Exception:
            pass

    length = int(user32.GetWindowTextLengthW(hwnd))
    if length <= 0:
        return None
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    title = buf.value.strip()
    if not title or title in IGNORED_TITLES:
        return None

    is_min = bool(user32.IsIconic(hwnd))
    rc = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rc)):
        return None
    width = int(rc.right - rc.left)
    height = int(rc.bottom - rc.top)
    if not is_min and (width < 200 or height < 120):
        return None

    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    left = int(pt.x)
    top = int(pt.y)

    process_name = ""
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value:
        hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if hproc:
            try:
                pbuf = ctypes.create_unicode_buffer(1024)
                psize = wintypes.DWORD(1024)
                if kernel32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(psize)):
                    process_name = os.path.basename(pbuf.value)
            finally:
                kernel32.CloseHandle(hproc)

    return WindowInfo(
        hwnd=int(hwnd),
        title=title,
        process_name=process_name,
        left=left,
        top=top,
        width=width,
        height=height,
        is_foreground=(int(hwnd) == int(fg_hwnd)),
        is_minimized=is_min,
    )


def _setup_win32() -> Any:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        dwmapi: Any = ctypes.WinDLL("dwmapi")
        dwmapi.DwmGetWindowAttribute.argtypes = [
            wintypes.HWND, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD
        ]
        dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
    except Exception:
        dwmapi = None

    LPARAM = ctypes.c_ssize_t
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, LPARAM)

    user32.EnumWindows.argtypes = [WNDENUMPROC, LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetClientRect.restype = wintypes.BOOL
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.ClientToScreen.restype = wintypes.BOOL
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    return user32, kernel32, dwmapi, wintypes, WNDENUMPROC


def list_open_windows() -> List[WindowInfo]:
    """Enumerate visible top-level windows (returns empty list on non-Windows)."""
    if sys.platform != "win32":
        return []
    try:
        user32, kernel32, dwmapi, wintypes, WNDENUMPROC = _setup_win32()
        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        found: List[WindowInfo] = []

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            info = _read_window_info(hwnd, user32, kernel32, dwmapi, fg_hwnd, wintypes)
            if info is not None:
                found.append(info)
            return True

        cb = WNDENUMPROC(_enum_cb)
        user32.EnumWindows(cb, 0)
        found.sort(key=lambda w: (not w.is_foreground, w.is_minimized, -(w.width * w.height)))
        return found
    except Exception:
        return []


def get_window_by_hwnd(hwnd: int) -> Optional[WindowInfo]:
    """Return fresh client coordinates and focus state for a specific HWND."""
    if sys.platform != "win32" or not hwnd:
        return None
    try:
        user32, kernel32, dwmapi, wintypes, _ = _setup_win32()
        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        return _read_window_info(int(hwnd), user32, kernel32, dwmapi, fg_hwnd, wintypes)
    except Exception:
        return None


def match_preset_window(
    windows: List[WindowInfo],
    preset: Dict[str, Any],
) -> Optional[WindowInfo]:
    """Find the best open window matching a game preset's process names/patterns or title patterns."""
    if not windows or not preset:
        return None

    proc_names = {str(p).strip().lower() for p in (preset.get("process_names") or []) if p}
    proc_pats = [
        re.compile(str(p), re.I) for p in (preset.get("process_patterns") or []) if p
    ]
    title_pats = [
        re.compile(str(p), re.I) for p in (preset.get("title_patterns") or []) if p
    ]

    def _pick_best(cands: List[WindowInfo]) -> Optional[WindowInfo]:
        if not cands:
            return None
        cands.sort(key=lambda w: (not w.is_foreground, w.is_minimized, -(w.width * w.height)))
        return cands[0]

    non_launchers = [
        w
        for w in windows
        if (w.process_name or "").lower() in proc_names
        or not _LAUNCHER_PROC_RE.search(w.process_name or "")
    ]

    if proc_names:
        proc_hits = [w for w in non_launchers if (w.process_name or "").lower() in proc_names]
        best = _pick_best(proc_hits)
        if best is not None:
            return best

    if proc_pats:
        ppat_hits = [
            w for w in non_launchers if any(pat.search(w.process_name or "") for pat in proc_pats)
        ]
        best = _pick_best(ppat_hits)
        if best is not None:
            return best

    if title_pats:
        title_hits = [
            w
            for w in non_launchers
            if (w.process_name or "").lower() not in _NON_GAME_TITLE_PROCS
            and any(pat.search(w.title or "") for pat in title_pats)
        ]
        best = _pick_best(title_hits)
        if best is not None:
            return best

    return None


def match_any_preset_window(
    windows: List[WindowInfo],
    presets: Dict[str, Dict[str, Any]],
    preferred_preset_id: str = "generic",
) -> tuple[Optional[WindowInfo], Optional[str]]:
    """Try preferred preset first, then scan all other presets with window match rules."""
    if not windows or not presets:
        return None, None

    if preferred_preset_id and preferred_preset_id in presets:
        hit = match_preset_window(windows, presets[preferred_preset_id])
        if hit is not None:
            return hit, preferred_preset_id

    for pid, pdata in presets.items():
        if pid == preferred_preset_id:
            continue
        hit = match_preset_window(windows, pdata)
        if hit is not None:
            return hit, pid

    return None, None


def resolve_target_window(
    mode: str,
    preset: Dict[str, Any],
    windows: List[WindowInfo],
    manual_hwnd: Optional[int] = None,
    manual_process: str = "",
    manual_title: str = "",
    pause_on_unfocused: bool = True,
    all_presets: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Resolve the active capture target for Smart Auto-Detect, Manual, or Monitor mode."""
    norm_mode = (mode or "auto").strip().lower()
    if norm_mode == "monitor":
        return {
            "mode": "monitor",
            "status": "monitor",
            "active": True,
            "auto_detected": False,
            "matched_preset_id": None,
            "window": None,
            "label": "Entire Monitor 1",
        }

    preset_id = str(preset.get("id") or "generic")
    preset_name = str(preset.get("display_name") or preset_id)

    if norm_mode == "manual":
        chosen: Optional[WindowInfo] = None
        if manual_hwnd:
            chosen = next((w for w in windows if int(w.hwnd) == int(manual_hwnd)), None)
        if chosen is None and (manual_process or manual_title):
            mp = (manual_process or "").lower()
            mt = (manual_title or "").lower()
            cands = [
                w
                for w in windows
                if (mp and (w.process_name or "").lower() == mp)
                or (mt and mt in (w.title or "").lower())
            ]
            if cands:
                cands.sort(key=lambda w: (not w.is_foreground, w.is_minimized, -(w.width * w.height)))
                chosen = cands[0]

        if chosen is None:
            missing_name = manual_title or manual_process or "selected window"
            return {
                "mode": "manual",
                "status": "waiting",
                "active": False,
                "auto_detected": False,
                "matched_preset_id": None,
                "window": None,
                "label": f"Waiting for {missing_name}…",
            }

        focused = chosen.is_foreground and not chosen.is_minimized
        active = (not pause_on_unfocused) or focused
        return {
            "mode": "manual",
            "status": "matched" if active else "background",
            "active": active,
            "auto_detected": False,
            "matched_preset_id": None,
            "window": chosen.to_dict(),
            "label": chosen.display_label("Manual"),
        }

    # Default: Smart Auto-Detect (searches active preset first, then all known presets)
    presets_map = all_presets if all_presets else {preset_id: preset}
    matched, matched_pid = match_any_preset_window(
        windows, presets_map, preferred_preset_id=preset_id
    )
    if matched is None:
        wait_label = (
            "Waiting for supported game (e.g. Azur Promilia) — or pick a window"
            if preset_id == "generic"
            else f"Waiting for {preset_name}…"
        )
        return {
            "mode": "auto",
            "status": "waiting",
            "active": False,
            "auto_detected": False,
            "matched_preset_id": None,
            "window": None,
            "label": wait_label,
        }

    focused = matched.is_foreground and not matched.is_minimized
    active = (not pause_on_unfocused) or focused
    return {
        "mode": "auto",
        "status": "matched" if active else "background",
        "active": active,
        "auto_detected": True,
        "matched_preset_id": matched_pid,
        "window": matched.to_dict(),
        "label": matched.display_label("Auto-Detected"),
    }
