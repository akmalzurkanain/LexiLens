"""Centralized runtime & installation log utilities for LexiLens."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict

APP_ROOT = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
LOGS_DIR = APP_ROOT / "logs"
RUNTIME_LOG_PATH = LOGS_DIR / "runtime.log"
INSTALL_LOG_PATH = LOGS_DIR / "install.log"

_CONFIGURED = False


def ensure_logging_configured() -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    root_logger = logging.getLogger("lexilens")
    root_logger.setLevel(logging.INFO)
    root_logger.propagate = False

    if not root_logger.handlers:
        fmt = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        file_handler = RotatingFileHandler(
            RUNTIME_LOG_PATH,
            maxBytes=1_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(fmt)
        root_logger.addHandler(file_handler)

        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setFormatter(fmt)
        root_logger.addHandler(stream_handler)

    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    ensure_logging_configured()
    return logging.getLogger(f"lexilens.{name}")


def _tail_file(path: Path, tail_lines: int = 200) -> str:
    if not path.exists():
        return "(no log entries yet)"
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        if not lines:
            return "(empty)"
        return "\n".join(lines[-max(1, int(tail_lines)) :])
    except Exception as exc:
        return f"(failed to read log: {exc})"


def read_logs(tail_lines: int = 200) -> Dict[str, Any]:
    ensure_logging_configured()
    return {
        "logs_dir": str(LOGS_DIR),
        "install_log_path": str(INSTALL_LOG_PATH),
        "runtime_log_path": str(RUNTIME_LOG_PATH),
        "install_log": _tail_file(INSTALL_LOG_PATH, tail_lines=tail_lines),
        "runtime_log": _tail_file(RUNTIME_LOG_PATH, tail_lines=tail_lines),
    }
