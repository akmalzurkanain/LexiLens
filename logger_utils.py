"""Centralized runtime & installation log utilities for LexiLens."""

from __future__ import annotations

import io
import json
import logging
import os
import re
import sys
import threading
import time
import zipfile
from collections import Counter, deque
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

APP_ROOT = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
LOGS_DIR = APP_ROOT / "logs"
RUNTIME_LOG_PATH = LOGS_DIR / "runtime.log"
INSTALL_LOG_PATH = LOGS_DIR / "install.log"

_CONFIGURED = False
_LIVE_LOG_LOCK = threading.RLock()
_LIVE_LOG_LISTENER: Optional[Callable[[Dict[str, Any]], None]] = None


class LiveLogBufferHandler(logging.Handler):
    """Bounded in-memory log ring buffer powering the opt-in in-app Live Console."""

    def __init__(self, maxlen: int = 400) -> None:
        super().__init__()
        self._lock = threading.RLock()
        self._entries: "deque[Dict[str, Any]]" = deque(maxlen=max(50, int(maxlen)))
        self._seq = 0

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
            if record.exc_info:
                try:
                    msg = f"{msg}\n{self.formatter.formatException(record.exc_info) if self.formatter else ''}".rstrip()
                except Exception:
                    pass
            ts = datetime.fromtimestamp(record.created).strftime("%H:%M:%S")
            with self._lock:
                self._seq += 1
                entry = {
                    "seq": self._seq,
                    "ts": ts,
                    "level": "WARN" if record.levelname == "WARNING" else record.levelname,
                    "logger": record.name,
                    "message": msg,
                }
                self._entries.append(entry)
            listener = _LIVE_LOG_LISTENER
            if listener is not None:
                try:
                    listener(entry)
                except Exception:
                    pass
        except Exception:
            pass

    def get_entries(self, limit: int = 200) -> List[Dict[str, Any]]:
        lim = max(1, min(400, int(limit)))
        with self._lock:
            if len(self._entries) <= lim:
                return list(self._entries)
            return list(self._entries)[-lim:]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_LIVE_BUFFER_HANDLER = LiveLogBufferHandler(maxlen=400)


def register_live_log_listener(callback: Optional[Callable[[Dict[str, Any]], None]]) -> None:
    """Register a callback invoked for each log entry (used by opt-in WS Live Console)."""
    global _LIVE_LOG_LISTENER
    with _LIVE_LOG_LOCK:
        _LIVE_LOG_LISTENER = callback


def get_live_log_entries(limit: int = 200) -> List[Dict[str, Any]]:
    """Return the most recent in-memory log entries for the Live Console."""
    return _LIVE_BUFFER_HANDLER.get_entries(limit=limit)


def clear_live_log_entries() -> None:
    _LIVE_BUFFER_HANDLER.clear()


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

        if sys.stdout is not None:
            stream_handler = logging.StreamHandler(sys.stdout)
            stream_handler.setFormatter(fmt)
            root_logger.addHandler(stream_handler)

        _LIVE_BUFFER_HANDLER.setFormatter(fmt)
        root_logger.addHandler(_LIVE_BUFFER_HANDLER)

        uv_err_logger = logging.getLogger("uvicorn.error")
        if file_handler not in uv_err_logger.handlers:
            uv_err_logger.addHandler(file_handler)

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


