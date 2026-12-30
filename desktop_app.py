"""Standalone Desktop Window Launcher for LexiLens.

Starts the local LexiLens server in the background and keeps it running while
opening the UI inside a standalone desktop window (Microsoft Edge / Chrome
chromeless --app mode, pywebview if available, or default browser).
"""

from __future__ import annotations

import argparse
import ctypes
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Dict, Optional

if sys.platform == "win32":
    try:
        ctypes.windll.kernel32.SetErrorMode(0x8003)
    except Exception:
        pass

import uvicorn

HOST = "127.0.0.1"
DEFAULT_PORT = int(os.environ.get("LEXILENS_PORT", "8000"))
RESTART_EXIT_CODE = 42


def _find_available_port(preferred: int = DEFAULT_PORT, wait_preferred_sec: float = 0.0) -> int:
    if wait_preferred_sec > 0:
        deadline = time.time() + wait_preferred_sec
        while time.time() < deadline:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.25)
                if sock.connect_ex((HOST, preferred)) != 0:
                    return preferred
            time.sleep(0.2)
    for candidate in [preferred, *range(8001, 8015)]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.3)
            if sock.connect_ex((HOST, candidate)) != 0:
                return candidate
    return preferred


def _wait_for_server(url: str, server_thread: threading.Thread, timeout_sec: float = 30.0) -> tuple[bool, str]:
    deadline = time.time() + timeout_sec
    last_err = ""
    while time.time() < deadline:
        if not server_thread.is_alive():
            return False, last_err or "Server thread exited before becoming ready."
        try:
            with urllib.request.urlopen(f"{url}/api/status", timeout=1.5) as resp:
                if resp.status == 200:
                    return True, ""
                last_err = f"HTTP {resp.status}"
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            time.sleep(0.25)
    return False, last_err or "Timed out waiting for /api/status."


