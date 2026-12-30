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


_UID_SCRUB_RE = re.compile(r"(?:UID|Uの|UUID)\s*[:：=]?\s*[0-9A-Za-z\-]{6,}", re.I)
_LONG_UID_DIGITS_RE = re.compile(r"(?<!\d)\d{9,14}(?!\d)")


def redact_sensitive_text(
    text: str,
    player_name: str = "",
    redact_uid: bool = True,
    redact_player: bool = True,
) -> str:
    """Scrub in-game UID/UUID numbers and player name from exported text/logs."""
    out = str(text or "")
    if not out:
        return out
    clean_player = (player_name or "").strip()
    if redact_player and len(clean_player) >= 2:
        out = re.sub(re.escape(clean_player), "[PLAYER]", out, flags=re.I)
    if redact_uid:
        out = _UID_SCRUB_RE.sub("UID:[REDACTED]", out)
        out = _LONG_UID_DIGITS_RE.sub("[UID]", out)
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
                (redact_uid and bool(_UID_SCRUB_RE.search(r_txt) or _LONG_UID_DIGITS_RE.search(r_txt)))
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
    return annotated.to_png_bytes()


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

