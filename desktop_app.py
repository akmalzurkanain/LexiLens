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


def _wait_for_server(url: str, server_thread: threading.Thread, timeout_sec: float = 30.0) -> bool:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if not server_thread.is_alive():
            return False
        try:
            with urllib.request.urlopen(f"{url}/api/status", timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.25)
    return False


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


def main() -> None:
    parser = argparse.ArgumentParser(description="LexiLens standalone desktop launcher")
    parser.add_argument("--no-browser", action="store_true", help="Do not open a new browser window (used for in-place restart)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Preferred local server port")
    args = parser.parse_args()

    base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    if str(base_dir) not in sys.path:
        sys.path.insert(0, str(base_dir))

    try:
        from screen_capture import enable_windows_dpi_awareness

        enable_windows_dpi_awareness()
    except Exception:
        pass

    import main as lexilens_server

    port = _find_available_port(args.port, wait_preferred_sec=3.0 if args.no_browser else 0.0)
    app_url = f"http://{HOST}:{port}"

    config = uvicorn.Config(
        lexilens_server.app,
        host=HOST,
        port=port,
        log_level="warning",
    )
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
            traceback.print_exc()

    server_thread = threading.Thread(target=_run_server, daemon=True, name="lexilens-uvicorn")
    server_thread.start()

    if not _wait_for_server(app_url, server_thread):
        print(f"[ERROR] LexiLens server did not start cleanly on {app_url}.")
        sys.exit(1)

    try:
        from app_updater import APP_VERSION
    except Exception:
        APP_VERSION = "1.3.2"

    launch_url = f"{app_url}/?v={APP_VERSION}"

    if not args.no_browser:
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
                subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--no-browser", "--port", str(port)])
            sys.exit(0)
        except Exception:
            pywebview_win["ref"] = None

        # 2. Signed Microsoft Edge / Chrome chromeless --app window (Smart App Control safe)
        # Note: On Windows 11, msedge.exe delegates to the existing browser broker and exits
        # immediately, so we MUST keep the server alive in the main loop after launching!
        browser_bin = _find_chromium_app_binary()
        if browser_bin:
            profile_dir = (
                Path(
                    Path(sys.executable).resolve().parent
                    if getattr(sys, "frozen", False)
                    else Path(__file__).resolve().parent
                )
                / "data"
                / "app_window_profile"
            )
            profile_dir.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(
                [
                    browser_bin,
                    f"--app={launch_url}",
                    "--window-size=1140,820",
                    f"--user-data-dir={profile_dir}",
                ]
            )
        else:
            webbrowser.open(launch_url)

    print("========================================================")
    print(f"  [READY] LexiLens v{APP_VERSION} Server is running at {app_url}")
    print("  Keep this console window open (you can minimize it)")
    print("  while using LexiLens. Press Ctrl+C or close when done.")
    print("========================================================")

    try:
        while server_thread.is_alive():
            time.sleep(0.5)
    except KeyboardInterrupt:
        server.should_exit = True
    finally:
        server_thread.join(timeout=5.0)

    if lifecycle_action["mode"] == "restart":
        if os.environ.get("LEXILENS_SUPERVISED") == "1":
            sys.exit(RESTART_EXIT_CODE)
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--no-browser", "--port", str(port)])
        sys.exit(0)
    if lifecycle_action["mode"] == "close":
        sys.exit(0)


if __name__ == "__main__":
    main()