_UID_SCRUB_RE = re.compile(r"(?:UID|Uの|UUID)\s*[:：=]?\s*[0-9A-Za-z\-]{6,}", re.I)
_RFC_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_LONG_UID_DIGITS_RE = re.compile(r"(?<!\d)\d{9,14}(?!\d)")
_WIN_USER_PATH_RE = re.compile(
    r"([A-Za-z]:)(\\\\|\\|/)Users\2(?!(?:Public|Default(?:\s+User)?|All\s+Users|\[USER\]|\[PLAYER\])(?:\2|$))([^\\/'\"\s<>|?*:]+)",
    re.I,
)
_POSIX_USER_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])(/(?:home|Users))/(?!(?:Public|Shared|\[USER\]|\[PLAYER\])(?:/|$))([^/\\'\"\s<>|?*:]+)"
)
_CHAT_BROWSER_TITLE_RE = re.compile(
    r"\b(Discord|WhatsApp[\w.]*|Telegram|Slack|Signal|Teams|msedge|chrome|firefox|brave|opera)\.exe\('[^']*'",
    re.I,
)


def redact_sensitive_text(
    text: str,
    player_name: str = "",
    redact_uid: bool = True,
    redact_player: bool = True,
    redact_paths: bool = True,
) -> str:
    """Scrub in-game UID/UUID numbers, bare RFC-4122 UUIDs, player name, and OS user paths."""
    out = str(text or "")
    if not out:
        return out
    clean_player = (player_name or "").strip()
    if redact_player and len(clean_player) >= 2:
        out = re.sub(re.escape(clean_player), "[PLAYER]", out, flags=re.I)
    if redact_uid:
        out = _UID_SCRUB_RE.sub("UID:[REDACTED]", out)
        out = _RFC_UUID_RE.sub("[UUID]", out)
        out = _LONG_UID_DIGITS_RE.sub("[UID]", out)
    if redact_paths and (redact_uid or redact_player):
        out = _WIN_USER_PATH_RE.sub(r"\1\2Users\2[USER]", out)
        out = _POSIX_USER_PATH_RE.sub(r"\1/[USER]", out)
        out = _CHAT_BROWSER_TITLE_RE.sub(r"\1.exe('[REDACTED]'", out)
    return out


def _redact_obj(
    obj: Any,
    player_name: str = "",
    redact_uid: bool = True,
    redact_player: bool = True,
) -> Any:
    if isinstance(obj, str):
        return redact_sensitive_text(obj, player_name=player_name, redact_uid=redact_uid, redact_player=redact_player)
    if isinstance(obj, list):
        return [_redact_obj(v, player_name=player_name, redact_uid=redact_uid, redact_player=redact_player) for v in obj]
    if isinstance(obj, dict):
        return {
            k: _redact_obj(v, player_name=player_name, redact_uid=redact_uid, redact_player=redact_player)
            for k, v in obj.items()
        }
    return obj


def _fill_rect_rgb(
    buf: bytearray,
    width: int,
    height: int,
    x: int,
    y: int,
    w: int,
    h: int,
    color: Tuple[int, int, int] = (8, 10, 14),
) -> None:
    if width <= 0 or height <= 0 or w <= 0 or h <= 0:
        return
    x1 = max(0, min(width, int(x)))
    y1 = max(0, min(height, int(y)))
    x2 = max(x1, min(width, int(x + w)))
    y2 = max(y1, min(height, int(y + h)))
    span = x2 - x1
    if span <= 0 or y2 <= y1:
        return
    row_bytes = width * 3
    fill_row = bytes(color) * span
    for py in range(y1, y2):
        start = py * row_bytes + x1 * 3
        buf[start : start + span * 3] = fill_row


def build_diagnostics_summary(
    status_snapshot: Optional[Dict[str, Any]] = None,
    tail_lines: int = 40,
    redact_uid: bool = True,
    redact_player: bool = True,
    player_name: str = "",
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
        *([
            f"- **Resources:** CPU=`{res.get('cpu_percent', 0.0):.1f}%` (peak `{res.get('peak_cpu_percent', 0.0):.1f}%`) · RAM=`{res.get('ram_mb', 0.0):.1f} MB` (peak `{res.get('peak_ram_mb', 0.0):.1f} MB`) · mode=`{hud.get('performance_mode', 'balanced')}`"
        ] if (res := (status.get("resources") or {})) else []),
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
    report = "\n".join(lines_out)
    return redact_sensitive_text(
        report,
        player_name=player_name,
        redact_uid=redact_uid,
        redact_player=redact_player,
    )


def build_diagnostics_zip(
    status_snapshot: Optional[Dict[str, Any]] = None,
    redact_uid: bool = True,
    redact_player: bool = True,
    player_name: str = "",
) -> Tuple[bytes, str]:
    """Bundle summary.txt + install.log + runtime.log (+ .1) into a compact redacted ZIP."""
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
            build_diagnostics_summary(
                status_snapshot=status_snapshot,
                tail_lines=100,
                redact_uid=redact_uid,
                redact_player=redact_player,
                player_name=player_name,
            ).encode("utf-8"),
        )
        for name in ("install.log", "runtime.log", "runtime.log.1"):
            lp = LOGS_DIR / name
            if lp.exists():
                raw = lp.read_text(encoding="utf-8", errors="replace")
                scrubbed = redact_sensitive_text(
                    raw,
                    player_name=player_name,
                    redact_uid=redact_uid,
                    redact_player=redact_player,
                )
                zf.writestr(name, scrubbed.encode("utf-8"))
    return buf.getvalue(), filename


def _draw_rect_border_rgb(
    buf: bytearray,
    width: int,
    height: int,
    x: int,
    y: int,
    w: int,
    h: int,
    color: Tuple[int, int, int],
    thickness: int = 2,
) -> None:
    if width <= 0 or height <= 0 or w <= 0 or h <= 0:
        return
    r, g, b = color
    x1 = max(0, min(width - 1, int(x)))
    y1 = max(0, min(height - 1, int(y)))
    x2 = max(x1, min(width - 1, int(x + w - 1)))
    y2 = max(y1, min(height - 1, int(y + h - 1)))
    row_bytes = width * 3
    t = max(1, int(thickness))
    span_w = x2 - x1 + 1
    top_slice = bytes((r, g, b)) * span_w

    for dy in range(t):
        for py in (y1 + dy, y2 - dy):
            if 0 <= py < height:
                start = py * row_bytes + x1 * 3
                buf[start : start + span_w * 3] = top_slice
    for py in range(y1, y2 + 1):
        base = py * row_bytes
        for dx in range(t):
            for px in (x1 + dx, x2 - dx):
                if 0 <= px < width:
                    idx = base + px * 3
                    buf[idx] = r
                    buf[idx + 1] = g
                    buf[idx + 2] = b


def _extract_rect_xywh(
    item: Dict[str, Any],
    img_w: int,
    img_h: int,
    overlay_rect: Optional[Dict[str, Any]] = None,
    is_overlay_cover: bool = False,
) -> Optional[Tuple[int, int, int, int]]:
    if not isinstance(item, dict):
        return None
    if is_overlay_cover:
        mon_w = float((overlay_rect or {}).get("width") or img_w or 1)
        mon_h = float((overlay_rect or {}).get("height") or img_h or 1)
        if {"x", "y", "w", "h"}.issubset(item.keys()):
            sx = img_w / max(1.0, mon_w)
            sy = img_h / max(1.0, mon_h)
            return (
                int(round(float(item["x"]) * sx)),
                int(round(float(item["y"]) * sy)),
                int(round(float(item["w"]) * sx)),
                int(round(float(item["h"]) * sy)),
            )
        return None
    nb = item.get("norm_box")
    if isinstance(nb, dict) and {"x", "y", "w", "h"}.issubset(nb.keys()):
        return (
            int(round(float(nb["x"]) * img_w)),
            int(round(float(nb["y"]) * img_h)),
            int(round(float(nb["w"]) * img_w)),
            int(round(float(nb["h"]) * img_h)),
        )
    box = item.get("box")
    if isinstance(box, (list, tuple)) and len(box) >= 4:
        return (int(round(float(box[0]))), int(round(float(box[1]))), int(round(float(box[2]))), int(round(float(box[3]))))
    return None


def draw_debug_boxes_png(
    image: Any,
    raw_regions: Optional[List[Dict[str, Any]]] = None,
    overlay_covers: Optional[List[Dict[str, Any]]] = None,
    overlay_rect: Optional[Dict[str, Any]] = None,
    max_size: Tuple[int, int] = (1280, 720),
    redact_uid: bool = True,
    redact_player: bool = True,
    player_name: str = "",
    compact: bool = False,
) -> bytes:
    """Draw OCR (green), dialogue cover (cyan), HUD cover (amber) boxes and mask UID/player zones."""
    from ocr_engine import SimpleRGBImage

    if image is None:
        return b""

    if isinstance(image, SimpleRGBImage):
        work = image.copy()
    elif hasattr(image, "convert") and hasattr(image, "tobytes") and hasattr(image, "size"):
        rgb_im = image.convert("RGB")
        work = SimpleRGBImage(tuple(rgb_im.size), rgb_im.tobytes())
    else:
        return b""

    orig_w, orig_h = work.size
    if orig_w <= 0 or orig_h <= 0 or not work.rgb_bytes:
        return b""

    work.thumbnail(max_size)
    w, h = work.size
    if w <= 0 or h <= 0 or not work.rgb_bytes:
        return b""

    sx = w / max(1.0, float(orig_w))
    sy = h / max(1.0, float(orig_h))
    buf = bytearray(work.rgb_bytes)

    # Green = raw WinRT OCR boxes
    for reg in raw_regions or []:
        rect = _extract_rect_xywh(reg, w, h)
        if rect is None:
            continue
        if isinstance(reg.get("norm_box"), dict):
            rx, ry, rw, rh = rect
        else:
            rx, ry, rw, rh = (
                int(round(rect[0] * sx)),
                int(round(rect[1] * sy)),
                int(round(rect[2] * sx)),
                int(round(rect[3] * sy)),
            )
        _draw_rect_border_rgb(buf, w, h, rx, ry, rw, rh, (34, 197, 94), thickness=2)

    # Cyan = dialogue covers, Amber = HUD covers
    for cov in overlay_covers or []:
        rect = _extract_rect_xywh(cov, w, h, overlay_rect=overlay_rect, is_overlay_cover=True)
        if rect is None:
            continue
        color = (56, 189, 248) if str(cov.get("kind") or "") == "dialogue" else (250, 204, 21)
        _draw_rect_border_rgb(buf, w, h, rect[0], rect[1], rect[2], rect[3], color, thickness=2)

    # Privacy auto-redaction: blackout bottom-corner UID watermarks & matching OCR boxes
    clean_player = (player_name or "").strip().lower()
    if redact_uid:
        corner_y = int(h * 0.945)
        corner_h = max(1, h - corner_y)
        corner_w = max(1, int(w * 0.24))
        _fill_rect_rgb(buf, w, h, 0, corner_y, corner_w, corner_h)
        _fill_rect_rgb(buf, w, h, w - corner_w, corner_y, corner_w, corner_h)

    if redact_uid or (redact_player and len(clean_player) >= 2):
        for reg in raw_regions or []:
            r_txt = str(reg.get("text") or "")
            should_mask = (
                (redact_uid and bool(_UID_SCRUB_RE.search(r_txt) or _RFC_UUID_RE.search(r_txt) or _LONG_UID_DIGITS_RE.search(r_txt)))
                or (redact_player and len(clean_player) >= 2 and clean_player in r_txt.lower())
            )
            if not should_mask:
                continue
            rect = _extract_rect_xywh(reg, w, h)
            if rect is None:
                continue
            if isinstance(reg.get("norm_box"), dict):
                rx, ry, rw, rh = rect
            else:
                rx, ry, rw, rh = (
                    int(round(rect[0] * sx)),
                    int(round(rect[1] * sy)),
                    int(round(rect[2] * sx)),
                    int(round(rect[3] * sy)),
                )
            _fill_rect_rgb(buf, w, h, rx - 2, ry - 2, rw + 4, rh + 4)

    annotated = SimpleRGBImage((w, h), bytes(buf))
    return annotated.to_compact_png_bytes() if compact else annotated.to_png_bytes()


def _trim_blocks_for_snapshot(blocks: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    trimmed: List[Dict[str, Any]] = []
    for blk in blocks or []:
        if not isinstance(blk, dict):
            continue
        trimmed.append(
            {
                "kind": blk.get("kind"),
                "align": blk.get("align"),
                "sentence": blk.get("sentence"),
                "sentence_translation": blk.get("sentence_translation"),
                "display_translation": blk.get("display_translation"),
                "translation_source": blk.get("translation_source"),
                "box": blk.get("box"),
                "norm_box": blk.get("norm_box"),
            }
        )
    return trimmed


def build_debug_snapshot_zip(
    status_snapshot: Optional[Dict[str, Any]] = None,
    debug_frame: Optional[Dict[str, Any]] = None,
    redact_uid: bool = True,
    redact_player: bool = True,
    player_name: str = "",
) -> Tuple[bytes, str]:
    """Bundle annotated frame PNG, redacted frame_debug.json, summary.txt, and logs into a ZIP."""
    import json

    ensure_logging_configured()
    status = status_snapshot or {}
    hud = status.get("hud") or {}
    frame = debug_frame or {}
    ver = re.sub(r"[^0-9A-Za-z._-]+", "", str(status.get("version") or hud.get("version") or "unknown"))
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    filename = f"lexilens-snapshot-v{ver}-{ts}.zip"

    ov = hud.get("overlay") or {}
    frame_debug = {
        "captured_at": frame.get("timestamp"),
        "version": ver,
        "privacy": {
            "uid_redacted": bool(redact_uid),
            "player_redacted": bool(redact_player),
        },
        "legend": {
            "green": "raw_regions (WinRT OCR)",
            "cyan": "dialogue overlay_covers",
            "amber": "hud overlay_covers",
        },
        "active_settings": {
            "game_preset": hud.get("game_preset"),
            "scan_mode": hud.get("scan_mode"),
            "auto_watch_interval": hud.get("auto_watch_interval"),
            "overlay_db_only": hud.get("overlay_db_only"),
            "wait_for_dialogue_settle": hud.get("wait_for_dialogue_settle"),
            "overlay": ov,
        },
        "overlay_rect": frame.get("overlay_rect"),
        "resources": status.get("resources"),
        "raw_regions": frame.get("raw_regions") or [],
        "regions": frame.get("regions") or [],
        "blocks": _trim_blocks_for_snapshot(frame.get("blocks")),
        "overlay_covers": frame.get("overlay_covers") or [],
    }
    frame_debug = _redact_obj(
        frame_debug,
        player_name=player_name,
        redact_uid=redact_uid,
        redact_player=redact_player,
    )

    png_bytes = draw_debug_boxes_png(
        image=frame.get("image"),
        raw_regions=frame.get("raw_regions"),
        overlay_covers=frame.get("overlay_covers"),
        overlay_rect=frame.get("overlay_rect"),
        redact_uid=redact_uid,
        redact_player=redact_player,
        player_name=player_name,
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if png_bytes:
            zf.writestr("snapshot_annotated.png", png_bytes)
        zf.writestr("frame_debug.json", json.dumps(frame_debug, ensure_ascii=False, indent=2).encode("utf-8"))
        zf.writestr(
            "summary.txt",
            build_diagnostics_summary(
                status_snapshot=status_snapshot,
                tail_lines=100,
                redact_uid=redact_uid,
                redact_player=redact_player,
                player_name=player_name,
            ).encode("utf-8"),
        )
        for name in ("install.log", "runtime.log"):
            lp = LOGS_DIR / name
            if lp.exists():
                raw = lp.read_text(encoding="utf-8", errors="replace")
                scrubbed = redact_sensitive_text(
                    raw,
                    player_name=player_name,
                    redact_uid=redact_uid,
                    redact_player=redact_player,
                )
                zf.writestr(name, scrubbed.encode("utf-8"))
    return buf.getvalue(), filename


def save_debug_snapshot_to_logs(
    status_snapshot: Optional[Dict[str, Any]] = None,
    debug_frame: Optional[Dict[str, Any]] = None,
    redact_uid: bool = True,
    redact_player: bool = True,
    player_name: str = "",
) -> Tuple[Path, str]:
    """Build and write a redacted Bug Snapshot ZIP directly into LOGS_DIR."""
    zip_bytes, filename = build_debug_snapshot_zip(
        status_snapshot=status_snapshot,
        debug_frame=debug_frame,
        redact_uid=redact_uid,
        redact_player=redact_player,
        player_name=player_name,
    )
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = LOGS_DIR / filename
    out_path.write_bytes(zip_bytes)
    return out_path, filename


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


# ---------------------------------------------------------------------------
# Pure-Python / Microsoft-Signed Win32 CPU & RAM Monitor (zero psutil .pyd)
# ---------------------------------------------------------------------------


def _read_win32_pid_stats(pid: int) -> Tuple[float, int]:
    """Return (cpu_seconds, working_set_bytes) for a Windows PID via kernel32/psapi."""
    try:
        import ctypes
        from ctypes import wintypes

        class _FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.GetCurrentProcess.argtypes = []
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.GetProcessTimes.restype = wintypes.BOOL
        kernel32.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

        get_mem_info = None
        try:
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
            get_mem_info = psapi.GetProcessMemoryInfo
        except Exception:
            if hasattr(kernel32, "K32GetProcessMemoryInfo"):
                kernel32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
                kernel32.K32GetProcessMemoryInfo.argtypes = [
                    wintypes.HANDLE,
                    ctypes.c_void_p,
                    wintypes.DWORD,
                ]
                get_mem_info = kernel32.K32GetProcessMemoryInfo

        own = pid == os.getpid()
        if own:
            handle = kernel32.GetCurrentProcess()
        else:
            # PROCESS_QUERY_LIMITED_INFORMATION works reliably on Windows 11
            handle = kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                handle = kernel32.OpenProcess(0x0400 | 0x0010, False, int(pid))
        if not handle:
            return 0.0, 0
        try:
            ct, et, kt, ut = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
            cpu_sec = 0.0
            if kernel32.GetProcessTimes(
                handle, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)
            ):
                k_100ns = (kt.dwHighDateTime << 32) | kt.dwLowDateTime
                u_100ns = (ut.dwHighDateTime << 32) | ut.dwLowDateTime
                cpu_sec = (k_100ns + u_100ns) / 10_000_000.0
            mem_bytes = 0
            if get_mem_info is not None:
                pmc = _PROCESS_MEMORY_COUNTERS()
                pmc.cb = ctypes.sizeof(pmc)
                if get_mem_info(handle, ctypes.byref(pmc), pmc.cb):
                    mem_bytes = int(pmc.WorkingSetSize)
            return cpu_sec, mem_bytes
        finally:
            if not own:
                try:
                    kernel32.CloseHandle(handle)
                except Exception:
                    pass
    except Exception:
        return 0.0, 0


def _read_posix_self_stats() -> Tuple[float, int]:
    """Return (cpu_seconds, rss_bytes) on Linux/macOS without external packages."""
    cpu_sec = 0.0
    try:
        t = os.times()
        cpu_sec = float(t.user + t.system + t.children_user + t.children_system)
    except Exception:
        pass
    rss_bytes = 0
    try:
        statm = Path("/proc/self/statm")
        if statm.exists():
            pages = int(statm.read_text(encoding="utf-8").split()[1])
            page_sz = int(os.sysconf("SC_PAGE_SIZE"))
            rss_bytes = pages * page_sz
    except Exception:
        try:
            import resource

            rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            rss_bytes = int(rss_kb) * (1 if sys.platform == "darwin" else 1024)
        except Exception:
            pass
    return cpu_sec, rss_bytes


class ProcessResourceMonitor:
    """Lightweight Task-Manager-style CPU% and RAM MB monitor (Python + WinRT worker)."""

    def __init__(self, min_interval_sec: float = 1.5) -> None:
        self.min_interval_sec = float(min_interval_sec)
        self._lock = threading.RLock()
        self._cpu_count = max(1, int(os.cpu_count() or 1))
        self._last_wall: float = 0.0
        self._last_cpu_by_pid: Dict[int, float] = {}
        self._peak_cpu: float = 0.0
        self._peak_ram_mb: float = 0.0
        self._cached: Dict[str, Any] = {
            "cpu_percent": 0.0,
            "ram_mb": 0.0,
            "peak_cpu_percent": 0.0,
            "peak_ram_mb": 0.0,
            "cpu_count": self._cpu_count,
            "tracked_pids": 1,
        }

    def sample(self, extra_pids: Optional[List[int]] = None, force: bool = False) -> Dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            if not force and self._last_wall > 0.0 and (now - self._last_wall) < self.min_interval_sec:
                return dict(self._cached)

            pids = [os.getpid()]
            for ep in extra_pids or []:
                try:
                    eip = int(ep)
                    if eip > 0 and eip not in pids:
                        pids.append(eip)
                except Exception:
                    pass

            cur_cpu_map: Dict[int, float] = {}
            total_ram = 0
            if sys.platform == "win32":
                for pid in pids:
                    c_sec, m_bytes = _read_win32_pid_stats(pid)
                    cur_cpu_map[pid] = c_sec
                    total_ram += m_bytes
            else:
                c_sec, m_bytes = _read_posix_self_stats()
                cur_cpu_map[os.getpid()] = c_sec
                total_ram = m_bytes

            cpu_pct = 0.0
            if self._last_wall > 0.0:
                dt = max(0.05, now - self._last_wall)
                delta_cpu = 0.0
                for pid, c_sec in cur_cpu_map.items():
                    prev = self._last_cpu_by_pid.get(pid)
                    if prev is not None and c_sec >= prev:
                        delta_cpu += c_sec - prev
                cpu_pct = max(0.0, min(100.0, (delta_cpu / (dt * self._cpu_count)) * 100.0))

            ram_mb = round(total_ram / (1024.0 * 1024.0), 1)
            cpu_pct_r = round(cpu_pct, 1)
            if cpu_pct_r > self._peak_cpu:
                self._peak_cpu = cpu_pct_r
            if ram_mb > self._peak_ram_mb:
                self._peak_ram_mb = ram_mb

            self._last_wall = now
            self._last_cpu_by_pid = cur_cpu_map
            self._cached = {
                "cpu_percent": cpu_pct_r,
                "ram_mb": ram_mb,
                "peak_cpu_percent": self._peak_cpu,
                "peak_ram_mb": self._peak_ram_mb,
                "cpu_count": self._cpu_count,
                "tracked_pids": len(cur_cpu_map),
            }
            return dict(self._cached)


# ---------------------------------------------------------------------------
# Lightweight Session Flight Recorder (timeline.jsonl + 2x downscaled frames)
# ---------------------------------------------------------------------------


def _downscale_image_2x(image: Any) -> Tuple[Any, float]:
    """Return a ~2x downscaled image copy (fast stride-2 for SimpleRGBImage) and scale factor."""
    if image is None:
        return None, 1.0
    try:
        w, h = getattr(image, "size", (0, 0))
        if w <= 0 or h <= 0 or w <= 1024:
            return image, 1.0
        rgb = getattr(image, "rgb_bytes", None)
        if rgb and len(rgb) >= w * h * 3:
            from ocr_engine import SimpleRGBImage

            nw = max(1, w // 2)
            nh = max(1, h // 2)
            stride_src = w * 3
            out = bytearray(nw * nh * 3)
            out_row_bytes = nw * 3
            for r in range(nh):
                src_row = (r * 2) * stride_src
                src_end = src_row + nw * 6
                dst_row = r * out_row_bytes
                row_slice = rgb[src_row:src_end]
                out[dst_row : dst_row + out_row_bytes : 3] = row_slice[0::6]
                out[dst_row + 1 : dst_row + out_row_bytes : 3] = row_slice[1::6]
                out[dst_row + 2 : dst_row + out_row_bytes : 3] = row_slice[2::6]
            return SimpleRGBImage(size=(nw, nh), rgb_bytes=bytes(out)), (nw / float(w))
        if hasattr(image, "resize"):
            nw = max(1, w // 2)
            nh = max(1, h // 2)
            return image.resize((nw, nh)), (nw / float(w))
    except Exception:
        pass
    return image, 1.0


def _scale_boxes_list(items: Optional[List[Dict[str, Any]]], scale: float) -> List[Dict[str, Any]]:
    if not items or abs(scale - 1.0) < 0.01:
        return list(items or [])
    out: List[Dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        copy_it = dict(it)
        if isinstance(it.get("box"), list) and len(it["box"]) >= 4:
            copy_it["box"] = [int(round(float(v) * scale)) for v in it["box"][:4]]
        if {"x", "y", "w", "h"}.issubset(it.keys()):
            copy_it["x"] = int(round(float(it["x"]) * scale))
            copy_it["y"] = int(round(float(it["y"]) * scale))
            copy_it["w"] = max(1, int(round(float(it["w"]) * scale)))
            copy_it["h"] = max(1, int(round(float(it["h"]) * scale)))
        out.append(copy_it)
    return out


class SessionRecorder:
    """In-memory Flight Recorder capturing timeline events + smart downscaled keyframes."""

    def __init__(
        self,
        max_keyframes: int = 30,
        max_duration_sec: float = 300.0,
        min_keyframe_interval_sec: float = 2.0,
        max_events: int = 600,
    ) -> None:
        self.max_keyframes = max(1, int(max_keyframes))
        self.max_duration_sec = max(10.0, float(max_duration_sec))
        self.min_keyframe_interval_sec = max(0.5, float(min_keyframe_interval_sec))
        self.max_events = max(50, int(max_events))
        self._lock = threading.RLock()
        self._recording = False
        self._started_at: float = 0.0
        self._last_kf_ts: float = 0.0
        self._last_kf_sig: str = ""
        self._effective_kf_interval: float = self.min_keyframe_interval_sec
        self._events: List[Dict[str, Any]] = []
        self._keyframes: List[Dict[str, Any]] = []
        self._last_saved_filename: str = ""

    def start(self) -> Dict[str, Any]:
        with self._lock:
            self._recording = True
            self._started_at = time.monotonic()
            self._last_kf_ts = 0.0
            self._last_kf_sig = ""
            self._effective_kf_interval = self.min_keyframe_interval_sec
            self._events.clear()
            self._keyframes.clear()
            return self.get_status()

    def is_recording(self) -> bool:
        with self._lock:
            return self._recording

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            elapsed = (time.monotonic() - self._started_at) if self._recording else 0.0
            return {
                "recording": self._recording,
                "elapsed_sec": round(max(0.0, elapsed), 1),
                "events_count": len(self._events),
                "keyframes_count": len(self._keyframes),
                "max_keyframes": self.max_keyframes,
                "max_duration_sec": int(self.max_duration_sec),
                "last_saved_filename": self._last_saved_filename,
            }

    def record_event(
        self,
        *,
        image: Any = None,
        source: str = "auto_watch",
        raw_regions: Optional[List[Dict[str, Any]]] = None,
        regions: Optional[List[Dict[str, Any]]] = None,
        overlay_covers: Optional[List[Dict[str, Any]]] = None,
        overlay_rect: Optional[Dict[str, Any]] = None,
        ocr_ms: float = 0.0,
        sticky_kept: int = 0,
        menu_recall_hit: bool = False,
        dialogue_settling: bool = False,
        resource_stats: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Record one timeline event and optionally store a 2x downscaled keyframe.

        Returns True when auto-stop duration was reached (caller should save/stop).
        """
        now = time.monotonic()
        with self._lock:
            if not self._recording:
                return False
            elapsed = round(max(0.0, now - self._started_at), 2)
            raw_list = list(raw_regions or [])
            reg_list = list(regions or [])
            cov_list = list(overlay_covers or [])
            event = {
                "t": elapsed,
                "wall": round(time.time(), 2),
                "source": source,
                "ocr_ms": round(float(ocr_ms), 2),
                "raw_count": len(raw_list),
                "region_count": len(reg_list),
                "cover_count": len(cov_list),
                "sticky_kept": int(sticky_kept),
                "menu_recall_hit": bool(menu_recall_hit),
                "dialogue_settling": bool(dialogue_settling),
                "resources": dict(resource_stats or {}),
                "raw_texts": [str(r.get("text") or "")[:64] for r in raw_list[:20]],
                "covers": [
                    {
                        "x": c.get("x"),
                        "y": c.get("y"),
                        "w": c.get("w"),
                        "h": c.get("h"),
                        "kind": c.get("kind"),
                        "text": str(c.get("text") or "")[:80],
                        "source_jp": str(c.get("source_jp") or "")[:64],
                    }
                    for c in cov_list[:20]
                ],
            }
            event_idx = -1
            if len(self._events) < self.max_events:
                event_idx = len(self._events)
                self._events.append(event)

            sig = "|".join(
                f"{c.get('kind')}:{str(c.get('text') or '')[:24]}" for c in cov_list
            ) + "#" + str(len(raw_list))
            should_capture_kf = (
                image is not None
                and (not self._keyframes or (now - self._last_kf_ts) >= self._effective_kf_interval)
                and (not self._keyframes or sig != self._last_kf_sig)
            )
            if should_capture_kf and len(self._keyframes) >= self.max_keyframes:
                if self.max_keyframes >= 4:
                    # Spread keyframes across the full session by thinning older frames & doubling interval
                    self._keyframes = [self._keyframes[0]] + [
                        self._keyframes[i] for i in range(1, len(self._keyframes)) if i % 2 == 1
                    ]
                    self._effective_kf_interval = min(15.0, self._effective_kf_interval * 2.0)
                else:
                    should_capture_kf = False
            if should_capture_kf:
                small_img, scale = _downscale_image_2x(image)
                self._last_kf_ts = now
                self._last_kf_sig = sig
                self._keyframes.append(
                    {
                        "index": len(self._keyframes) + 1,
                        "event_index": event_idx,
                        "t": elapsed,
                        "image": small_img,
                        "scale": scale,
                        "raw_regions": _scale_boxes_list(raw_list, scale),
                        "overlay_covers": _scale_boxes_list(cov_list, scale),
                        "overlay_rect": dict(overlay_rect or {}),
                    }
                )
            return elapsed >= self.max_duration_sec

    def stop_and_save(
        self,
        *,
        logs_dir: Path = LOGS_DIR,
        version: str = "1.4.7",
        status_snapshot: Optional[Dict[str, Any]] = None,
        player_name: str = "",
        redact_uid: bool = True,
        redact_player: bool = True,
        compact_frames: bool = True,
    ) -> Dict[str, Any]:
        """Render redacted keyframes, write timeline.jsonl + logs into a session ZIP, and free memory."""
        with self._lock:
            was_recording = self._recording
            self._recording = False
            duration_sec = round(max(0.0, time.monotonic() - self._started_at), 1) if was_recording else 0.0
            events = list(self._events)
            keyframes = list(self._keyframes)
            self._events.clear()
            self._keyframes.clear()

        ver = re.sub(r"[^0-9A-Za-z._-]+", "", str(version or "1.4.7"))
        ts_str = datetime.now().strftime("%Y%m%d-%H%M%S")
        filename = f"lexilens-session-v{ver}-{ts_str}.zip"

        rendered_frames: List[Tuple[str, bytes]] = []
        saved_frames = 0
        for kf in keyframes:
            rect = kf.get("overlay_rect") or {}
            scale = float(kf.get("scale", 1.0))
            scaled_rect = {
                "left": rect.get("left", 0),
                "top": rect.get("top", 0),
                "width": max(1, int(round(float(rect.get("width", 1920)) * scale))),
                "height": max(1, int(round(float(rect.get("height", 1080)) * scale))),
            } if rect else None
            png_bytes = draw_debug_boxes_png(
                image=kf.get("image"),
                raw_regions=kf.get("raw_regions"),
                overlay_covers=kf.get("overlay_covers"),
                overlay_rect=scaled_rect,
                max_size=(960, 540),
                redact_uid=redact_uid,
                redact_player=redact_player,
                player_name=player_name,
                compact=compact_frames,
            )
            if png_bytes:
                saved_frames += 1
                rel_name = f"frames/frame_{saved_frames:03d}.png"
                rendered_frames.append((rel_name, png_bytes))
                ev_idx = int(kf.get("event_index", -1))
                if 0 <= ev_idx < len(events):
                    events[ev_idx]["keyframe"] = rel_name

        timeline_lines = [
            json.dumps(
                _redact_obj(ev, player_name=player_name, redact_uid=redact_uid, redact_player=redact_player),
                ensure_ascii=False,
            )
            for ev in events
        ]
        summary_text = build_diagnostics_summary(
            status_snapshot=status_snapshot,
            tail_lines=100,
            redact_uid=redact_uid,
            redact_player=redact_player,
            player_name=player_name,
        )

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("timeline.jsonl", ("\n".join(timeline_lines) + ("\n" if timeline_lines else "")).encode("utf-8"))
            zf.writestr("summary.txt", summary_text.encode("utf-8"))
            for rel_name, png_bytes in rendered_frames:
                zf.writestr(rel_name, png_bytes, compress_type=zipfile.ZIP_STORED)
            for name in ("install.log", "runtime.log"):
                lp = logs_dir / name
                if lp.exists():
                    raw = lp.read_text(encoding="utf-8", errors="replace")
                    scrubbed = redact_sensitive_text(
                        raw,
                        player_name=player_name,
                        redact_uid=redact_uid,
                        redact_player=redact_player,
                    )
                    zf.writestr(name, scrubbed.encode("utf-8"))

        zip_bytes = buf.getvalue()
        logs_dir.mkdir(parents=True, exist_ok=True)
        out_path = logs_dir / filename
        out_path.write_bytes(zip_bytes)

        with self._lock:
            self._last_saved_filename = filename

        return {
            "filename": filename,
            "path": str(out_path),
            "size_bytes": len(zip_bytes),
            "keyframes": saved_frames,
            "events": len(events),
            "duration_sec": duration_sec,
            "download_url": f"/api/recording/download/{filename}",
        }


def _redact_structured_text(
    text: str,
    filename: str,
    *,
    player_name: str = "",
    redact_uid: bool = True,
    redact_player: bool = True,
) -> str:
    """Scrub JSON/JSONL string values without breaking numeric fields like `"wall": 1798713400.99`."""
    low = filename.lower()
    if low.endswith(".jsonl"):
        repaired = re.sub(r"(:\s*)\[UID\](\.\d+)?", lambda m: f"{m.group(1)}0{m.group(2) or ''}", text)
        out_lines: List[str] = []
        for line in repaired.splitlines():
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
                out_lines.append(
                    json.dumps(
                        _redact_obj(
                            obj,
                            player_name=player_name,
                            redact_uid=redact_uid,
                            redact_player=redact_player,
                        ),
                        ensure_ascii=False,
                    )
                )
            except Exception:
                out_lines.append(
                    redact_sensitive_text(
                        line,
                        player_name=player_name,
                        redact_uid=redact_uid,
                        redact_player=redact_player,
                    )
                )
        return "\n".join(out_lines) + ("\n" if out_lines else "")
    if low.endswith(".json"):
        repaired = re.sub(r"(:\s*)\[UID\](\.\d+)?", lambda m: f"{m.group(1)}0{m.group(2) or ''}", text)
        try:
            obj = json.loads(repaired)
            return json.dumps(
                _redact_obj(
                    obj,
                    player_name=player_name,
                    redact_uid=redact_uid,
                    redact_player=redact_player,
                ),
                ensure_ascii=False,
                indent=2,
            )
        except Exception:
            pass
    return redact_sensitive_text(
        text,
        player_name=player_name,
        redact_uid=redact_uid,
        redact_player=redact_player,
    )


def shrink_session_zip(
    zip_path: Optional[Path] = None,
    *,
    logs_dir: Path = LOGS_DIR,
    max_size: Tuple[int, int] = (960, 540),
    player_name: str = "",
    redact_uid: bool = True,
    redact_player: bool = True,
) -> Dict[str, Any]:
    """Re-encode PNG frames in a Flight Recorder .zip to compact 8-bit PLTE PNG and scrub text."""
    from ocr_engine import SimpleRGBImage

    src: Optional[Path] = None
    if zip_path is not None:
        cand = Path(zip_path)
        if not cand.exists() and not cand.is_absolute():
            alt = logs_dir / cand.name
            if alt.exists():
                cand = alt
        if not cand.exists() or not cand.is_file():
            raise FileNotFoundError(f"Recording ZIP not found: {zip_path}")
        src = cand.resolve()
    else:
        search_dirs = [logs_dir, Path.home() / "Downloads"]
        for sdir in search_dirs:
            if not sdir.exists():
                continue
            candidates = [
                p
                for p in sdir.glob("lexilens-session-*.zip")
                if p.is_file() and not p.stem.endswith("-slim")
            ]
            if candidates:
                src = max(candidates, key=lambda p: p.stat().st_mtime).resolve()
                break
        if src is None:
            raise FileNotFoundError("No Flight Recorder session .zip found in logs/ (or Downloads/).")

    if not zipfile.is_zipfile(src):
        raise ValueError(f"File is not a valid ZIP archive: {src.name}")

    orig_size = src.stat().st_size
    base_stem = src.stem[:-5] if src.stem.endswith("-slim") else src.stem
    out_name = f"{base_stem}-slim.zip"
    logs_dir.mkdir(parents=True, exist_ok=True)
    out_path = logs_dir / out_name
    tmp_path = logs_dir / f".{out_name}.tmp"

    frames_shrunk = 0
    try:
        with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(
            tmp_path, "w", compression=zipfile.ZIP_DEFLATED
        ) as zout:
            for info in zin.infolist():
                if info.is_dir():
                    continue
                raw = zin.read(info)
                low = info.filename.lower()
                if low.endswith(".png"):
                    chosen = raw
                    try:
                        im = SimpleRGBImage.from_bytes(raw)
                        if im.rgb_bytes:
                            im.thumbnail(max_size)
                            comp = im.to_compact_png_bytes()
                            if comp and len(comp) < len(raw):
                                chosen = comp
                                frames_shrunk += 1
                    except Exception:
                        chosen = raw
                    zout.writestr(info.filename, chosen, compress_type=zipfile.ZIP_STORED)
                elif low.endswith((".jsonl", ".json", ".txt", ".log")) or ".log." in low:
                    text = raw.decode("utf-8", errors="replace")
                    scrubbed = _redact_structured_text(
                        text,
                        info.filename,
                        player_name=player_name,
                        redact_uid=redact_uid,
                        redact_player=redact_player,
                    )
                    zout.writestr(info.filename, scrubbed.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
                else:
                    zout.writestr(info.filename, raw, compress_type=zipfile.ZIP_DEFLATED)
        os.replace(tmp_path, out_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    new_size = out_path.stat().st_size
    saved_pct = round((1.0 - (new_size / max(1, orig_size))) * 100.0, 1)
    return {
        "ok": True,
        "source_filename": src.name,
        "filename": out_name,
        "path": str(out_path),
        "original_bytes": orig_size,
        "size_bytes": new_size,
        "saved_percent": saved_pct,
        "frames_shrunk": frames_shrunk,
        "download_url": f"/api/recording/download/{out_name}",
    }


def _load_saved_privacy_settings() -> Tuple[str, bool, bool]:
    cfg_path = APP_ROOT / "data" / "hud_settings.json"
    if not cfg_path.exists():
        return "", True, True
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(data, dict):
            return "", True, True
        return (
            str(data.get("player_name") or "").strip(),
            bool(data.get("redact_uid_in_snapshots", True)),
            bool(data.get("redact_player_in_snapshots", True)),
        )
    except Exception:
        return "", True, True


def _cli_main(argv: Optional[List[str]] = None) -> int:
    import argparse
    import subprocess

    parser = argparse.ArgumentParser(description="LexiLens log & Flight Recorder utilities")
    parser.add_argument(
        "--shrink",
        nargs="?",
        const="__LATEST__",
        default=None,
        help="Shrink a Flight Recorder session .zip (defaults to latest in logs/ or Downloads/).",
    )
    parser.add_argument(
        "--open-explorer",
        action="store_true",
        help="Select the output *-slim.zip file in Windows File Explorer.",
    )
    args = parser.parse_args(argv)
    if args.shrink is None:
        parser.print_help()
        return 0

    player_name, redact_uid, redact_player = _load_saved_privacy_settings()
    target = None if args.shrink == "__LATEST__" else Path(args.shrink.strip().strip('"'))
    try:
        res = shrink_session_zip(
            target,
            logs_dir=LOGS_DIR,
            player_name=player_name,
            redact_uid=redact_uid,
            redact_player=redact_player,
        )
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    orig_mb = res["original_bytes"] / (1024.0 * 1024.0)
    new_mb = res["size_bytes"] / (1024.0 * 1024.0)
    print(
        f"Shrunk {res['source_filename']} ({orig_mb:.1f} MB -> {new_mb:.1f} MB, "
        f"-{res['saved_percent']:.1f}%, {res['frames_shrunk']} frames) -> {res['path']}"
    )
    if args.open_explorer and sys.platform == "win32":
        try:
            subprocess.Popen(["explorer.exe", f"/select,{res['path']}"])
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(_cli_main())