def _find_chromium_app_binary() -> Optional[str]:
    candidates = [
        shutil.which("msedge"),
        shutil.which("chrome"),
        shutil.which("google-chrome"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return str(candidate)
    return None


def _show_native_error(title: str, message: str) -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(0, str(message), str(title), 0x10)
            return
        except Exception:
            pass
    try:
        print(f"[ERROR] {title}: {message}")
    except Exception:
        pass


def _is_lexilens_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/api/status", timeout=0.6) as resp:
            if resp.status == 200:
                import json

                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                return isinstance(data, dict) and data.get("app") == "LexiLens"
    except Exception:
        return False
    return False


def _launch_chromium_window(
    browser_bin: str,
    target_url: str,
    profile_dir: Path,
) -> None:
    profile_dir.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(
        [
            browser_bin,
            f"--app={target_url}",
            "--window-size=1140,820",
            f"--user-data-dir={profile_dir}",
        ]
    )


def _spawn_detached_restart(port: int, console: bool = False) -> None:
    cmd = [sys.executable, str(Path(__file__).resolve()), "--no-browser", "--port", str(port)]
    if console:
        cmd.append("--console")
    kwargs: Dict[str, Any] = {}
    if sys.platform == "win32":
        if console:
            flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        else:
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        if flags:
            kwargs["creationflags"] = flags
    subprocess.Popen(cmd, **kwargs)


def _set_below_normal_priority() -> None:
    if sys.platform == "win32":
        try:
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            k32.GetCurrentProcess.argtypes = []
            k32.SetPriorityClass.restype = wintypes.BOOL
            k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k32.SetPriorityClass(k32.GetCurrentProcess(), 0x00004000)
        except Exception:
            pass


def main() -> None:
    # Ensure windowless pythonw.exe never crashes when stdout/stderr are None
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    is_headless = (
        Path(sys.executable).name.lower() == "pythonw.exe"
        or not getattr(sys.stdout, "isatty", lambda: False)()
    )

    parser = argparse.ArgumentParser(description="LexiLens standalone desktop launcher")
    parser.add_argument("--no-browser", action="store_true", help="Do not open a new browser window (used for in-place restart)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Preferred local server port")
    parser.add_argument("--console", action="store_true", help="Keep console output enabled")
    parser.add_argument("--no-auto-quit", action="store_true", help="Do not auto-quit when app window closes")
    args = parser.parse_args()

    if args.console:
        is_headless = False

    _set_below_normal_priority()

    base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    if str(base_dir) not in sys.path:
        sys.path.insert(0, str(base_dir))

    app_root = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent
    )
    profile_dir = app_root / "data" / "app_window_profile"

    try:
        from app_updater import APP_VERSION
    except Exception:
        APP_VERSION = "1.4.5"

    launcher_log = None
    try:
        from logger_utils import get_logger

        launcher_log = get_logger("launcher")
        launcher_log.info(
            "LexiLens v%s launcher starting (port=%d, headless=%s, console=%s, no_browser=%s, supervised=%s)",
            APP_VERSION,
            args.port,
            is_headless,
            args.console,
            args.no_browser,
            os.environ.get("LEXILENS_SUPERVISED") == "1",
        )
    except Exception:
        launcher_log = None

    # Single-instance check: if LexiLens is already serving on args.port, just open/focus the UI window
    if not args.no_browser and _is_lexilens_running(args.port):
        existing_url = f"http://{HOST}:{args.port}/?v={APP_VERSION}"
        browser_bin = _find_chromium_app_binary()
        if browser_bin:
            _launch_chromium_window(browser_bin, existing_url, profile_dir)
        else:
            webbrowser.open(existing_url)
        sys.exit(0)

    try:
        from screen_capture import enable_windows_dpi_awareness

        enable_windows_dpi_awareness()
    except Exception:
        pass

    port = _find_available_port(args.port, wait_preferred_sec=3.0 if args.no_browser else 0.0)
    app_url = f"http://{HOST}:{port}"
    launch_url = f"{app_url}/?v={APP_VERSION}"

    # Open instant local splash screen (~0.3s) BEFORE heavy imports / DB load
    splash_launched = False
    browser_bin = _find_chromium_app_binary() if not args.no_browser else None
    splash_file = app_root / "ui" / "splash.html"
    if not args.no_browser and browser_bin and splash_file.exists():
        try:
            splash_url = f"{splash_file.resolve().as_uri()}?port={port}&v={APP_VERSION}"
            _launch_chromium_window(browser_bin, splash_url, profile_dir)
            splash_launched = True
        except Exception:
            splash_launched = False

    try:
        import main as lexilens_server
    except Exception as exc:
        if launcher_log is not None:
            launcher_log.exception("Failed to import LexiLens server: %s", exc)
        detail = f"Failed to import LexiLens server:\n{exc}\n\nCheck logs\\runtime.log for details."
        _show_native_error("LexiLens Startup Error", detail)
        sys.exit(1)

    config_kwargs: Dict[str, Any] = {
        "host": HOST,
        "port": port,
        "log_level": "warning",
    }
    if is_headless:
        config_kwargs["log_config"] = None
    config = uvicorn.Config(lexilens_server.app, **config_kwargs)
    server = uvicorn.Server(config)

    lifecycle_action: Dict[str, Optional[str]] = {"mode": None}
    pywebview_win: Dict[str, Any] = {"ref": None}

    def _on_lifecycle(mode: str) -> None:
        lifecycle_action["mode"] = mode
        try:
            lexilens_server.runtime.overlay_hud.stop()
        except Exception:
            pass
        try:
            lexilens_server.runtime.capture_manager.set_auto_watch(False)
        except Exception:
            pass
        try:
            lexilens_server.runtime.capture_manager.stop_hotkeys()
        except Exception:
            pass
        server.should_exit = True
        if pywebview_win["ref"] is not None:
            try:
                pywebview_win["ref"].destroy()
            except Exception:
                pass

    lexilens_server.runtime.set_lifecycle_callback(_on_lifecycle)

    def _run_server() -> None:
        try:
            server.run()
        except Exception:
            if launcher_log is not None:
                launcher_log.exception("Uvicorn server crashed")
            else:
                traceback.print_exc()

    server_thread = threading.Thread(target=_run_server, daemon=True, name="lexilens-uvicorn")
    server_thread.start()

    ready, wait_err = _wait_for_server(app_url, server_thread)
    if not ready:
        if launcher_log is not None:
            launcher_log.error("Server failed readiness check on %s: %s", app_url, wait_err)
        _show_native_error(
            "LexiLens Startup Error",
            f"LexiLens server did not start cleanly on {app_url}.\nLast error: {wait_err}\n\nCheck logs\\runtime.log for details.",
        )
        sys.exit(1)

    if not args.no_browser and not splash_launched:
        # 1. Native WebView2 window if pywebview is safely available
        try:
            import webview  # type: ignore

            win = webview.create_window(
                f"LexiLens v{APP_VERSION} — Monitor 2 Companion",
                launch_url,
                width=1140,
                height=820,
                min_size=(760, 560),
            )
            pywebview_win["ref"] = win
            webview.start()
            if lifecycle_action["mode"] is None:
                server.should_exit = True
            server_thread.join(timeout=5.0)
            if lifecycle_action["mode"] == "restart":
                if os.environ.get("LEXILENS_SUPERVISED") == "1":
                    sys.exit(RESTART_EXIT_CODE)
                _spawn_detached_restart(port, console=args.console)
            sys.exit(0)
        except Exception:
            pywebview_win["ref"] = None

        # 2. Signed Microsoft Edge / Chrome chromeless --app window (Smart App Control safe)
        if browser_bin:
            _launch_chromium_window(browser_bin, launch_url, profile_dir)
        else:
            webbrowser.open(launch_url)

    if not is_headless:
        print("========================================================")
        print(f"  [READY] LexiLens v{APP_VERSION} Server is running at {app_url}")
        print("  Closing the LexiLens app window stops the server cleanly.")
        print("  Press Ctrl+C to stop manually.")
        print("========================================================")

    try:
        while server_thread.is_alive():
            if not args.no_auto_quit and not lexilens_server.runtime.has_active_ui_or_grace(grace_sec=6.0):
                _on_lifecycle("close")
                break
            time.sleep(0.5)
    except KeyboardInterrupt:
        server.should_exit = True
    finally:
        server_thread.join(timeout=5.0)

    if lifecycle_action["mode"] == "restart":
        if os.environ.get("LEXILENS_SUPERVISED") == "1":
            sys.exit(RESTART_EXIT_CODE)
        _spawn_detached_restart(port, console=args.console)
        sys.exit(0)
    if lifecycle_action["mode"] == "close":
        sys.exit(0)


if __name__ == "__main__":
    main()
