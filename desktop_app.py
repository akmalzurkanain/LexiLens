"""Standalone Desktop Window Launcher for LexiLens.

Starts the local LexiLens server in the background and opens the UI inside a
standalone desktop window (Microsoft Edge / Chrome chromeless --app mode,
pywebview if available, or default browser).
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Optional

if sys.platform == "win32":
    try:
        ctypes.windll.kernel32.SetErrorMode(0x8003)
    except Exception:
        pass

import uvicorn

HOST = "127.0.0.1"
PORT = int(os.environ.get("LEXILENS_PORT", "8000"))
APP_URL = f"http://{HOST}:{PORT}"


def _wait_for_server(url: str, timeout_sec: float = 20.0) -> bool:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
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
    base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    if str(base_dir) not in sys.path:
        sys.path.insert(0, str(base_dir))

    import main as lexilens_server

    config = uvicorn.Config(
        lexilens_server.app,
        host=HOST,
        port=PORT,
        log_level="warning",
    )
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, daemon=True, name="lexilens-uvicorn")
    server_thread.start()

    _wait_for_server(APP_URL)

    # 1. Native WebView2 window if pywebview is safely available
    try:
        import webview  # type: ignore

        webview.create_window(
            "LexiLens — Monitor 2 Companion",
            APP_URL,
            width=1140,
            height=820,
            min_size=(760, 560),
        )
        webview.start()
        server.should_exit = True
        return
    except Exception:
        pass

    # 2. Signed Microsoft Edge / Chrome chromeless --app window (Smart App Control safe)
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
        proc = subprocess.Popen(
            [
                browser_bin,
                f"--app={APP_URL}",
                "--window-size=1140,820",
                f"--user-data-dir={profile_dir}",
            ]
        )
        proc.wait()
        server.should_exit = True
        return

    # 3. Default browser fallback
    webbrowser.open(APP_URL)
    try:
        while server_thread.is_alive():
            time.sleep(0.5)
    except KeyboardInterrupt:
        server.should_exit = True


if __name__ == "__main__":
    main()
