"""Centralized runtime & installation log utilities for LexiLens."""

from __future__ import annotations

import io
import logging
import os
import re
import sys
import zipfile
from collections import Counter
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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


def _percentile(sorted_vals: List[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(len(sorted_vals) * pct)))
    return sorted_vals[idx]


def build_diagnostics_summary(
    status_snapshot: Optional[Dict[str, Any]] = None,
    tail_lines: int = 40,
) -> str:
    """Build a compact copy-pasteable Markdown diagnostics report from local logs and app state."""
    ensure_logging_configured()
    status = status_snapshot or {}
    hud = status.get("hud") or {}
    ov = hud.get("overlay") or {}
    db = hud.get("translation_db") or {}
    win = hud.get("window_target") or {}
    learning = hud.get("learning") or {}

    version = str(status.get("version") or hud.get("version") or "unknown")
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Inspect runtime.log.1 + runtime.log (most recent history)
    log_files = [LOGS_DIR / "runtime.log.1", RUNTIME_LOG_PATH]
    all_lines: List[str] = []
    for lp in log_files:
        if lp.exists():
            try:
                all_lines.extend(lp.read_text(encoding="utf-8", errors="replace").splitlines())
            except Exception:
                pass

    ocr_ms: List[float] = []
    zero_reg = 0
    recall_hits = 0
    sessions = 0
    error_counts: Counter[str] = Counter()
    warning_counts: Counter[str] = Counter()
    last_windows = ""

    for line in all_lines:
        if "Loaded translation DB" in line or "Auto-Watch started" in line:
            sessions += 1
        if "Menu Recall hit #" in line:
            recall_hits += 1
        if "detected 0 Japanese text region(s)" in line:
            zero_reg += 1
        if "Detected " in line and "window(s)" in line:
            last_windows = line
        m_ocr = re.search(r"Processed\s+\w+\s+via\s+.*?\s+in\s+([\d.]+)ms", line)
        if m_ocr:
            try:
                ocr_ms.append(float(m_ocr.group(1)))
            except ValueError:
                pass
        if "[ERROR]" in line or "Traceback (most recent call last):" in line:
            norm = re.sub(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\s+", "", line)
            norm = re.sub(r"tmp[a-z0-9_]+\.bmp", "<TMP>.bmp", norm)[:140]
            error_counts[norm] += 1
        elif "[WARNING]" in line:
            norm = re.sub(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\s+", "", line)[:140]
            warning_counts[norm] += 1

    learning = hud.get("learning") or {}
    scene = hud.get("scene_layout") or {}
    ocr_ms.sort()
    lines_out: List[str] = [
        f"## LexiLens Diagnostics Report (`v{version}` · `{now_str}`)",
        "",
        "### Active Settings",
        f"- **Preset / Scan Mode:** `{hud.get('game_preset', 'generic')}` / `{hud.get('scan_mode', 'all')}`",
        f"- **Overlay:** enabled=`{ov.get('enabled')}`, style=`{ov.get('style')}`, placement=`{ov.get('placement')}`, opacity=`{ov.get('opacity')}`, font_scale=`{ov.get('font_scale')}`, speed=`{hud.get('auto_watch_interval', 0.8)}s`, show_speaker=`{ov.get('show_speaker')}`, db_only=`{hud.get('overlay_db_only')}`, wait_for_dialogue_settle=`{hud.get('wait_for_dialogue_settle')}`",
        f"- **Target Window:** mode=`{win.get('mode', hud.get('window_mode'))}`, status=`{win.get('status')}`, label=`{(win.get('window') or {}).get('label') or win.get('message') or 'none'}`",
        f"- **Translation DB:** `{db.get('active_db') or db.get('active_db_name') or 'none'}` ({db.get('line_count', 0)} lines, {db.get('name_count', 0)} names)",
        f"- **Learned Memory:** {db.get('learned_ocr_count', db.get('ocr_fix_count', 0))} OCR fixes · {db.get('user_override_count', 0)} overrides · {hud.get('menu_recall_count', 0)} menus · {scene.get('anchor_count', 0)} anchors · {learning.get('known_count', 0)} known",
        "",
        "### Log Metrics (latest runtime logs)",
        f"- **Lines scanned:** {len(all_lines)} · **Startup/watch markers:** {sessions}",
        f"- **OCR frames:** {len(ocr_ms)} · **Menu Recall hits:** {recall_hits} · **0-region frames:** {zero_reg}",
    ]
    if ocr_ms:
        lines_out.append(
            f"- **OCR latency:** p50=`{_percentile(ocr_ms, 0.50):.1f}ms`, p95=`{_percentile(ocr_ms, 0.95):.1f}ms`, max=`{ocr_ms[-1]:.1f}ms`"
        )
    lines_out.append(
        f"- **Errors / Tracebacks:** {sum(error_counts.values())} · **Warnings:** {sum(warning_counts.values())}"
    )

    if error_counts:
        lines_out.append("")
        lines_out.append("### Top Errors")
        for msg, cnt in error_counts.most_common(5):
            lines_out.append(f"- [{cnt}×] `{msg}`")

    if warning_counts:
        lines_out.append("")
        lines_out.append("### Top Warnings")
        for msg, cnt in warning_counts.most_common(3):
            lines_out.append(f"- [{cnt}×] `{msg}`")

    if last_windows:
        lines_out.append("")
        lines_out.append("### Last Window Snapshot")
        lines_out.append(f"`{last_windows[:260]}`")

    lines_out.append("")
    lines_out.append(f"### Last {tail_lines} Lines (`runtime.log`)")
    lines_out.append("```text")
    lines_out.append(_tail_file(RUNTIME_LOG_PATH, tail_lines=tail_lines))
    lines_out.append("```")
    return "\n".join(lines_out)


def build_diagnostics_zip(
    status_snapshot: Optional[Dict[str, Any]] = None,
) -> Tuple[bytes, str]:
    """Bundle summary.txt + install.log + runtime.log (+ .1) into a compact ZIP."""
    ensure_logging_configured()
    status = status_snapshot or {}
    hud = status.get("hud") or {}
    ver = re.sub(r"[^0-9A-Za-z._-]+", "", str(status.get("version") or hud.get("version") or "unknown"))
    ts = datetime.now().strftime("%Y%m%d-%H%M")
    filename = f"lexilens-diagnostics-v{ver}-{ts}.zip"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "summary.txt",
            build_diagnostics_summary(status_snapshot=status_snapshot, tail_lines=100).encode("utf-8"),
        )
        for name in ("install.log", "runtime.log", "runtime.log.1"):
            lp = LOGS_DIR / name
            if lp.exists():
                zf.write(lp, arcname=name)
    return buf.getvalue(), filename


def open_logs_folder() -> Tuple[bool, str]:
    """Open the local logs/ folder in Windows Explorer (safe no-op elsewhere)."""
    ensure_logging_configured()
    if sys.platform == "win32":
        try:
            os.startfile(str(LOGS_DIR))  # type: ignore[attr-defined]
            return True, f"Opened {LOGS_DIR}"
        except Exception as exc:
            return False, f"Could not open logs folder: {exc}"
    return False, "Opening local Explorer folder is only available on Windows desktop."

