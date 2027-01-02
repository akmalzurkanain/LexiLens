"""LexiLens Server — FastAPI primary app with pure-Python Starlette fallback for Smart App Control."""

from __future__ import annotations

import asyncio
import base64
import ctypes
import difflib
import json
import os
import re
import shutil
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

if sys.platform == "win32":
    try:
        ctypes.windll.kernel32.SetErrorMode(0x8003)
    except Exception:
        pass

import pykakasi
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

_NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
}


class NoCacheStaticFiles(StaticFiles):
    """Serve UI assets with no-store headers so in-place updates show immediately."""

    async def get_response(self, path: str, scope: Any) -> Response:
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = _NO_CACHE_HEADERS["Cache-Control"]
        resp.headers["Pragma"] = _NO_CACHE_HEADERS["Pragma"]
        return resp

try:
    from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
    from pydantic import BaseModel, Field

    HAS_FASTAPI = True
except (ImportError, OSError):
    FastAPI = None  # type: ignore
    HAS_FASTAPI = False

from app_updater import APP_VERSION, check_for_update, download_and_apply_update
from game_profiles import (
    GAME_PRESETS,
    compute_dialogue_capture_region,
    filter_and_group_regions,
    get_preset,
    import_preset_glossary,
    list_presets_summary,
)
from glossary_manager import GlossaryManager
from logger_utils import (
    LOGS_DIR,
    ProcessResourceMonitor,
    SessionRecorder,
    build_debug_snapshot_zip,
    build_diagnostics_summary,
    build_diagnostics_zip,
    clear_live_log_entries,
    get_live_log_entries,
    get_logger,
    open_logs_folder,
    read_logs,
    register_live_log_listener,
    save_debug_snapshot_to_logs,
    shrink_session_zip,
)
from nlp_analyzer import (
    DEFAULT_LANGUAGE,
    SUPPORTED_LANGUAGES,
    LanguageAnalyzerRegistry,
    UnsupportedLanguageError,
)
from ocr_engine import (
    OCREngineRegistry,
    encode_image_data_url,
    generate_sample_dialogue_image,
    generate_sample_fullscreen_hud_image,
    get_winrt_worker_pid,
    open_image_bytes,
)
from overlay_hud import OverlayHUDManager, build_overlay_covers, resolve_cover_overlaps
from overlay_stability import MenuRecallCache, SceneLayoutLearner, StickyCoverTracker
from quiz_manager import QuizManager, WordProgressTracker
from screen_capture import CaptureRegion, ScreenCaptureManager
from translation_db import TranslationDBManager, format_key_prompts, is_valid_hud_db_query
from tts_engine import TTSEngineRegistry
from window_tracker import list_open_windows, resolve_target_window

_LOG = get_logger("server")

BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
APP_DATA_ROOT = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
BASE_DIR = APP_DATA_ROOT
UI_DIR = BUNDLE_DIR / "ui"
SAMPLE_FULLSCREEN_PATH = BUNDLE_DIR / "data" / "sample_fullscreen_game.png"

SAMPLE_FULLSCREEN_REGIONS: List[Dict[str, Any]] = [
    {
        "id": 0,
        "text": "はじめての芽吹の谷",
        "zone": "Top-Left HUD / Quest",
        "box": [37, 135, 104, 18],
        "norm_box": {"x": 0.036, "y": 0.246, "w": 0.104, "h": 0.033},
    },
    {
        "id": 1,
        "text": "ピーチィ1体とスターリンクする",
        "zone": "Top-Left HUD / Quest",
        "box": [44, 152, 160, 17],
        "norm_box": {"x": 0.043, "y": 0.277, "w": 0.156, "h": 0.031},
    },
    {
        "id": 2,
        "text": "星絆の道のり・序",
        "zone": "Top-Left HUD / Quest",
        "box": [37, 192, 96, 17],
        "norm_box": {"x": 0.036, "y": 0.350, "w": 0.094, "h": 0.031},
    },
    {
        "id": 3,
        "text": "キャラクター1人のレベルを20にする",
        "zone": "Top-Left HUD / Quest",
        "box": [44, 210, 206, 18],
        "norm_box": {"x": 0.043, "y": 0.382, "w": 0.201, "h": 0.033},
    },
    {
        "id": 4,
        "text": "編成",
        "zone": "Top-Right HUD",
        "box": [924, 88, 40, 16],
        "norm_box": {"x": 0.902, "y": 0.160, "w": 0.040, "h": 0.030},
    },
    {
        "id": 5,
        "text": "キボに乗る",
        "zone": "Bottom-Right Prompt",
        "box": [860, 430, 76, 18],
        "norm_box": {"x": 0.840, "y": 0.783, "w": 0.075, "h": 0.033},
    },
    {
        "id": 6,
        "text": "キボとスターリンク",
        "zone": "Bottom-Right Prompt",
        "box": [860, 454, 110, 18],
        "norm_box": {"x": 0.840, "y": 0.827, "w": 0.108, "h": 0.033},
    },
    {
        "id": 7,
        "text": "キボを呼び戻す",
        "zone": "Bottom-Right Prompt",
        "box": [860, 477, 94, 18],
        "norm_box": {"x": 0.840, "y": 0.869, "w": 0.092, "h": 0.033},
    },
]

SIMULATOR_PRESETS: Dict[str, Dict[str, str]] = {
    "fullscreen_game": {
        "label": "Full-Screen Open World RPG",
        "kind": "fullscreen_sample",
        "profile": "general",
        "text": "はじめての芽吹の谷",
    },
    "hud_live_ocr": {
        "label": "Live Multi-Region HUD OCR",
        "kind": "fullscreen_live",
        "profile": "general",
        "text": "はじめての芽吹の谷",
    },
    "dialogue_rpg": {
        "label": "Dialogue Box",
        "kind": "dialogue",
        "style": "jrpg",
        "speaker": "MONITOR 1 // DIALOGUE",
        "profile": "general",
        "text": "勇者は回復薬を使って強い敵と戦った！",
    },
}


# ---------------------------------------------------------------------------
# Shared Runtime & Business Logic
# ---------------------------------------------------------------------------


class ApiError(Exception):
    """Lightweight HTTP error independent of FastAPI/Pydantic."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class CompanionRuntime:
    """Holds shared LexiLens services and real-time Monitor 1 -> Monitor 2 state."""

    def __init__(self) -> None:
        glossaries_dir = BASE_DIR / "glossaries"
        bundled_general = BUNDLE_DIR / "glossaries" / "general.json"
        if not (glossaries_dir / "general.json").exists() and bundled_general.exists():
            glossaries_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(bundled_general, glossaries_dir / "general.json")

        self.glossary_manager = GlossaryManager(glossaries_dir)
        self.nlp_analyzer = LanguageAnalyzerRegistry.get_analyzer(
            DEFAULT_LANGUAGE, glossary_manager=self.glossary_manager
        )
        self.ocr_engine = OCREngineRegistry.get_engine(DEFAULT_LANGUAGE, lazy_load=True)
        self.tts_engine = TTSEngineRegistry.get_engine(
            DEFAULT_LANGUAGE, cache_dir=BASE_DIR / "data" / "tts_cache"
        )
        self.quiz_manager = QuizManager(BASE_DIR / "data" / "saved_vocab.csv")
        self.capture_manager = ScreenCaptureManager(
            region_file=BASE_DIR / "data" / "last_region.json"
        )
        self.translation_db = TranslationDBManager(
            data_dir=BASE_DIR / "data" / "translation_dbs",
            config_path=BASE_DIR / "data" / "translator_config.json",
        )
        self.translation_db.load_active_db()
        self.overlay_hud = OverlayHUDManager()
        self._hud_settings_path = BASE_DIR / "data" / "hud_settings.json"
        self.hud_game_preset = "generic"
        self._preset_explicit: bool = False
        self.hud_scan_mode = "all"  # "all" | "dialogue"
        self.player_name = ""
        self.window_mode = "auto"  # "auto" | "manual" | "monitor"
        self.selected_window_hwnd: Optional[int] = None
        self.selected_window_title: str = ""
        self.selected_window_process: str = ""
        self.pause_on_unfocused: bool = True
        self.overlay_db_only: bool = True
        self.wait_for_dialogue_settle: bool = True
        self.redact_uid_in_snapshots: bool = True
        self.redact_player_in_snapshots: bool = True
        self.auto_quit_on_window_close: bool = True
        self.performance_mode: str = "balanced"
        self.resource_monitor = ProcessResourceMonitor(min_interval_sec=1.5)
        self.session_recorder = SessionRecorder(
            max_keyframes=30,
            max_duration_sec=300.0,
            min_keyframe_interval_sec=2.0,
        )
        self._ever_had_ui_client: bool = False
        self._last_ui_disconnect_ts: float = 0.0
        self._restart_requested: bool = False
        self._last_zero_region_warned: bool = False
        self._last_broadcast_sig: str = ""
        self.sticky_tracker = StickyCoverTracker()
        self.menu_recall = MenuRecallCache(
            max_entries=64,
            storage_path=BASE_DIR / "data" / "menu_recall_cache.json",
        )
        self.scene_learner = SceneLayoutLearner(
            storage_path=BASE_DIR / "data" / "scene_layouts.json",
        )
        self.word_progress = WordProgressTracker(BASE_DIR / "data" / "learning_progress.json")
        self._recall_hits: int = 0
        self._sticky_preserved: int = 0
        self.current_screen_lines: List[Dict[str, Any]] = []
        self.recent_live_lines: List[Dict[str, Any]] = []
        self._last_logged_windows_sig: str = ""
        self._pending_dialogue_text: str = ""
        self._pending_dialogue_since: float = 0.0
        self._pending_dialogue_last_seen: float = 0.0
        self._last_shown_dialogue_jp: str = ""
        self._last_shown_dialogue_en: str = ""
        self._last_active_dialogue_cover: Optional[Any] = None
        self._last_active_dialogue_ts: float = 0.0
        self._load_hud_settings()

        self._kakasi = pykakasi.kakasi()
        self._lock = threading.RLock()
        self.active_profile = "general"
        self.reveal_all_default = False
        self.latest_capture: Optional[Dict[str, Any]] = None
        self._last_capture_region: Optional[CaptureRegion] = None
        self._last_debug_frame: Optional[Dict[str, Any]] = None
        self._last_autowatch_signature: str = ""
        self._last_autowatch_sentences: Set[str] = set()
        self.ws_clients: Set[WebSocket] = set()
        self.log_ws_clients: Set[WebSocket] = set()
        self.event_loop: Optional[asyncio.AbstractEventLoop] = None
        self._lifecycle_callback: Optional[Callable[[str], None]] = None

        self.capture_manager.set_capture_callback(self._on_desktop_capture)
        self.capture_manager.set_capture_region_provider(self._resolve_auto_watch_region)
        self.capture_manager.set_overlay_toggle_callback(self._toggle_overlay_from_hotkey)
        self.capture_manager.set_snapshot_callback(self._trigger_bug_snapshot_hotkey)
        self.capture_manager.set_record_callback(self._trigger_record_toggle_hotkey)
        register_live_log_listener(self._on_live_log_entry)

    def _active_scene_game_key(self) -> str:
        if self.hud_game_preset and self.hud_game_preset != "generic":
            return self.hud_game_preset
        proc = (self.selected_window_process or "").strip().lower()
        return proc or "generic"

    def _load_hud_settings(self) -> None:
        if not self._hud_settings_path.exists():
            return
        try:
            data = json.loads(self._hud_settings_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            self.hud_game_preset = str(data.get("game_preset") or "generic")
            self._preset_explicit = bool(data.get("preset_explicit", False))
            self.hud_scan_mode = "dialogue" if data.get("scan_mode") == "dialogue" else "all"
            self.player_name = str(data.get("player_name") or "")[:48]
            wmode = str(data.get("window_mode") or "auto").lower()
            self.window_mode = wmode if wmode in ("auto", "manual", "monitor") else "auto"
            self.selected_window_title = str(data.get("selected_window_title") or "")
            self.selected_window_process = str(data.get("selected_window_process") or "")
            self.pause_on_unfocused = bool(data.get("pause_on_unfocused", True))
            self.overlay_db_only = bool(data.get("overlay_db_only", True))
            self.wait_for_dialogue_settle = bool(data.get("wait_for_dialogue_settle", True))
            self.redact_uid_in_snapshots = bool(data.get("redact_uid_in_snapshots", True))
            self.redact_player_in_snapshots = bool(data.get("redact_player_in_snapshots", True))
            self.auto_quit_on_window_close = bool(data.get("auto_quit_on_window_close", True))
            pmode = str(data.get("performance_mode") or "balanced").strip().lower()
            self.performance_mode = pmode if pmode in ("eco", "balanced", "fast") else "balanced"
            self.capture_manager.set_performance_mode(self.performance_mode)
            if data.get("auto_watch_interval") is not None:
                self.capture_manager.set_auto_watch_interval(float(data["auto_watch_interval"]))
            self.overlay_hud.configure(
                style=data.get("overlay_style"),
                placement=data.get("placement"),
                opacity=data.get("opacity"),
                font_scale=data.get("font_scale"),
                monitor_index=data.get("monitor_index"),
                show_speaker=data.get("show_speaker"),
                show_hud_covers=data.get("show_hud_covers"),
            )
        except Exception as exc:
            _LOG.warning("Failed to load HUD settings: %s", exc)

    def _save_hud_settings(self) -> None:
        try:
            self._hud_settings_path.parent.mkdir(parents=True, exist_ok=True)
            ov = self.overlay_hud.get_status()
            payload = {
                "game_preset": self.hud_game_preset,
                "preset_explicit": self._preset_explicit,
                "scan_mode": self.hud_scan_mode,
                "player_name": self.player_name,
                "window_mode": self.window_mode,
                "selected_window_title": self.selected_window_title,
                "selected_window_process": self.selected_window_process,
                "pause_on_unfocused": self.pause_on_unfocused,
                "overlay_db_only": self.overlay_db_only,
                "wait_for_dialogue_settle": self.wait_for_dialogue_settle,
                "redact_uid_in_snapshots": self.redact_uid_in_snapshots,
                "redact_player_in_snapshots": self.redact_player_in_snapshots,
                "auto_quit_on_window_close": self.auto_quit_on_window_close,
                "performance_mode": self.performance_mode,
                "auto_watch_interval": round(float(self.capture_manager._auto_watch_interval), 2),
                "overlay_style": ov["style"],
                "placement": ov["placement"],
                "opacity": ov["opacity"],
                "font_scale": ov["font_scale"],
                "monitor_index": ov["monitor_index"],
                "show_speaker": ov["show_speaker"],
                "show_hud_covers": ov["show_hud_covers"],
            }
            self._hud_settings_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception as exc:
            _LOG.warning("Failed to save HUD settings: %s", exc)

    def _get_target_monitor(self, monitor_index: Optional[int] = None) -> Dict[str, Any]:
        idx = monitor_index or self.overlay_hud.monitor_index or 1
        monitors = self.capture_manager.get_monitors()
        return next((m for m in monitors if int(m.get("index", 1)) == int(idx)), monitors[0])

    def resolve_window_state(self, windows: Optional[List[Any]] = None) -> Dict[str, Any]:
        open_wins = list_open_windows() if windows is None else windows
        preset = get_preset(self.hud_game_preset)
        target = resolve_target_window(
            mode=self.window_mode,
            preset=preset,
            windows=open_wins,
            manual_hwnd=self.selected_window_hwnd,
            manual_process=self.selected_window_process,
            manual_title=self.selected_window_title,
            pause_on_unfocused=self.pause_on_unfocused,
            all_presets=GAME_PRESETS,
        )
        matched_pid = target.get("matched_preset_id")
        if (
            self.window_mode == "auto"
            and target.get("auto_detected")
            and matched_pid
            and matched_pid != "generic"
            and self.hud_game_preset == "generic"
            and not self._preset_explicit
        ):
            self.hud_game_preset = str(matched_pid)
            self._save_hud_settings()
            _LOG.info(
                "Smart Auto-Detect matched '%s' -> activated preset '%s'.",
                target.get("label"),
                self.hud_game_preset,
            )
        return target

    def _resolve_auto_watch_region(self) -> Any:
        target = self.resolve_window_state()
        if target["mode"] != "monitor" and not target["active"]:
            # Hide overlay cleanly and clear stale sticky covers when waiting or Alt+Tabbed away
            self.overlay_hud.set_temporarily_hidden(True)
            self.sticky_tracker.clear()
            with self._lock:
                self._last_autowatch_signature = ""
                self._last_autowatch_sentences = set()
                self._pending_dialogue_text = ""
                self._pending_dialogue_since = 0.0
                self._last_shown_dialogue_jp = ""
                self._last_shown_dialogue_en = ""
            return {"region": None, "skip": True, "reason": target["status"]}

        self.overlay_hud.set_temporarily_hidden(False)
        win = target.get("window")
        base_rect = dict(win) if win else self._get_target_monitor()

        if win:
            self.overlay_hud.configure(monitor={
                "left": int(win["left"]),
                "top": int(win["top"]),
                "width": int(win["width"]),
                "height": int(win["height"]),
                "index": self.overlay_hud.monitor_index,
            })

        if self.hud_scan_mode == "dialogue":
            band = compute_dialogue_capture_region(base_rect, preset_id=self.hud_game_preset)
            if band:
                return CaptureRegion(
                    left=int(band["left"]),
                    top=int(band["top"]),
                    width=int(band["width"]),
                    height=int(band["height"]),
                    monitor_index=int(band["monitor_index"]),
                    mode="dialogue_band",
                )

        if win:
            return CaptureRegion(
                left=int(win["left"]),
                top=int(win["top"]),
                width=int(win["width"]),
                height=int(win["height"]),
                monitor_index=self.overlay_hud.monitor_index,
                mode="window",
            )
        return None

    def _toggle_overlay_from_hotkey(self) -> None:
        new_state = not self.overlay_hud.enabled
        mon = self._get_target_monitor()
        self.overlay_hud.configure(enabled=new_state, monitor=mon)
        if new_state:
            self._reproject_latest_covers()
        self.schedule_broadcast({"type": "hud_status", "payload": self.handle_hud_status()})

    def _lookup_speaker_en(self, speaker_jp: str, profile_name: str) -> str:
        clean = (speaker_jp or "").strip()
        if not clean:
            return ""
        from_db = self.translation_db.lookup_name(clean)
        if from_db:
            return from_db
        try:
            merged = self.glossary_manager.get_merged_terms(profile_name)
            entry = merged.get(clean)
            if entry and entry.meaning:
                return str(entry.meaning)
        except Exception:
            pass
        romaji = self._to_romaji(clean).strip()
        return romaji.title() if romaji else ""

    def _compute_capture_norm_offset(
        self,
        capture_region: Optional[CaptureRegion],
        monitor: Dict[str, Any],
    ) -> Optional[Dict[str, float]]:
        if capture_region is None or capture_region.mode in ("fullscreen", "window"):
            return None
        mon_w = max(1, int(monitor.get("width", 1920)))
        mon_h = max(1, int(monitor.get("height", 1080)))
        return {
            "x": (capture_region.left - int(monitor.get("left", 0))) / mon_w,
            "y": (capture_region.top - int(monitor.get("top", 0))) / mon_h,
            "w": capture_region.width / mon_w,
            "h": capture_region.height / mon_h,
        }

    def _reproject_latest_covers(self) -> List[Dict[str, Any]]:
        with self._lock:
            latest = self.latest_capture
            cap_reg = self._last_capture_region
        if not latest:
            return []
        target = self.resolve_window_state()
        mon = dict(target["window"]) if target.get("window") else self._get_target_monitor()
        cap_dict = cap_reg.to_dict() if cap_reg is not None else None
        db_loaded = bool(self.translation_db.get_status().get("loaded"))
        cover_blocks: List[Dict[str, Any]] = []
        for blk in latest.get("blocks") or []:
            src_kind = str(blk.get("translation_source") or "gloss").lower()
            if src_kind == "noise":
                continue
            if not self.overlay_hud.show_speaker:
                if blk.get("kind") == "speaker":
                    continue
                if blk.get("kind") != "dialogue" and (
                    blk.get("name_type") == "character"
                    or self.translation_db.is_character_name(str(blk.get("sentence") or ""))
                ):
                    continue
            if db_loaded and self.overlay_db_only and src_kind not in ("override", "db", "live", "live_cache"):
                continue
            cover_blocks.append(blk)
        covers = build_overlay_covers(
            blocks=cover_blocks,
            capture_region=cap_dict,
            monitor=mon,
            show_hud_covers=self.overlay_hud.show_hud_covers,
            show_speaker=self.overlay_hud.show_speaker,
            font_scale=self.overlay_hud.font_scale,
            placement=self.overlay_hud.placement,
        )
        cover_dicts = [c.to_dict() for c in covers]
        self.overlay_hud.update_covers(covers)
        with self._lock:
            if self.latest_capture is not None:
                self.latest_capture["overlay_covers"] = cover_dicts
        return cover_dicts

    def _to_romaji(self, text: str) -> str:
        if not text:
            return ""
        chunks = self._kakasi.convert(text)
        return "".join(c.get("hepburn", "") for c in chunks)

    @staticmethod
    def _compute_blocks_signature(blocks: List[Dict[str, Any]]) -> Tuple[str, Set[str]]:
        sentences = [
            re.sub(r"\s+", "", str(b.get("sentence") or ""))
            for b in blocks
            if str(b.get("sentence") or "").strip()
        ]
        ordered_unique = sorted(set(sentences))
        return "|".join(ordered_unique), set(sentences)

    def _build_feed_entry(
        self,
        blk: Dict[str, Any],
        capture_id: str,
        timestamp: float,
    ) -> Dict[str, Any]:
        sentence = str(blk.get("sentence") or "").strip()
        romaji = str(blk.get("sentence_romaji") or "").strip()
        if not romaji and sentence:
            romaji = self._to_romaji(sentence).strip()
        kind = str(blk.get("kind") or "hud").lower()
        zone = str(blk.get("zone") or ("Dialogue" if kind == "dialogue" else "HUD"))
        return {
            "id": f"{capture_id}:{hash(sentence) & 0xFFFF:04x}",
            "timestamp": timestamp,
            "kind": kind,
            "zone": zone,
            "speaker": str(blk.get("speaker") or ""),
            "speaker_en": str(blk.get("speaker_en") or ""),
            "sentence": sentence,
            "sentence_hiragana": str(blk.get("sentence_hiragana") or ""),
            "sentence_romaji": romaji,
            "display_translation": str(blk.get("display_translation") or blk.get("sentence_translation") or ""),
            "translation_source": str(blk.get("translation_source") or "gloss").lower(),
            "match_kind": str(blk.get("match_kind") or ""),
            "tokens": list(blk.get("tokens") or []),
            "block": blk,
        }

    def _update_live_feeds(
        self,
        blocks: List[Dict[str, Any]],
        covered_sentences: Set[str],
        capture_id: str,
        timestamp: float,
    ) -> List[Dict[str, Any]]:
        db_loaded = bool(self.translation_db.get_status().get("loaded"))
        verified_srcs = ("override", "db", "live", "live_cache")
        norm_covered = {re.sub(r"\s+", "", s) for s in covered_sentences if s}

        def _is_eligible(blk: Dict[str, Any]) -> bool:
            src = str(blk.get("translation_source") or "gloss").lower()
            if src == "noise":
                return False
            sent_norm = re.sub(r"\s+", "", str(blk.get("sentence") or ""))
            if not sent_norm:
                return False
            if not db_loaded:
                return True
            return (
                sent_norm in norm_covered
                or src in verified_srcs
                or str(blk.get("kind") or "").lower() == "dialogue"
            )

        selected: List[Dict[str, Any]] = []
        seen_norm: Set[str] = set()
        for blk in blocks:
            if not _is_eligible(blk):
                continue
            sn = re.sub(r"\s+", "", str(blk.get("sentence") or ""))
            if sn in seen_norm:
                continue
            seen_norm.add(sn)
            selected.append(self._build_feed_entry(blk, capture_id, timestamp))

        def _sort_key(item: Dict[str, Any]) -> Tuple[int, int, str]:
            kind = item.get("kind", "hud")
            zone_l = str(item.get("zone") or "").lower()
            if kind == "dialogue":
                return (0, 0, item.get("sentence", ""))
            if "quest" in zone_l or "top-left" in zone_l:
                return (1, 0, item.get("sentence", ""))
            return (2, 0, item.get("sentence", ""))

        selected.sort(key=_sort_key)

        new_entries_for_progress: List[Dict[str, Any]] = []
        with self._lock:
            self.current_screen_lines = list(selected)
            existing_idx: Dict[str, int] = {
                re.sub(r"\s+", "", str(e.get("sentence") or "")): i
                for i, e in enumerate(self.recent_live_lines)
            }
            to_insert: List[Dict[str, Any]] = []
            for item in selected:
                sn = re.sub(r"\s+", "", str(item.get("sentence") or ""))
                if sn in existing_idx:
                    idx = existing_idx[sn]
                    self.recent_live_lines[idx] = item
                else:
                    to_insert.append(item)
                    new_entries_for_progress.append(item)
            if to_insert:
                self.recent_live_lines = (to_insert + self.recent_live_lines)[:60]

        for entry in new_entries_for_progress:
            toks = entry.get("tokens") or []
            if toks:
                self.word_progress.record_seen_tokens(toks)

        return selected

    def process_image_pipeline(
        self,
        image: Any,
        profile: Optional[str] = None,
        reveal_all: Optional[bool] = None,
        source: str = "upload",
        image_data_url: Optional[str] = None,
        capture_region: Optional[CaptureRegion] = None,
    ) -> Dict[str, Any]:
        active_profile = profile or self.active_profile
        reveal_flag = self.reveal_all_default if reveal_all is None else bool(reveal_all)
        mon = self._get_target_monitor(capture_region.monitor_index if capture_region else None)
        frame_change = (
            self.capture_manager.get_last_change_ratio()
            if source == "auto_watch"
            else 1.0
        )

        # Menu Recall fast path: restore verified DB/Live/Override covers in <5ms without OCR
        if source == "auto_watch":
            recalled = self.menu_recall.recall(image)
            if recalled is not None:
                with self._lock:
                    self._recall_hits += 1
                    hit_num = self._recall_hits
                rec_covers = recalled["covers"]
                rec_dicts = [c.to_dict() for c in rec_covers]
                if capture_region is not None and capture_region.mode in ("window", "dialogue_band"):
                    recall_rect = self.overlay_hud.get_monitor()
                else:
                    recall_rect = mon
                self.overlay_hud.update_covers(rec_covers)
                _LOG.info(
                    "Menu Recall hit #%d (diff=%.2f%%, %d cover(s)) — skipped OCR.",
                    hit_num,
                    recalled["diff_ratio"] * 100.0,
                    len(rec_covers),
                )
                cap_id = uuid.uuid4().hex[:10]
                ts = time.time()
                current_lines = self._update_live_feeds(
                    recalled["blocks"],
                    {c.source_jp for c in rec_covers},
                    cap_id,
                    ts,
                )
                payload = {
                    "capture_id": cap_id,
                    "timestamp": ts,
                    "source": source,
                    "image_data_url": image_data_url or ("" if source == "auto_watch" else encode_image_data_url(image)),
                    "ocr": {
                        "language": DEFAULT_LANGUAGE,
                        "text": "\n".join(str(b.get("sentence") or "") for b in recalled["blocks"]),
                        "regions": [],
                        "region_count": len(recalled["blocks"]),
                        "engine": "menu-recall",
                        "processing_ms": 1.0,
                        "warning": None,
                    },
                    "analysis": recalled["primary_analysis"],
                    "primary_block_index": recalled["primary_block_index"],
                    "blocks": recalled["blocks"],
                    "block_count": len(recalled["blocks"]),
                    "overlay_covers": rec_dicts,
                    "current_screen_lines": current_lines,
                }
                with self._lock:
                    self.latest_capture = payload
                    self._last_capture_region = capture_region
                    self._last_debug_frame = {
                        "timestamp": ts,
                        "image": image,
                        "raw_regions": [],
                        "regions": [],
                        "blocks": recalled["blocks"],
                        "overlay_covers": rec_dicts,
                        "overlay_rect": dict(recall_rect),
                    }
                if self.session_recorder.is_recording():
                    auto_stop = self.session_recorder.record_event(
                        image=image,
                        source=source,
                        raw_regions=[],
                        regions=[],
                        overlay_covers=rec_dicts,
                        overlay_rect=recall_rect,
                        ocr_ms=1.0,
                        sticky_kept=0,
                        menu_recall_hit=True,
                        dialogue_settling=False,
                        resource_stats=self.get_resource_stats(),
                    )
                    if auto_stop:
                        threading.Thread(target=self._auto_stop_recording, daemon=True).start()
                self.schedule_broadcast({"type": "capture_update", "payload": payload})
                return payload

        game_key = self._active_scene_game_key()
        try:
            ocr_result = self.ocr_engine.extract_regions(
                image,
                allow_deep_retry=(source != "auto_watch"),
            )
        except TypeError:
            ocr_result = self.ocr_engine.extract_regions(image)
        raw_regions = ocr_result.get("regions") or []
        norm_offset = self._compute_capture_norm_offset(capture_region, mon)
        regions = filter_and_group_regions(
            raw_regions,
            preset_id=self.hud_game_preset,
            scan_mode=self.hud_scan_mode,
            capture_norm_offset=norm_offset,
            learned_dialogue_band=self.scene_learner.get_dialogue_band(game_key),
        )
        if source == "auto_watch":
            self.capture_manager.report_ocr_region_count(len(regions))
        if ocr_result.get("warning"):
            if source == "auto_watch":
                should_debug = False
                with self._lock:
                    if not self._last_zero_region_warned:
                        self._last_zero_region_warned = True
                        should_debug = True
                if should_debug:
                    _LOG.debug("OCR (%s) warning: %s", source, ocr_result["warning"])
            else:
                _LOG.warning("OCR (%s) warning: %s", source, ocr_result["warning"])
        else:
            if regions:
                with self._lock:
                    self._last_zero_region_warned = False
            preview_txt = " | ".join(str(r.get("text") or "") for r in regions[:5])[:140]
            _LOG.info(
                "Processed %s via %s -> %d region(s) (raw=%d, preset=%s, mode=%s) in %sms [%s].",
                source,
                ocr_result.get("engine"),
                len(regions),
                len(raw_regions),
                self.hud_game_preset,
                self.hud_scan_mode,
                ocr_result.get("processing_ms"),
                preview_txt,
            )

        # Fast pre-NLP unchanged-frame & empty-scene exit for Auto-Watch
        reg_sentences = [
            re.sub(r"\s+", "", str(r.get("text") or ""))
            for r in regions
            if str(r.get("text") or "").strip()
        ]
        pre_sentence_set = set(reg_sentences)
        pre_sig = "|".join(sorted(pre_sentence_set))
        if source == "auto_watch":
            with self._lock:
                if not regions and self.latest_capture is not None:
                    if frame_change >= 0.35:
                        self.sticky_tracker.clear()
                        self.current_screen_lines = []
                        self.overlay_hud.update_covers([])
                        self._last_autowatch_signature = ""
                        self._last_autowatch_sentences = set()
                        self._pending_dialogue_text = ""
                        self._pending_dialogue_since = 0.0
                        self._pending_dialogue_last_seen = 0.0
                        self._last_shown_dialogue_jp = ""
                        self._last_shown_dialogue_en = ""
                        self._last_active_dialogue_cover = None
                        self._last_active_dialogue_ts = 0.0
                        _LOG.info(
                            "Auto-Watch cleared stale overlay covers on empty scene transition (grid=%.2f%%).",
                            frame_change * 100.0,
                        )
                    else:
                        _LOG.info("Auto-Watch skipped frame with 0 Japanese regions (keeping current screen).")
                    return self.latest_capture
                has_active_covers = self.overlay_hud.get_status()["cover_count"] > 0
                old_primary = re.sub(
                    r"\s+",
                    "",
                    str((self.latest_capture or {}).get("analysis", {}).get("sentence") or "").strip(),
                )
                pre_primary = ""
                if regions:
                    best_reg = max(
                        regions,
                        key=lambda r: (
                            1 if r.get("kind") == "dialogue" else 0,
                            len(str(r.get("text") or "")),
                        ),
                    )
                    pre_primary = re.sub(r"\s+", "", str(best_reg.get("text") or "").strip())
                overlap_ratio = (
                    (len(pre_sentence_set & self._last_autowatch_sentences) / len(pre_sentence_set))
                    if (pre_sentence_set and self._last_autowatch_sentences)
                    else 0.0
                )
                has_new_dialogue = any(
                    r.get("kind") == "dialogue"
                    and re.sub(r"\s+", "", str(r.get("text") or "")) not in self._last_autowatch_sentences
                    for r in regions
                )
                if self.latest_capture is not None and has_active_covers and not has_new_dialogue and (
                    (pre_sig and pre_sig == self._last_autowatch_signature)
                    or (
                        self._last_autowatch_sentences
                        and pre_sentence_set
                        and pre_sentence_set.issubset(self._last_autowatch_sentences)
                    )
                    or (
                        overlap_ratio >= 0.70
                        and pre_primary
                        and (pre_primary == old_primary or pre_primary in self._last_autowatch_sentences)
                    )
                ):
                    _LOG.info(
                        "Auto-Watch frame text unchanged (%d region(s), covers=%d, overlap=%.0f%%); skipping UI refresh.",
                        len(regions),
                        self.overlay_hud.get_status()["cover_count"],
                        overlap_ratio * 100.0,
                    )
                    return self.latest_capture

        # CPU optimization: on auto_watch with db_only=True & DB loaded, skip Jamdict/PyKakasi NLP
        # for non-dialogue HUD scraps that miss the fast in-memory DB lookup.
        db_loaded_fast = bool(self.translation_db.get_status().get("loaded"))
        skip_nlp_hud = (
            source == "auto_watch"
            and self.overlay_db_only
            and db_loaded_fast
            and not self.translation_db.is_live_enabled()
        )
        if skip_nlp_hud and regions:
            kept_regions: List[Dict[str, Any]] = []
            stub_blocks: Dict[int, Dict[str, Any]] = {}
            pre_db_hits: Dict[str, Dict[str, Any]] = {}
            for r in regions:
                r_txt = str(r.get("text") or "")
                r_kind = r.get("kind", "hud")
                if r_kind == "dialogue":
                    kept_regions.append(r)
                    continue
                if not is_valid_hud_db_query(r_txt):
                    stub_blocks[len(stub_blocks)] = {
                        "id": r.get("id", 0),
                        "sentence": r_txt,
                        "sentence_hiragana": "",
                        "sentence_romaji": "",
                        "sentence_translation": "",
                        "display_translation": "",
                        "gloss_translation": "",
                        "translation_source": "noise",
                        "tokens": [],
                        "zone": r.get("zone", "HUD"),
                        "box": r.get("box"),
                        "norm_box": r.get("norm_box"),
                        "kind": r_kind,
                        "align": r.get("align", "left"),
                        "speaker": r.get("speaker", ""),
                    }
                    continue
                hit = self.translation_db.lookup(r_txt, player_name=self.player_name)
                if hit:
                    pre_db_hits[r_txt] = hit
                    kept_regions.append(r)
                else:
                    stub_blocks[len(stub_blocks)] = {
                        "id": r.get("id", 0),
                        "sentence": r_txt,
                        "sentence_hiragana": "",
                        "sentence_romaji": "",
                        "sentence_translation": r_txt,
                        "display_translation": r_txt,
                        "gloss_translation": r_txt,
                        "translation_source": "gloss",
                        "tokens": [],
                        "zone": r.get("zone", "HUD"),
                        "box": r.get("box"),
                        "norm_box": r.get("norm_box"),
                        "kind": r_kind,
                        "align": r.get("align", "left"),
                        "speaker": r.get("speaker", ""),
                    }
            blocks_result = self.nlp_analyzer.analyze_blocks(
                regions=kept_regions,
                profile_name=active_profile,
                reveal_all=reveal_flag,
            )
            blocks = list(blocks_result["blocks"])
            for idx, blk in enumerate(blocks):
                if idx < len(kept_regions):
                    reg = kept_regions[idx]
                    blk["kind"] = reg.get("kind", "hud")
                    blk["align"] = reg.get("align", "left")
                    if reg.get("speaker"):
                        blk["speaker"] = reg["speaker"]
            blocks.extend(stub_blocks.values())
        else:
            blocks_result = self.nlp_analyzer.analyze_blocks(
                regions=regions,
                profile_name=active_profile,
                reveal_all=reveal_flag,
            )
            blocks = blocks_result["blocks"]
            # Attach game-layout metadata (kind/align/speaker) from grouped regions onto blocks
            for idx, blk in enumerate(blocks):
                if idx < len(regions):
                    reg = regions[idx]
                    blk["kind"] = reg.get("kind", "hud")
                    blk["align"] = reg.get("align", "left")
                    if reg.get("speaker"):
                        blk["speaker"] = reg["speaker"]

        sig, sentence_set = self._compute_blocks_signature(blocks)

        # Enrich blocks with speaker English + DB / Live translation (fallback: gloss)
        live_calls = 0
        primary_idx = int(blocks_result.get("primary_block_index", 0))
        for blk in blocks:
            sentence = str(blk.get("sentence") or "")
            gloss_tr = format_key_prompts(str(blk.get("sentence_translation") or ""))
            blk["gloss_translation"] = gloss_tr

            speaker_jp = str(blk.get("speaker") or "").strip()
            speaker_en = self._lookup_speaker_en(speaker_jp, active_profile) if speaker_jp else ""
            blk["speaker"] = speaker_jp
            blk["speaker_en"] = speaker_en

            if blk.get("kind") != "dialogue" and not is_valid_hud_db_query(sentence):
                blk["display_translation"] = ""
                blk["translation_source"] = "noise"
                blk["sentence_translation"] = gloss_tr
                continue

            db_hit = self.translation_db.lookup(sentence, player_name=self.player_name)
            if db_hit:
                blk["display_translation"] = db_hit["translation"]
                blk["translation_source"] = db_hit["source"]
                blk["match_kind"] = db_hit["match_kind"]
                if db_hit.get("name_type"):
                    blk["name_type"] = db_hit["name_type"]
            elif self.translation_db.is_live_enabled() and live_calls < 3:
                live_calls += 1
                live_tr = self.translation_db.translate_live(sentence, speaker=speaker_en or speaker_jp)
                if live_tr:
                    blk["display_translation"] = format_key_prompts(live_tr)
                    blk["translation_source"] = "live"
                else:
                    blk["display_translation"] = gloss_tr
                    blk["translation_source"] = "gloss"
            else:
                blk["display_translation"] = gloss_tr
                blk["translation_source"] = "gloss"
            blk["sentence_translation"] = blk["display_translation"]

        primary_analysis = dict(blocks_result["primary_analysis"])
        if 0 <= primary_idx < len(blocks):
            pb = blocks[primary_idx]
            primary_analysis["speaker"] = pb.get("speaker", "")
            primary_analysis["speaker_en"] = pb.get("speaker_en", "")
            primary_analysis["display_translation"] = pb.get("display_translation", "")
            primary_analysis["sentence_translation"] = pb.get("display_translation", "")
            primary_analysis["gloss_translation"] = pb.get("gloss_translation", "")
            primary_analysis["translation_source"] = pb.get("translation_source", "gloss")
        else:
            primary_analysis.setdefault("translation_source", "gloss")

        cap_dict = capture_region.to_dict() if capture_region is not None else None
        if capture_region is not None and capture_region.mode in ("window", "dialogue_band"):
            overlay_rect = self.overlay_hud.get_monitor()
        else:
            overlay_rect = mon

        db_loaded = bool(self.translation_db.get_status().get("loaded"))
        cover_blocks: List[Dict[str, Any]] = []
        for blk in blocks:
            src_kind = str(blk.get("translation_source") or "gloss").lower()
            if src_kind == "noise":
                continue
            if not self.overlay_hud.show_speaker:
                if blk.get("kind") == "speaker":
                    continue
                if blk.get("kind") != "dialogue" and (
                    str(blk.get("name_type") or "").lower() in ("character", "char", "npc", "person", "speaker")
                    or self.translation_db.is_character_name(str(blk.get("sentence") or ""))
                ):
                    continue
            if db_loaded and self.overlay_db_only:
                if src_kind not in ("override", "db", "live", "live_cache"):
                    continue
            elif db_loaded and src_kind == "gloss":
                if len(re.findall(r"[A-Za-z]", str(blk.get("display_translation") or ""))) < 2:
                    continue
            if blk.get("kind") != "dialogue" and not re.search(
                r"[A-Za-z]", str(blk.get("display_translation") or "")
            ):
                continue
            cover_blocks.append(blk)

        dialogue_settling = False
        if source == "auto_watch" and self.wait_for_dialogue_settle:
            cover_blocks, dialogue_settling = self._apply_dialogue_settle(cover_blocks, time.monotonic())
            if dialogue_settling:
                self.capture_manager.request_settle_recheck(delay_sec=1.15)
        elif source != "auto_watch":
            with self._lock:
                self._pending_dialogue_text = ""
                self._pending_dialogue_since = 0.0
                self._pending_dialogue_last_seen = 0.0
                self._last_shown_dialogue_jp = ""
                self._last_shown_dialogue_en = ""
                self._last_active_dialogue_cover = None
                self._last_active_dialogue_ts = 0.0

        import copy as _copy

        pre_nudge_covers = build_overlay_covers(
            blocks=cover_blocks,
            capture_region=cap_dict,
            monitor=overlay_rect,
            show_hud_covers=self.overlay_hud.show_hud_covers,
            show_speaker=self.overlay_hud.show_speaker,
            font_scale=self.overlay_hud.font_scale,
            placement=self.overlay_hud.placement,
            apply_overlap_resolution=False,
        )
        mon_size = (
            int(overlay_rect.get("width", 1920)),
            int(overlay_rect.get("height", 1080)),
        )
        src_by_jp = {
            str(b.get("sentence") or ""): str(b.get("translation_source") or "gloss").lower()
            for b in cover_blocks
        }
        stabilized_pre = self.scene_learner.stabilize_covers(
            game_key,
            [_copy.copy(c) for c in pre_nudge_covers],
            mon_size[0],
            mon_size[1],
        )
        cover_sources: List[str] = [
            src_by_jp.get(cov.source_jp, "gloss") for cov in stabilized_pre
        ]

        if source == "auto_watch":
            if frame_change >= 0.45:
                self.sticky_tracker.clear()
            # Pass un-nudged covers so overlap resolution runs ONCE inside merge_with_new
            covers, preserved = self.sticky_tracker.merge_with_new(
                image=image,
                new_covers=stabilized_pre,
                new_sources=cover_sources,
                monitor_size=mon_size,
                frame_change=frame_change,
            )
            if preserved:
                with self._lock:
                    self._sticky_preserved += preserved
        else:
            self.sticky_tracker.clear()
            covers = resolve_cover_overlaps(stabilized_pre, mon_size[0], mon_size[1])
            preserved = 0

        import copy as _dlg_copy

        now_mono = time.monotonic()
        dlg_cov = next((c for c in covers if c.kind == "dialogue"), None)
        with self._lock:
            prev_dlg_cov = self._last_active_dialogue_cover
            prev_dlg_ts = self._last_active_dialogue_ts

        if dlg_cov is not None and prev_dlg_cov is not None and dlg_cov.text == prev_dlg_cov.text:
            if (
                abs(dlg_cov.x - prev_dlg_cov.x) <= 12
                and abs(dlg_cov.y - prev_dlg_cov.y) <= 12
                and abs(dlg_cov.w - prev_dlg_cov.w) <= 16
                and abs(dlg_cov.h - prev_dlg_cov.h) <= 14
            ):
                dlg_cov.x = prev_dlg_cov.x
                dlg_cov.y = prev_dlg_cov.y
                dlg_cov.w = prev_dlg_cov.w
                dlg_cov.h = prev_dlg_cov.h
                dlg_cov.norm_x = prev_dlg_cov.norm_x
                dlg_cov.norm_y = prev_dlg_cov.norm_y
                dlg_cov.norm_w = prev_dlg_cov.norm_w
                dlg_cov.norm_h = prev_dlg_cov.norm_h
        elif (
            source == "auto_watch"
            and dlg_cov is None
            and not dialogue_settling
            and prev_dlg_cov is not None
            and (now_mono - prev_dlg_ts) <= 1.8
        ):
            bottom_jp_chars = 0
            has_bottom_ocr = False
            for r in (raw_regions or []):
                nb_r = r.get("norm_box")
                b_r = r.get("box")
                if isinstance(nb_r, dict):
                    ry = float(nb_r.get("y", 0.0))
                    rx = float(nb_r.get("x", 0.0))
                    rw = float(nb_r.get("w", 0.0))
                elif isinstance(b_r, list) and len(b_r) >= 4:
                    rx = float(b_r[0]) / max(1.0, float(mon_size[0]))
                    ry = float(b_r[1]) / max(1.0, float(mon_size[1]))
                    rw = float(b_r[2]) / max(1.0, float(mon_size[0]))
                else:
                    continue
                if ry < 0.72:
                    continue
                has_bottom_ocr = True
                r_txt = str(r.get("text") or "").strip()
                rcx = rx + rw / 2.0
                if len(r_txt) <= 8 and 0.35 <= rcx <= 0.65 and ry < 0.82:
                    continue
                bottom_jp_chars += len(re.findall(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]", r_txt))
            if has_bottom_ocr and bottom_jp_chars <= 5:
                restored_dlg = _dlg_copy.copy(prev_dlg_cov)
                covers = [
                    c
                    for c in covers
                    if not (
                        c.kind == "hud"
                        and c.y >= mon_size[1] * 0.75
                        and len(re.sub(r"\s+", "", str(c.source_jp or ""))) <= 3
                    )
                ]
                covers.append(restored_dlg)
                dlg_cov = restored_dlg

        cover_dicts = [c.to_dict() for c in covers]
        covers_changed = self.overlay_hud.update_covers(covers)

        with self._lock:
            if dlg_cov is not None:
                self._last_shown_dialogue_jp = re.sub(r"\s+", "", str(dlg_cov.source_jp or ""))
                self._last_shown_dialogue_en = str(dlg_cov.text or "").strip().lower()
                if prev_dlg_cov is None or dlg_cov is not prev_dlg_cov:
                    if not (
                        prev_dlg_cov is not None
                        and source == "auto_watch"
                        and dlg_cov.source_jp == prev_dlg_cov.source_jp
                        and dlg_cov.text == prev_dlg_cov.text
                        and not any(
                            b.get("kind") == "dialogue" for b in cover_blocks
                        )
                    ):
                        self._last_active_dialogue_cover = _dlg_copy.copy(dlg_cov)
                        self._last_active_dialogue_ts = now_mono
            elif not dialogue_settling:
                self._last_shown_dialogue_jp = ""
                self._last_shown_dialogue_en = ""
                self._last_active_dialogue_cover = None
                self._last_active_dialogue_ts = 0.0

        if pre_nudge_covers and not dialogue_settling:
            pre_obs_sources = [src_by_jp.get(c.source_jp, "gloss") for c in pre_nudge_covers]
            self.scene_learner.observe(game_key, pre_nudge_covers, pre_obs_sources)

        if (
            source == "auto_watch"
            and covers
            and len(pre_nudge_covers) >= 3
            and not dialogue_settling
            and not any(c.kind == "dialogue" for c in covers)
        ):
            self.menu_recall.remember(image, covers, blocks, primary_idx, primary_analysis)

        if self.session_recorder.is_recording():
            auto_stop = self.session_recorder.record_event(
                image=image,
                source=source,
                raw_regions=raw_regions,
                regions=regions,
                overlay_covers=cover_dicts,
                overlay_rect=overlay_rect,
                ocr_ms=float(ocr_result.get("processing_ms") or 0.0),
                sticky_kept=preserved,
                menu_recall_hit=False,
                dialogue_settling=dialogue_settling,
                resource_stats=self.get_resource_stats(),
            )
            if auto_stop:
                threading.Thread(target=self._auto_stop_recording, daemon=True).start()

        if covers and covers_changed:
            cov_preview = " | ".join(
                f"({c.x},{c.y},{c.w}x{c.h}):{c.text[:18]}" for c in covers[:3]
            )
            _LOG.info(
                "Overlay covers=%d (sticky_kept=%d, db_only=%s) rect=(%s,%s,%sx%s) [%s].",
                len(covers),
                preserved,
                self.overlay_db_only,
                overlay_rect.get("left", 0),
                overlay_rect.get("top", 0),
                overlay_rect.get("width", 0),
                overlay_rect.get("height", 0),
                cov_preview,
            )

        cap_id = uuid.uuid4().hex[:10]
        ts = time.time()
        current_lines = self._update_live_feeds(
            blocks,
            {c.source_jp for c in covers},
            cap_id,
            ts,
        )
        payload = {
            "capture_id": cap_id,
            "timestamp": ts,
            "source": source,
            "image_data_url": image_data_url or ("" if source == "auto_watch" else encode_image_data_url(image)),
            "ocr": ocr_result,
            "analysis": primary_analysis,
            "primary_block_index": primary_idx,
            "blocks": blocks,
            "block_count": len(blocks),
            "overlay_covers": cover_dicts,
            "current_screen_lines": current_lines,
        }
        bcast_sig = f"{sig}|{len(covers)}|{primary_analysis.get('display_translation', '')}"
        skip_broadcast = False
        with self._lock:
            if (
                source == "auto_watch"
                and not covers_changed
                and bcast_sig == self._last_broadcast_sig
                and self.latest_capture is not None
            ):
                skip_broadcast = True
            else:
                self._last_broadcast_sig = bcast_sig
            self.latest_capture = payload
            self._last_capture_region = capture_region
            self._last_debug_frame = {
                "timestamp": ts,
                "image": image,
                "raw_regions": raw_regions,
                "regions": regions,
                "blocks": blocks,
                "overlay_covers": cover_dicts,
                "overlay_rect": dict(overlay_rect),
            }
            if sig and not dialogue_settling:
                self._last_autowatch_signature = sig
                self._last_autowatch_sentences = sentence_set
        if not skip_broadcast:
            self.schedule_broadcast({"type": "capture_update", "payload": payload})
        return payload

    def get_last_debug_frame(self) -> Optional[Dict[str, Any]]:
        """Return a shallow snapshot of the latest processed frame for on-demand Bug Snapshot."""
        with self._lock:
            if not self._last_debug_frame:
                return None
            return dict(self._last_debug_frame)

    def handle_save_bug_snapshot(self) -> Dict[str, Any]:
        """Save a privacy-redacted Bug Snapshot ZIP directly into logs/."""
        frame = self.get_last_debug_frame()
        if frame is None:
            raise ApiError(404, "No captured frame yet. Run a capture or enable Auto-Watch first.")
        out_path, filename = save_debug_snapshot_to_logs(
            self.handle_status(),
            frame,
            redact_uid=self.redact_uid_in_snapshots,
            redact_player=self.redact_player_in_snapshots,
            player_name=self.player_name,
        )
        _LOG.info("Saved Bug Snapshot to %s", out_path)
        return {
            "saved": True,
            "filename": filename,
            "path": str(out_path),
            "uid_redacted": self.redact_uid_in_snapshots,
            "player_redacted": self.redact_player_in_snapshots,
        }

    def _trigger_bug_snapshot_hotkey(self) -> None:
        try:
            info = self.handle_save_bug_snapshot()
            self.schedule_broadcast({"type": "snapshot_saved", "payload": info})
        except ApiError as exc:
            _LOG.warning("Bug Snapshot hotkey skipped: %s", exc.detail)
        except Exception as exc:
            _LOG.exception("Bug Snapshot hotkey failed: %s", exc)

    def get_resource_stats(self, force: bool = False) -> Dict[str, Any]:
        worker_pid = get_winrt_worker_pid()
        extra = [worker_pid] if worker_pid else []
        return self.resource_monitor.sample(extra_pids=extra, force=force)

    def has_active_ui_or_grace(self, grace_sec: float = 3.5) -> bool:
        """Option 1 Auto-Quit guard: stay alive while UI connected, restarting, or within F5 reload grace."""
        with self._lock:
            if not self.auto_quit_on_window_close or self._restart_requested:
                return True
            if not self._ever_had_ui_client:
                return True
            if self.ws_clients:
                return True
            return (time.monotonic() - self._last_ui_disconnect_ts) < max(0.5, float(grace_sec))

    def _on_live_log_entry(self, entry: Dict[str, Any]) -> None:
        """Forward log entries over WebSocket ONLY when at least one Live Console client subscribed."""
        if self.event_loop is None or not self.log_ws_clients:
            return
        try:
            asyncio.run_coroutine_threadsafe(
                self._broadcast_log_entry({"type": "log_entry", "payload": entry}),
                self.event_loop,
            )
        except RuntimeError:
            pass

    async def _broadcast_log_entry(self, message: Dict[str, Any]) -> None:
        stale: List[WebSocket] = []
        for ws in list(self.log_ws_clients):
            try:
                await ws.send_json(message)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.log_ws_clients.discard(ws)

    def handle_start_recording(self) -> Dict[str, Any]:
        status = self.session_recorder.start()
        _LOG.info("Flight Recorder started (max %ds / %d keyframes).", status["max_duration_sec"], status["max_keyframes"])
        self.schedule_broadcast({"type": "recording_status", "payload": status})
        return status

    def handle_stop_recording(self) -> Dict[str, Any]:
        if not self.session_recorder.is_recording():
            return {
                "saved": False,
                "status": self.session_recorder.get_status(),
                "detail": "Not currently recording.",
            }
        info = self.session_recorder.stop_and_save(
            logs_dir=LOGS_DIR,
            version=APP_VERSION,
            status_snapshot=self.handle_status(),
            player_name=self.player_name,
            redact_uid=self.redact_uid_in_snapshots,
            redact_player=self.redact_player_in_snapshots,
        )
        info["saved"] = True
        info["status"] = self.session_recorder.get_status()
        _LOG.info(
            "Flight Recorder saved %s (%d keyframes, %d events, %.1fs).",
            info["filename"],
            info["keyframes"],
            info["events"],
            info["duration_sec"],
        )
        self.schedule_broadcast({"type": "recording_saved", "payload": info})
        return info

    def handle_shrink_recording(self, filename: Optional[str] = None) -> Dict[str, Any]:
        target: Optional[Path] = None
        if filename:
            raw_name = str(filename).strip()
            if (
                "/" in raw_name
                or "\\" in raw_name
                or ".." in raw_name
                or not re.fullmatch(r"lexilens-session-[0-9A-Za-z._-]+\.zip", raw_name)
            ):
                raise ApiError(400, "Invalid recording filename.")
            cand = (LOGS_DIR / raw_name).resolve()
            try:
                cand.relative_to(LOGS_DIR.resolve())
            except ValueError as exc:
                raise ApiError(400, "Invalid recording path.") from exc
            target = cand
        try:
            info = shrink_session_zip(
                target,
                logs_dir=LOGS_DIR,
                player_name=self.player_name,
                redact_uid=self.redact_uid_in_snapshots,
                redact_player=self.redact_player_in_snapshots,
            )
        except FileNotFoundError as exc:
            raise ApiError(404, str(exc)) from exc
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        _LOG.info(
            "Shrunk recording %s -> %s (%.1f MB -> %.1f MB, -%.1f%%).",
            info["source_filename"],
            info["filename"],
            info["original_bytes"] / (1024.0 * 1024.0),
            info["size_bytes"] / (1024.0 * 1024.0),
            info["saved_percent"],
        )
        return info

    def _auto_stop_recording(self) -> None:
        try:
            if self.session_recorder.is_recording():
                self.handle_stop_recording()
        except Exception as exc:
            _LOG.warning("Auto-stop recording failed: %s", exc)

    def _trigger_record_toggle_hotkey(self) -> None:
        try:
            if self.session_recorder.is_recording():
                self.handle_stop_recording()
            else:
                self.handle_start_recording()
        except Exception as exc:
            _LOG.exception("Record hotkey failed: %s", exc)

    def handle_create_shortcut(self, location: str = "desktop") -> Dict[str, Any]:
        """Create a LexiLens.lnk shortcut pointing directly to PSF-signed pythonw.exe (Windows only)."""
        if sys.platform != "win32":
            return {
                "ok": False,
                "message": "Shortcut creation is only available on Windows 11.",
            }
        try:
            app_root = APP_DATA_ROOT.resolve()
            pyw = app_root / ".tools" / "psf-python" / "pythonw.exe"
            target_exe = str(pyw if pyw.exists() else Path(sys.executable))
            script_path = str(app_root / "desktop_app.py")
            if location == "folder":
                lnk_path = app_root / "LexiLens.lnk"
            else:
                desktop = Path(os.environ.get("USERPROFILE") or Path.home()) / "Desktop"
                lnk_path = desktop / "LexiLens.lnk"
            ps_cmd = (
                "$ws = New-Object -ComObject WScript.Shell; "
                f"$sc = $ws.CreateShortcut('{str(lnk_path).replace(chr(39), chr(39)*2)}'); "
                f"$sc.TargetPath = '{target_exe.replace(chr(39), chr(39)*2)}'; "
                f"$sc.Arguments = '\"{script_path.replace(chr(39), chr(39)*2)}\"'; "
                f"$sc.WorkingDirectory = '{str(app_root).replace(chr(39), chr(39)*2)}'; "
                "$sc.Description = 'LexiLens — Windowless Game Companion'; "
                "$sc.Save()"
            )
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
                check=True,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return {
                "ok": True,
                "path": str(lnk_path),
                "message": f"Created shortcut: {lnk_path}",
            }
        except Exception as exc:
            return {"ok": False, "message": f"Could not create shortcut: {exc}"}

    _DLG_DONE_PUNCT = ("。", "！", "？", "!", "?", "…", "‥", "」", "』", ")", "）", "~", "～", ".")
    _DLG_TAIL_NOISE_RE = re.compile(r"[・,、\-_=+ー`'\"》〉>\]）】\d]+$")

    def _apply_dialogue_settle(
        self,
        cover_blocks: List[Dict[str, Any]],
        now: float,
    ) -> Tuple[List[Dict[str, Any]], bool]:
        """Hold incomplete fading/typing dialogue lines until complete, settled, or timeout."""
        dlg_blocks = [b for b in cover_blocks if b.get("kind") == "dialogue"]
        if not dlg_blocks:
            with self._lock:
                # Tolerate transient noisy OCR frames without wiping the pending settle timer
                if self._pending_dialogue_last_seen <= 0.0 or (now - self._pending_dialogue_last_seen) >= 1.5:
                    self._pending_dialogue_text = ""
                    self._pending_dialogue_since = 0.0
                    self._pending_dialogue_last_seen = 0.0
            return cover_blocks, False

        primary_dlg = max(dlg_blocks, key=lambda b: len(str(b.get("sentence") or "")))
        norm_txt = re.sub(r"\s+", "", str(primary_dlg.get("sentence") or ""))
        dlg_en = str(primary_dlg.get("display_translation") or primary_dlg.get("sentence_translation") or "").strip().lower()
        with self._lock:
            self._pending_dialogue_last_seen = now
            shown_jp = self._last_shown_dialogue_jp
            shown_en = self._last_shown_dialogue_en
        already_shown = (
            (bool(dlg_en) and dlg_en == shown_en)
            or (len(norm_txt) >= 4 and bool(shown_jp) and (norm_txt in shown_jp or shown_jp.startswith(norm_txt)))
        )
        if already_shown:
            with self._lock:
                self._pending_dialogue_text = ""
                self._pending_dialogue_since = 0.0
            return cover_blocks, False

        src_kind = str(primary_dlg.get("translation_source") or "gloss").lower()
        match_kind = str(primary_dlg.get("match_kind") or "")
        tail_clean = self._DLG_TAIL_NOISE_RE.sub("", norm_txt)
        has_terminal_punct = (
            norm_txt.endswith(self._DLG_DONE_PUNCT)
            or norm_txt.endswith("・・")
            or (bool(tail_clean) and (tail_clean.endswith(self._DLG_DONE_PUNCT) or tail_clean.endswith("・・")))
        )
        is_full_db_match = src_kind in ("override", "db", "live", "live_cache") and match_kind != "prefix"
        is_complete = (
            (is_full_db_match and (len(norm_txt) >= 12 or has_terminal_punct))
            or (not is_full_db_match and len(norm_txt) >= 7 and has_terminal_punct and match_kind != "prefix")
        )
        if is_complete:
            with self._lock:
                self._pending_dialogue_text = ""
                self._pending_dialogue_since = 0.0
            return cover_blocks, False

        timeout_sec = 0.75 if (len(norm_txt) <= 6 and has_terminal_punct) else 1.1
        with self._lock:
            pending_txt = self._pending_dialogue_text
            pending_since = self._pending_dialogue_since

            if not pending_txt:
                self._pending_dialogue_text = norm_txt
                self._pending_dialogue_since = now
                self.sticky_tracker.clear_kind("dialogue")
                self.sticky_tracker.clear_dialogue_band()
                _LOG.info("Dialogue fade-in settle: waiting on incomplete line (%d chars).", len(norm_txt))
                return [b for b in cover_blocks if b.get("kind") != "dialogue"], True

            is_similar_stable = (
                len(norm_txt) <= len(pending_txt)
                and difflib.SequenceMatcher(None, norm_txt, pending_txt).ratio() >= 0.72
            )
            if norm_txt == pending_txt or (now - pending_since) >= timeout_sec or is_similar_stable:
                self._pending_dialogue_text = ""
                self._pending_dialogue_since = 0.0
                return cover_blocks, False

            self._pending_dialogue_text = norm_txt
            self.sticky_tracker.clear_kind("dialogue")
            _LOG.info("Dialogue fade-in settle: text still growing (%d -> %d chars).", len(pending_txt), len(norm_txt))
            return [b for b in cover_blocks if b.get("kind") != "dialogue"], True

    def _on_desktop_capture(self, image: Any, region: CaptureRegion, source: str) -> None:
        self.process_image_pipeline(image=image, source=source, capture_region=region)

    def schedule_broadcast(self, message: Dict[str, Any]) -> None:
        if self.event_loop is None or not self.ws_clients:
            return
        try:
            asyncio.run_coroutine_threadsafe(self._broadcast(message), self.event_loop)
        except RuntimeError:
            pass

    async def _broadcast(self, message: Dict[str, Any]) -> None:
        stale: List[WebSocket] = []
        for ws in list(self.ws_clients):
            try:
                await ws.send_json(message)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.ws_clients.discard(ws)

    # ---- Shared route handlers ----

    def handle_status(self) -> Dict[str, Any]:
        return {
            "app": "LexiLens",
            "version": APP_VERSION,
            "can_restart": self.supports_app_lifecycle(),
            "language": DEFAULT_LANGUAGE,
            "supported_languages": list(SUPPORTED_LANGUAGES),
            "active_profile": self.active_profile,
            "reveal_all_default": self.reveal_all_default,
            "capture": self.capture_manager.get_status(),
            "ocr": self.ocr_engine.get_engine_status(),
            "profiles": self.glossary_manager.list_profiles(),
            "hud": self.handle_hud_status(),
            "resources": self.get_resource_stats(),
            "recording": self.session_recorder.get_status(),
            "simulator_presets": {
                key: {"label": val["label"], "profile": val["profile"], "text": val["text"]}
                for key, val in SIMULATOR_PRESETS.items()
            },
        }

    def handle_hud_status(self) -> Dict[str, Any]:
        target = self.resolve_window_state()
        cap_status = self.capture_manager.get_status()
        ov_status = self.overlay_hud.get_status()
        with self._lock:
            current_lines = list(self.current_screen_lines)
            feed = list(self.recent_live_lines)
            recall_hits = self._recall_hits
        return {
            "version": APP_VERSION,
            "can_restart": self.supports_app_lifecycle(),
            "overlay": ov_status,
            "game_preset": self.hud_game_preset,
            "scan_mode": self.hud_scan_mode,
            "player_name": self.player_name,
            "window_mode": self.window_mode,
            "pause_on_unfocused": self.pause_on_unfocused,
            "overlay_db_only": self.overlay_db_only,
            "wait_for_dialogue_settle": self.wait_for_dialogue_settle,
            "redact_uid_in_snapshots": self.redact_uid_in_snapshots,
            "redact_player_in_snapshots": self.redact_player_in_snapshots,
            "auto_quit_on_window_close": self.auto_quit_on_window_close,
            "performance_mode": self.performance_mode,
            "resources": self.get_resource_stats(),
            "recording": self.session_recorder.get_status(),
            "sticky_cover_count": self.sticky_tracker.count(),
            "menu_recall_count": self.menu_recall.count(),
            "recall_hits": recall_hits,
            "window_target": target,
            "live_session_active": bool(ov_status["enabled"] or cap_status["auto_watch_enabled"]),
            "auto_watch_enabled": bool(cap_status["auto_watch_enabled"]),
            "auto_watch_interval": cap_status["auto_watch_interval"],
            "current_screen_lines": current_lines,
            "recent_live_lines": feed,
            "learning": self.word_progress.get_summary(),
            "scene_layout": self.scene_learner.get_summary(self._active_scene_game_key()),
            "presets": list_presets_summary(),
            "translation_db": self.translation_db.get_status(),
            "monitors": self.capture_manager.get_monitors(),
        }

    def handle_list_windows(self) -> Dict[str, Any]:
        open_wins = list_open_windows()
        target = self.resolve_window_state(windows=open_wins)
        matched_win = target.get("window") or {}
        win_sig = (
            f"{target.get('mode')}:{target.get('status')}:"
            f"{matched_win.get('process_name')}:{matched_win.get('width')}x{matched_win.get('height')}"
        )
        if win_sig != self._last_logged_windows_sig:
            self._last_logged_windows_sig = win_sig
            matched_desc = (
                f"{matched_win.get('process_name')} ({matched_win.get('width')}x{matched_win.get('height')})"
                if matched_win.get("process_name")
                else "none"
            )
            _LOG.info(
                "Window target [%s/%s]: matched=%s (%d desktop windows).",
                target.get("mode"),
                target.get("status"),
                matched_desc,
                len(open_wins),
            )
        return {
            "windows": [w.to_dict() for w in open_wins],
            "target": target,
            "window_mode": self.window_mode,
            "pause_on_unfocused": self.pause_on_unfocused,
        }

    def handle_set_window_target(self, data: Dict[str, Any]) -> Dict[str, Any]:
        if "mode" in data and data["mode"] is not None:
            mode = str(data["mode"]).strip().lower()
            if mode not in ("auto", "manual", "monitor"):
                raise ApiError(400, "mode must be 'auto', 'manual', or 'monitor'.")
            self.window_mode = mode
        if "pause_on_unfocused" in data and data["pause_on_unfocused"] is not None:
            self.pause_on_unfocused = bool(data["pause_on_unfocused"])

        if self.window_mode == "manual":
            hwnd = data.get("hwnd")
            self.selected_window_hwnd = int(hwnd) if hwnd else None
            self.selected_window_title = str(data.get("title") or "").strip()
            self.selected_window_process = str(data.get("process_name") or "").strip()
            if self.selected_window_hwnd and (not self.selected_window_title and not self.selected_window_process):
                match = next((w for w in list_open_windows() if w.hwnd == self.selected_window_hwnd), None)
                if match:
                    self.selected_window_title = match.title
                    self.selected_window_process = match.process_name
        elif self.window_mode == "auto":
            self.selected_window_hwnd = None

        self.capture_manager.reset_change_state()
        self.sticky_tracker.clear()
        self.menu_recall.clear()
        with self._lock:
            self._last_autowatch_signature = ""
            self._last_autowatch_sentences = set()
            self._pending_dialogue_text = ""
            self._pending_dialogue_since = 0.0
            self._last_shown_dialogue_jp = ""
            self._last_shown_dialogue_en = ""
        self._save_hud_settings()
        target = self.resolve_window_state()
        self.overlay_hud.set_temporarily_hidden(target["mode"] != "monitor" and not target["active"])
        status = self.handle_hud_status()
        self.schedule_broadcast({"type": "hud_status", "payload": status})
        return {"target": target, "hud": status}

    def handle_live_session(self, data: Dict[str, Any]) -> Dict[str, Any]:
        active = bool(data.get("active", False))
        interval = float(data.get("interval_sec") or self.capture_manager._auto_watch_interval or 0.8)
        interval = max(0.5, min(10.0, interval))

        if "game_preset" in data and data["game_preset"] is not None:
            preset_id = str(data["game_preset"]).strip()
            self.hud_game_preset = preset_id if preset_id in ("generic", "azur-promilia") else "generic"
        if "scan_mode" in data and data["scan_mode"] is not None:
            self.hud_scan_mode = "dialogue" if str(data["scan_mode"]).strip().lower() == "dialogue" else "all"
        if "window_mode" in data and data["window_mode"] in ("auto", "manual", "monitor"):
            self.window_mode = str(data["window_mode"])

        target = self.resolve_window_state()
        mon = dict(target["window"]) if target.get("window") else self._get_target_monitor()

        if active:
            self.overlay_hud.configure(enabled=True, monitor=mon)
            self.overlay_hud.set_temporarily_hidden(target["mode"] != "monitor" and not target["active"])
            self.capture_manager.reset_change_state()
            with self._lock:
                self._last_autowatch_signature = ""
                self._last_autowatch_sentences = set()
                self._pending_dialogue_text = ""
                self._pending_dialogue_since = 0.0
                self._last_shown_dialogue_jp = ""
                self._last_shown_dialogue_en = ""
            cap_res = self.capture_manager.set_auto_watch(True, interval_sec=interval)
            self._reproject_latest_covers()
            warning = cap_res.get("warning")
        else:
            self.overlay_hud.configure(enabled=False)
            self.capture_manager.set_auto_watch(False)
            self.sticky_tracker.clear()
            with self._lock:
                self._pending_dialogue_text = ""
                self._pending_dialogue_since = 0.0
                self._last_shown_dialogue_jp = ""
                self._last_shown_dialogue_en = ""
            warning = None

        self._save_hud_settings()
        status = self.handle_hud_status()
        if warning:
            status["warning"] = warning
        self.schedule_broadcast({"type": "hud_status", "payload": status})
        return status

    def handle_configure_overlay(self, data: Dict[str, Any]) -> Dict[str, Any]:
        invalidate = False
        if "game_preset" in data and data["game_preset"] is not None:
            preset_id = str(data["game_preset"]).strip()
            get_preset(preset_id)  # validates fallback
            self.hud_game_preset = preset_id if preset_id in ("generic", "azur-promilia") else "generic"
            self._preset_explicit = True
            self.capture_manager.reset_change_state()
            invalidate = True
        if "scan_mode" in data and data["scan_mode"] is not None:
            mode = str(data["scan_mode"]).strip().lower()
            self.hud_scan_mode = "dialogue" if mode == "dialogue" else "all"
            self.capture_manager.reset_change_state()
            invalidate = True
        if "auto_watch_interval" in data and data["auto_watch_interval"] is not None:
            self.capture_manager.set_auto_watch_interval(float(data["auto_watch_interval"]))
        elif "interval_sec" in data and data["interval_sec"] is not None:
            self.capture_manager.set_auto_watch_interval(float(data["interval_sec"]))
        if "overlay_db_only" in data and data["overlay_db_only"] is not None:
            self.overlay_db_only = bool(data["overlay_db_only"])
            invalidate = True
        if "wait_for_dialogue_settle" in data and data["wait_for_dialogue_settle"] is not None:
            self.wait_for_dialogue_settle = bool(data["wait_for_dialogue_settle"])
            invalidate = True
        if "redact_uid_in_snapshots" in data and data["redact_uid_in_snapshots"] is not None:
            self.redact_uid_in_snapshots = bool(data["redact_uid_in_snapshots"])
        if "redact_player_in_snapshots" in data and data["redact_player_in_snapshots"] is not None:
            self.redact_player_in_snapshots = bool(data["redact_player_in_snapshots"])
        if "player_name" in data and data["player_name"] is not None:
            self.player_name = str(data["player_name"]).strip()[:48]
        if any(k in data for k in ("style", "placement", "font_scale", "show_speaker", "show_hud_covers")):
            invalidate = True

        if invalidate:
            self.sticky_tracker.clear()
            self.menu_recall.clear()
            with self._lock:
                self._last_autowatch_signature = ""
                self._last_autowatch_sentences = set()
                self._pending_dialogue_text = ""
                self._pending_dialogue_since = 0.0
                self._pending_dialogue_last_seen = 0.0
                self._last_shown_dialogue_jp = ""
                self._last_shown_dialogue_en = ""

        target_mon_idx = data.get("monitor_index")
        mon = self._get_target_monitor(int(target_mon_idx) if target_mon_idx is not None else None)

        self.overlay_hud.configure(
            enabled=data.get("enabled"),
            style=data.get("style"),
            placement=data.get("placement"),
            opacity=data.get("opacity"),
            font_scale=data.get("font_scale"),
            monitor_index=int(target_mon_idx) if target_mon_idx is not None else None,
            show_speaker=data.get("show_speaker"),
            show_hud_covers=data.get("show_hud_covers"),
            monitor=mon,
        )
        self._save_hud_settings()
        covers = self._reproject_latest_covers()
        status = self.handle_hud_status()
        status["overlay_covers"] = covers
        self.schedule_broadcast({"type": "hud_status", "payload": status})
        return status

    def handle_db_sync(
        self,
        url: Optional[str] = None,
        game: Optional[str] = None,
        lang: str = "en",
    ) -> Dict[str, Any]:
        preset = get_preset(self.hud_game_preset)
        target_game = (game or preset.get("game_slug") or "azur-promilia").strip()
        target_url = (url or "").strip() or str(preset.get("database_index_url") or "")
        if not target_url:
            # Default to Azur Promilia official folder if generic preset selected
            target_url = str(get_preset("azur-promilia").get("database_index_url") or "")
            if target_game == "generic":
                target_game = "azur-promilia"
        try:
            result = self.translation_db.download_and_install_db(
                url=target_url,
                game=target_game,
                lang=(lang or "en").strip(),
            )
            self.sticky_tracker.clear()
            self.menu_recall.clear()
            self.schedule_broadcast({"type": "hud_status", "payload": self.handle_hud_status()})
            return result
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        except Exception as exc:
            raise ApiError(500, f"Translation database sync failed: {exc}") from exc

    def handle_db_upload(self, raw_bytes: bytes, filename: str = "custom.sqlite") -> Dict[str, Any]:
        try:
            result = self.translation_db.install_uploaded_db(raw_bytes=raw_bytes, filename=filename)
            self.sticky_tracker.clear()
            self.menu_recall.clear()
            self.schedule_broadcast({"type": "hud_status", "payload": self.handle_hud_status()})
            return result
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        except Exception as exc:
            raise ApiError(500, f"Failed to import SQLite database: {exc}") from exc

    def handle_configure_translator(self, data: Dict[str, Any]) -> Dict[str, Any]:
        try:
            cfg = self.translation_db.configure_live_translator(
                provider=str(data.get("provider") or "none"),
                base_url=str(data.get("base_url") or "http://127.0.0.1:11434/v1"),
                model=str(data.get("model") or "gemma3:4b"),
                api_key=data.get("api_key"),
                timeout_sec=float(data.get("timeout_sec") or 6.0),
                clear_api_key=bool(data.get("clear_api_key", False)),
            )
            return {"translator": cfg, "hud": self.handle_hud_status()}
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc

    def handle_import_game_glossary(
        self,
        preset_id: Optional[str] = None,
        activate: bool = True,
    ) -> Dict[str, Any]:
        target_preset = (preset_id or "").strip() or (
            self.hud_game_preset if self.hud_game_preset != "generic" else "azur-promilia"
        )
        try:
            result = import_preset_glossary(
                preset_id=target_preset,
                glossary_manager=self.glossary_manager,
                romaji_fn=self._to_romaji,
            )
            if activate:
                self.active_profile = result["profile_name"]
            return {
                **result,
                "active_profile": self.active_profile,
                "profiles": self.glossary_manager.list_profiles(),
            }
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc

    def handle_save_override(self, data: Dict[str, Any]) -> Dict[str, Any]:
        src = str(data.get("source_text") or "").strip()
        if not src:
            raise ApiError(400, "source_text is required.")
        delete_flag = bool(data.get("delete", False))
        try:
            if delete_flag:
                self.translation_db.delete_user_override(src)
                new_hit = self.translation_db.lookup(src, player_name=self.player_name)
                new_tr = new_hit["translation"] if new_hit else ""
                new_src = new_hit["source"] if new_hit else "gloss"
            else:
                tr = str(data.get("translation") or "").strip()
                if not tr:
                    raise ApiError(400, "translation is required when saving an override.")
                self.translation_db.save_user_override(src, tr)
                new_tr = format_key_prompts(tr)
                new_src = "override"
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc

        self.sticky_tracker.clear()
        self.menu_recall.clear()

        norm_target = re.sub(r"\s+", "", src)
        with self._lock:
            for coll in (self.current_screen_lines, self.recent_live_lines):
                for entry in coll:
                    if re.sub(r"\s+", "", str(entry.get("sentence") or "")) == norm_target:
                        entry["display_translation"] = new_tr or str((entry.get("block") or {}).get("gloss_translation") or "")
                        entry["translation_source"] = new_src
                        entry["match_kind"] = "override" if new_src == "override" else ""
                        if isinstance(entry.get("block"), dict):
                            entry["block"]["display_translation"] = entry["display_translation"]
                            entry["block"]["translation_source"] = new_src
            if self.latest_capture and isinstance(self.latest_capture.get("blocks"), list):
                for blk in self.latest_capture["blocks"]:
                    if re.sub(r"\s+", "", str(blk.get("sentence") or "")) == norm_target:
                        blk["display_translation"] = new_tr or str(blk.get("gloss_translation") or "")
                        blk["sentence_translation"] = blk["display_translation"]
                        blk["translation_source"] = new_src
        self._reproject_latest_covers()
        hud = self.handle_hud_status()
        self.schedule_broadcast({"type": "hud_status", "payload": hud})
        return {"ok": True, "source_text": src, "hud": hud}

    def handle_learning_progress(self) -> Dict[str, Any]:
        return self.word_progress.get_summary()

    def handle_set_known_word(self, data: Dict[str, Any]) -> Dict[str, Any]:
        word = str(data.get("word") or "").strip()
        if not word:
            raise ApiError(400, "word is required.")
        known = bool(data.get("known", True))
        try:
            summary = self.word_progress.set_known(word, known=known)
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        return summary

    def handle_update_check(self) -> Dict[str, Any]:
        return check_for_update(current_version=APP_VERSION)

    def handle_update_apply(self) -> Dict[str, Any]:
        try:
            return download_and_apply_update(app_root=APP_DATA_ROOT, current_version=APP_VERSION)
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        except Exception as exc:
            raise ApiError(500, f"In-place update failed: {exc}") from exc

    def set_lifecycle_callback(self, callback: Optional[Callable[[str], None]]) -> None:
        self._lifecycle_callback = callback

    def supports_app_lifecycle(self) -> bool:
        return self._lifecycle_callback is not None

    def handle_app_restart(self, data: Dict[str, Any]) -> Dict[str, Any]:
        mode = str(data.get("mode") or "restart").strip().lower()
        if mode not in ("restart", "close"):
            raise ApiError(400, "mode must be 'restart' or 'close'.")
        cb = self._lifecycle_callback
        if cb is None:
            return {
                "ok": False,
                "supported": False,
                "mode": mode,
                "detail": "Auto-restart/close is available when launched via Start-LexiLens.bat or desktop_app.py.",
            }
        if mode == "restart":
            with self._lock:
                self._restart_requested = True
        timer = threading.Timer(0.25, cb, args=(mode,))
        timer.daemon = True
        timer.start()
        return {"ok": True, "supported": True, "mode": mode}

    def handle_set_active_profile(self, profile_name: str) -> Dict[str, Any]:
        try:
            profile = self.glossary_manager.get_profile(profile_name)
        except (FileNotFoundError, ValueError) as exc:
            raise ApiError(404, str(exc)) from exc
        self.active_profile = profile["profile_name"]
        return {"active_profile": self.active_profile}

    def handle_analyze(
        self,
        text: str,
        profile: str = "general",
        reveal_all: bool = False,
        language: str = DEFAULT_LANGUAGE,
    ) -> Dict[str, Any]:
        try:
            analyzer = LanguageAnalyzerRegistry.get_analyzer(
                language, glossary_manager=self.glossary_manager
            )
        except UnsupportedLanguageError as exc:
            raise ApiError(400, str(exc)) from exc

        try:
            return analyzer.analyze_sentence(
                text=text,
                profile_name=profile or self.active_profile,
                reveal_all=reveal_all,
            )
        except FileNotFoundError as exc:
            raise ApiError(404, str(exc)) from exc

    def handle_ocr_bytes(
        self,
        raw_bytes: bytes,
        profile: Optional[str] = None,
        reveal_all: bool = False,
        source: str = "upload",
    ) -> Dict[str, Any]:
        if not raw_bytes:
            raise ApiError(400, "Uploaded image file is empty.")
        try:
            image = open_image_bytes(raw_bytes)
        except Exception as exc:
            raise ApiError(400, f"Invalid image file: {exc}") from exc
        return self.process_image_pipeline(
            image=image,
            profile=profile,
            reveal_all=reveal_all,
            source=source,
        )

    def handle_ocr_base64(
        self,
        image_base64: str,
        profile: str = "general",
        reveal_all: bool = False,
        source: str = "clipboard",
    ) -> Dict[str, Any]:
        payload_str = image_base64.strip()
        if "," in payload_str and payload_str.startswith("data:"):
            payload_str = payload_str.split(",", 1)[1]
        try:
            raw_bytes = base64.b64decode(payload_str)
        except Exception as exc:
            raise ApiError(400, f"Invalid base64 image payload: {exc}") from exc
        return self.handle_ocr_bytes(raw_bytes, profile=profile, reveal_all=reveal_all, source=source)

    def handle_fullscreen(
        self,
        monitor_index: int = 1,
        profile: Optional[str] = None,
    ) -> Dict[str, Any]:
        try:
            img, region = self.capture_manager.capture_full_monitor(
                monitor_index=monitor_index,
                source="fullscreen_capture",
                invoke_callback=False,
            )
            return self.process_image_pipeline(
                image=img,
                profile=profile,
                source="fullscreen_capture",
                capture_region=region,
            )
        except RuntimeError as exc:
            raise ApiError(409, str(exc)) from exc

    def handle_recapture(self, profile: Optional[str] = None) -> Dict[str, Any]:
        try:
            resolved = self._resolve_auto_watch_region()
            region = (resolved.get("region") if isinstance(resolved, dict) else resolved) or self.capture_manager.load_last_region()
            if region is None:
                img, region = self.capture_manager.capture_full_monitor(
                    monitor_index=1,
                    source="manual_recapture",
                    invoke_callback=False,
                )
            else:
                img = self.capture_manager.capture_region(region)
            return self.process_image_pipeline(
                image=img,
                profile=profile,
                source="manual_recapture",
                capture_region=region,
            )
        except RuntimeError as exc:
            raise ApiError(409, str(exc)) from exc

    def handle_snip(self) -> Dict[str, Any]:
        if not self.capture_manager.has_display():
            raise ApiError(
                409,
                "Desktop snipping requires an active graphical display. "
                "Use Ctrl+V paste, image upload, or Full-Screen Game preset.",
            )
        threading.Thread(target=self.capture_manager.open_snip_overlay, daemon=True).start()
        return {"started": True, "message": "Snipping overlay opened across virtual desktop."}

    def handle_simulate(
        self,
        preset_key: str = "fullscreen_game",
        text: Optional[str] = None,
        profile: Optional[str] = None,
        reveal_all: bool = False,
    ) -> Dict[str, Any]:
        preset = SIMULATOR_PRESETS.get(preset_key, SIMULATOR_PRESETS["fullscreen_game"])
        active_profile = profile or preset["profile"] or self.active_profile
        kind = preset.get("kind", "dialogue")

        if kind == "fullscreen_sample" and SAMPLE_FULLSCREEN_PATH.exists():
            raw_bytes = SAMPLE_FULLSCREEN_PATH.read_bytes()
            img = open_image_bytes(raw_bytes)
            img.info["lexilens_regions_json"] = json.dumps(SAMPLE_FULLSCREEN_REGIONS, ensure_ascii=False)
            png_bytes = raw_bytes
        elif kind == "fullscreen_live":
            img, png_bytes = generate_sample_fullscreen_hud_image()
        else:
            dialogue_text = (text or preset["text"]).strip()
            img, png_bytes = generate_sample_dialogue_image(
                text=dialogue_text,
                style=preset.get("style", "jrpg"),
                speaker=preset.get("speaker", "MONITOR 1"),
            )

        b64 = base64.b64encode(png_bytes).decode("ascii")
        data_url = f"data:image/png;base64,{b64}"
        return self.process_image_pipeline(
            image=img,
            profile=active_profile,
            reveal_all=reveal_all,
            source=f"monitor1:{preset_key}",
            image_data_url=data_url,
        )

    def handle_create_profile(
        self,
        profile_name: str,
        display_name: str = "",
        description: str = "",
    ) -> Dict[str, Any]:
        try:
            created = self.glossary_manager.create_profile(
                profile_name=profile_name,
                display_name=display_name,
                description=description,
                language=DEFAULT_LANGUAGE,
            )
            self.active_profile = created["profile_name"]
            return created
        except FileExistsError as exc:
            raise ApiError(409, str(exc)) from exc
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc

    def handle_get_glossary(self, profile_name: str) -> Dict[str, Any]:
        try:
            data = self.glossary_manager.get_profile(profile_name)
            merged = self.glossary_manager.get_merged_terms(profile_name)
            return {**data, "merged_term_count": len(merged)}
        except FileNotFoundError as exc:
            raise ApiError(404, str(exc)) from exc
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc

    def handle_add_term(
        self,
        profile_name: str,
        surface: str,
        meaning: str,
        reading: str = "",
        romaji: str = "",
        pos: str = "glossary",
        notes: str = "",
    ) -> Dict[str, Any]:
        try:
            r_val = reading.strip() or surface.strip()
            rom_val = romaji.strip() or self._to_romaji(r_val)
            entry = self.glossary_manager.add_term(
                profile_name=profile_name,
                surface=surface,
                reading=r_val,
                romaji=rom_val,
                meaning=meaning,
                pos=pos,
                notes=notes,
            )
            return {"term": entry.to_dict()}
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc

    def handle_delete_term(self, profile_name: str, surface: str) -> Dict[str, Any]:
        if not self.glossary_manager.delete_term(profile_name, surface):
            raise ApiError(404, f"Term '{surface}' not found in '{profile_name}'.")
        return {"deleted": True, "profile": profile_name, "surface": surface}

    def handle_tts(self, text: str, lang: str = DEFAULT_LANGUAGE) -> Response:
        if not (text or "").strip():
            raise ApiError(400, "Query parameter 'text' cannot be empty.")
        try:
            engine = TTSEngineRegistry.get_engine(lang, cache_dir=BASE_DIR / "data" / "tts_cache")
            audio_bytes, media_type, engine_used = engine.synthesize(text)
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        return Response(
            content=audio_bytes,
            media_type=media_type,
            headers={"X-TTS-Engine": engine_used, "Cache-Control": "public, max-age=86400"},
        )

    def handle_save_vocab(self, data: Dict[str, Any]) -> Dict[str, Any]:
        try:
            saved = self.quiz_manager.save_word(
                surface=str(data.get("surface") or ""),
                base_form=str(data.get("base_form") or ""),
                reading=str(data.get("reading") or ""),
                romaji=str(data.get("romaji") or ""),
                meaning=str(data.get("meaning") or ""),
                source_sentence=str(data.get("source_sentence") or ""),
                game_profile=str(data.get("game_profile") or "general"),
                pos=str(data.get("pos") or "noun"),
            )
            return {"item": saved}
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc

    def handle_delete_vocab(self, vocab_id: str) -> Dict[str, Any]:
        if not self.quiz_manager.delete_word(vocab_id):
            raise ApiError(404, f"Vocabulary item '{vocab_id}' not found.")
        return {"deleted": True, "id": vocab_id}

    def handle_export_anki(self, profile: Optional[str] = None) -> Response:
        csv_content = self.quiz_manager.export_anki_csv(profile=profile)
        suffix = f"_{profile}" if profile and profile.lower() != "all" else "_all"
        filename = f"lexilens_anki{suffix}.csv"
        return Response(
            content=csv_content.encode("utf-8-sig"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    def handle_review_quiz(self, vocab_id: str, quality: int) -> Dict[str, Any]:
        try:
            updated = self.quiz_manager.record_review(vocab_id, quality)
            return {"card": updated}
        except KeyError as exc:
            raise ApiError(404, str(exc)) from exc
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc


runtime = CompanionRuntime()


@asynccontextmanager
async def lifespan(_app: Any):
    runtime.event_loop = asyncio.get_running_loop()
    hotkeys_flag = os.environ.get(
        "LEXILENS_ENABLE_HOTKEYS", os.environ.get("YOMILENS_ENABLE_HOTKEYS", "1")
    )
    if hotkeys_flag == "1":
        runtime.capture_manager.start_hotkeys()
    try:
        yield
    finally:
        runtime.capture_manager.set_auto_watch(False)
        runtime.capture_manager.stop_hotkeys()
        runtime.overlay_hud.stop()


async def _ws_live_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    with runtime._lock:
        runtime.ws_clients.add(websocket)
        runtime._ever_had_ui_client = True
    try:
        if runtime.latest_capture is not None:
            await websocket.send_json(
                {"type": "capture_update", "payload": runtime.latest_capture}
            )
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_json({"type": "pong"})
            elif msg == "logs:subscribe":
                runtime.log_ws_clients.add(websocket)
            elif msg == "logs:unsubscribe":
                runtime.log_ws_clients.discard(websocket)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        runtime.log_ws_clients.discard(websocket)
        with runtime._lock:
            runtime.ws_clients.discard(websocket)
            if not runtime.ws_clients:
                runtime._last_ui_disconnect_ts = time.monotonic()


def _create_starlette_app() -> Starlette:
    """Pure-Python Starlette ASGI app (zero pydantic_core unsigned .pyd dependencies)."""

    def _err(exc: ApiError) -> JSONResponse:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

    async def index(_req: Request) -> Response:
        index_path = UI_DIR / "index.html"
        if not index_path.exists():
            return JSONResponse({"detail": "UI index.html not found."}, status_code=404)
        return FileResponse(index_path, headers=_NO_CACHE_HEADERS)

    async def status(_req: Request) -> JSONResponse:
        return JSONResponse(
            runtime.handle_status(),
            headers={"Access-Control-Allow-Origin": "*", **_NO_CACHE_HEADERS},
        )

    async def set_profile(req: Request) -> JSONResponse:
        body = await req.json()
        try:
            return JSONResponse(runtime.handle_set_active_profile(str(body.get("profile") or "")))
        except ApiError as exc:
            return _err(exc)

    async def analyze(req: Request) -> JSONResponse:
        body = await req.json()
        try:
            return JSONResponse(
                runtime.handle_analyze(
                    text=str(body.get("text") or ""),
                    profile=str(body.get("profile") or "general"),
                    reveal_all=bool(body.get("reveal_all", False)),
                    language=str(body.get("language") or DEFAULT_LANGUAGE),
                )
            )
        except ApiError as exc:
            return _err(exc)

    async def ocr_upload(req: Request) -> JSONResponse:
        form = await req.form()
        upload = form.get("file")
        if upload is None:
            return JSONResponse({"detail": "Missing file upload."}, status_code=400)
        raw_bytes = await upload.read()
        profile = form.get("profile")
        reveal_all = str(form.get("reveal_all", "false")).lower() in {"1", "true", "yes"}
        source = str(form.get("source") or "upload")
        try:
            return JSONResponse(
                runtime.handle_ocr_bytes(
                    raw_bytes=raw_bytes,
                    profile=str(profile) if profile else None,
                    reveal_all=reveal_all,
                    source=source,
                )
            )
        except ApiError as exc:
            return _err(exc)

    async def ocr_base64(req: Request) -> JSONResponse:
        body = await req.json()
        try:
            return JSONResponse(
                runtime.handle_ocr_base64(
                    image_base64=str(body.get("image_base64") or ""),
                    profile=str(body.get("profile") or "general"),
                    reveal_all=bool(body.get("reveal_all", False)),
                    source=str(body.get("source") or "clipboard"),
                )
            )
        except ApiError as exc:
            return _err(exc)

    async def cap_latest(_req: Request) -> JSONResponse:
        return JSONResponse({"latest": runtime.latest_capture})

    async def cap_region(req: Request) -> JSONResponse:
        body = await req.json()
        region = CaptureRegion(
            left=int(body["left"]),
            top=int(body["top"]),
            width=max(10, int(body["width"])),
            height=max(10, int(body["height"])),
            monitor_index=int(body.get("monitor_index", 1)),
            dpi_scale=float(body.get("dpi_scale", 1.0)),
            mode=str(body.get("mode", "region")),
        )
        saved = runtime.capture_manager.save_last_region(region)
        return JSONResponse({"region": saved.to_dict()})

    async def cap_fullscreen(req: Request) -> JSONResponse:
        mon = int(req.query_params.get("monitor_index", "1"))
        prof = req.query_params.get("profile")
        try:
            return JSONResponse(runtime.handle_fullscreen(monitor_index=mon, profile=prof))
        except ApiError as exc:
            return _err(exc)

    async def cap_recapture(req: Request) -> JSONResponse:
        prof = req.query_params.get("profile")
        try:
            return JSONResponse(runtime.handle_recapture(profile=prof))
        except ApiError as exc:
            return _err(exc)

    async def cap_snip(_req: Request) -> JSONResponse:
        try:
            return JSONResponse(runtime.handle_snip())
        except ApiError as exc:
            return _err(exc)

    async def cap_autowatch(req: Request) -> JSONResponse:
        body = await req.json()
        res = runtime.capture_manager.set_auto_watch(
            enabled=bool(body.get("enabled", False)),
            interval_sec=float(body.get("interval_sec", 0.8)),
        )
        runtime._save_hud_settings()
        return JSONResponse(res)

    async def cap_simulate(req: Request) -> JSONResponse:
        body = await req.json()
        return JSONResponse(
            runtime.handle_simulate(
                preset_key=str(body.get("preset") or "fullscreen_game"),
                text=body.get("text"),
                profile=body.get("profile"),
                reveal_all=bool(body.get("reveal_all", False)),
            )
        )

    async def glossaries_root(req: Request) -> JSONResponse:
        if req.method == "GET":
            return JSONResponse({"profiles": runtime.glossary_manager.list_profiles()})
        body = await req.json()
        try:
            return JSONResponse(
                runtime.handle_create_profile(
                    profile_name=str(body.get("profile_name") or ""),
                    display_name=str(body.get("display_name") or ""),
                    description=str(body.get("description") or ""),
                )
            )
        except ApiError as exc:
            return _err(exc)

    async def glossary_detail(req: Request) -> JSONResponse:
        prof = req.path_params["profile_name"]
        try:
            return JSONResponse(runtime.handle_get_glossary(prof))
        except ApiError as exc:
            return _err(exc)

    async def glossary_add_term(req: Request) -> JSONResponse:
        prof = req.path_params["profile_name"]
        body = await req.json()
        try:
            return JSONResponse(
                runtime.handle_add_term(
                    profile_name=prof,
                    surface=str(body.get("surface") or ""),
                    meaning=str(body.get("meaning") or ""),
                    reading=str(body.get("reading") or ""),
                    romaji=str(body.get("romaji") or ""),
                    pos=str(body.get("pos") or "glossary"),
                    notes=str(body.get("notes") or ""),
                )
            )
        except ApiError as exc:
            return _err(exc)

    async def glossary_del_term(req: Request) -> JSONResponse:
        prof = req.path_params["profile_name"]
        surface = req.path_params["surface"]
        try:
            return JSONResponse(runtime.handle_delete_term(prof, surface))
        except ApiError as exc:
            return _err(exc)

    async def tts_endpoint(req: Request) -> Response:
        text = req.query_params.get("text", "")
        lang = req.query_params.get("lang", DEFAULT_LANGUAGE)
        try:
            return runtime.handle_tts(text, lang)
        except ApiError as exc:
            return _err(exc)

    async def vocab_root(req: Request) -> JSONResponse:
        if req.method == "GET":
            items = runtime.quiz_manager.get_vocab(
                profile=req.query_params.get("profile"),
                search=req.query_params.get("search"),
            )
            return JSONResponse({"items": items, "count": len(items)})
        body = await req.json()
        try:
            return JSONResponse(runtime.handle_save_vocab(body))
        except ApiError as exc:
            return _err(exc)

    async def vocab_del(req: Request) -> JSONResponse:
        try:
            return JSONResponse(runtime.handle_delete_vocab(req.path_params["vocab_id"]))
        except ApiError as exc:
            return _err(exc)

    async def vocab_export(req: Request) -> Response:
        return runtime.handle_export_anki(profile=req.query_params.get("profile"))

    async def quiz_cards(req: Request) -> JSONResponse:
        due_only = req.query_params.get("due_only", "false").lower() in {"1", "true", "yes"}
        cards = runtime.quiz_manager.get_quiz_queue(
            profile=req.query_params.get("profile"),
            due_only=due_only,
        )
        return JSONResponse({"cards": cards, "count": len(cards)})

    async def quiz_review(req: Request) -> JSONResponse:
        body = await req.json()
        try:
            return JSONResponse(
                runtime.handle_review_quiz(
                    vocab_id=str(body.get("vocab_id") or ""),
                    quality=int(body.get("quality", 0)),
                )
            )
        except ApiError as exc:
            return _err(exc)

    async def logs_endpoint(req: Request) -> JSONResponse:
        raw_lines = req.query_params.get("lines", "200")
        try:
            tail_lines = int(raw_lines)
        except ValueError:
            tail_lines = 200
        tail_lines = max(1, min(tail_lines, 2000))
        return JSONResponse(read_logs(tail_lines=tail_lines))

    async def overlay_page(_req: Request) -> Response:
        ov_path = UI_DIR / "overlay.html"
        if not ov_path.exists():
            return JSONResponse({"detail": "UI overlay.html not found."}, status_code=404)
        return FileResponse(ov_path, headers=_NO_CACHE_HEADERS)

    async def hud_status(_req: Request) -> JSONResponse:
        return JSONResponse(runtime.handle_hud_status())

    async def hud_overlay(req: Request) -> JSONResponse:
        body = await req.json()
        try:
            return JSONResponse(runtime.handle_configure_overlay(body))
        except ApiError as exc:
            return _err(exc)

    async def hud_db_sync(req: Request) -> JSONResponse:
        try:
            body = await req.json()
        except Exception:
            body = {}
        try:
            return JSONResponse(
                runtime.handle_db_sync(
                    url=body.get("url"),
                    game=body.get("game"),
                    lang=str(body.get("lang") or "en"),
                )
            )
        except ApiError as exc:
            return _err(exc)

    async def hud_db_upload(req: Request) -> JSONResponse:
        form = await req.form()
        upload = form.get("file")
        if upload is None:
            return JSONResponse({"detail": "Missing 'file' upload field."}, status_code=400)
        raw = await upload.read()
        fname = getattr(upload, "filename", None) or "custom.sqlite"
        try:
            return JSONResponse(runtime.handle_db_upload(raw, filename=str(fname)))
        except ApiError as exc:
            return _err(exc)

    async def hud_translator(req: Request) -> JSONResponse:
        body = await req.json()
        try:
            return JSONResponse(runtime.handle_configure_translator(body))
        except ApiError as exc:
            return _err(exc)

    async def hud_import_glossary(req: Request) -> JSONResponse:
        try:
            body = await req.json()
        except Exception:
            body = {}
        try:
            return JSONResponse(
                runtime.handle_import_game_glossary(
                    preset_id=body.get("preset_id"),
                    activate=bool(body.get("activate", True)),
                )
            )
        except ApiError as exc:
            return _err(exc)

    async def hud_windows(_req: Request) -> JSONResponse:
        return JSONResponse(runtime.handle_list_windows())

    async def hud_set_window(req: Request) -> JSONResponse:
        body = await req.json()
        try:
            return JSONResponse(runtime.handle_set_window_target(body))
        except ApiError as exc:
            return _err(exc)

    async def hud_live_session(req: Request) -> JSONResponse:
        body = await req.json()
        try:
            return JSONResponse(runtime.handle_live_session(body))
        except ApiError as exc:
            return _err(exc)

    async def hud_save_override(req: Request) -> JSONResponse:
        body = await req.json()
        try:
            return JSONResponse(runtime.handle_save_override(body))
        except ApiError as exc:
            return _err(exc)

    async def learning_progress(_req: Request) -> JSONResponse:
        return JSONResponse(runtime.handle_learning_progress())

    async def learning_set_known(req: Request) -> JSONResponse:
        body = await req.json()
        try:
            return JSONResponse(runtime.handle_set_known_word(body))
        except ApiError as exc:
            return _err(exc)

    async def app_update_check(_req: Request) -> JSONResponse:
        return JSONResponse(runtime.handle_update_check())

    async def app_update_apply(_req: Request) -> JSONResponse:
        try:
            return JSONResponse(runtime.handle_update_apply())
        except ApiError as exc:
            return _err(exc)

    async def app_restart(req: Request) -> JSONResponse:
        try:
            body = await req.json()
        except Exception:
            body = {}
        try:
            return JSONResponse(runtime.handle_app_restart(body))
        except ApiError as exc:
            return _err(exc)

    async def logs_summary(_req: Request) -> JSONResponse:
        return JSONResponse(
            {
                "summary": build_diagnostics_summary(
                    runtime.handle_status(),
                    redact_uid=runtime.redact_uid_in_snapshots,
                    redact_player=runtime.redact_player_in_snapshots,
                    player_name=runtime.player_name,
                ),
                "logs_dir": str(LOGS_DIR),
            },
            headers=_NO_CACHE_HEADERS,
        )

    async def logs_bundle(_req: Request) -> Response:
        zip_bytes, filename = build_diagnostics_zip(
            runtime.handle_status(),
            redact_uid=runtime.redact_uid_in_snapshots,
            redact_player=runtime.redact_player_in_snapshots,
            player_name=runtime.player_name,
        )
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                **_NO_CACHE_HEADERS,
            },
        )

    async def logs_snapshot(_req: Request) -> Response:
        frame = runtime.get_last_debug_frame()
        if frame is None:
            return JSONResponse(
                {"detail": "No captured frame yet. Run a capture or enable Auto-Watch first."},
                status_code=404,
                headers=_NO_CACHE_HEADERS,
            )
        zip_bytes, filename = build_debug_snapshot_zip(
            runtime.handle_status(),
            frame,
            redact_uid=runtime.redact_uid_in_snapshots,
            redact_player=runtime.redact_player_in_snapshots,
            player_name=runtime.player_name,
        )
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                **_NO_CACHE_HEADERS,
            },
        )

    async def logs_snapshot_save(_req: Request) -> JSONResponse:
        try:
            return JSONResponse(runtime.handle_save_bug_snapshot(), headers=_NO_CACHE_HEADERS)
        except ApiError as exc:
            return _err(exc)

    async def logs_open_folder(_req: Request) -> JSONResponse:
        opened, message = open_logs_folder()
        return JSONResponse({"opened": opened, "path": str(LOGS_DIR), "message": message})

    async def logs_live(req: Request) -> JSONResponse:
        try:
            lim = max(1, min(400, int(req.query_params.get("lines", "200"))))
        except ValueError:
            lim = 200
        return JSONResponse(
            {"entries": get_live_log_entries(limit=lim), "resources": runtime.get_resource_stats()},
            headers=_NO_CACHE_HEADERS,
        )

    async def logs_live_clear(_req: Request) -> JSONResponse:
        clear_live_log_entries()
        return JSONResponse({"cleared": True}, headers=_NO_CACHE_HEADERS)

    async def resources_status(_req: Request) -> JSONResponse:
        return JSONResponse(runtime.get_resource_stats(), headers=_NO_CACHE_HEADERS)

    async def _json_body(req: Request) -> Dict[str, Any]:
        try:
            raw = await req.body()
            if not raw or not raw.strip():
                return {}
            data = json.loads(raw.decode("utf-8", errors="replace"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    async def app_create_shortcut(req: Request) -> JSONResponse:
        body = await _json_body(req)
        loc = str((body or {}).get("location") or "desktop").strip().lower()
        return JSONResponse(runtime.handle_create_shortcut(location=loc), headers=_NO_CACHE_HEADERS)

    async def recording_start(_req: Request) -> JSONResponse:
        return JSONResponse(runtime.handle_start_recording(), headers=_NO_CACHE_HEADERS)

    async def recording_stop(_req: Request) -> JSONResponse:
        return JSONResponse(runtime.handle_stop_recording(), headers=_NO_CACHE_HEADERS)

    async def recording_shrink(req: Request) -> JSONResponse:
        body = await _json_body(req)
        fname = (body or {}).get("filename") if isinstance(body, dict) else None
        try:
            return JSONResponse(runtime.handle_shrink_recording(filename=fname), headers=_NO_CACHE_HEADERS)
        except ApiError as exc:
            return _err(exc)

    async def recording_download(req: Request) -> Response:
        raw_name = str(req.path_params.get("filename") or "")
        if (
            "/" in raw_name
            or "\\" in raw_name
            or ".." in raw_name
            or not re.fullmatch(r"lexilens-session-[0-9A-Za-z._-]+\.zip", raw_name)
        ):
            return JSONResponse({"detail": "Invalid recording filename."}, status_code=400)
        fpath = (LOGS_DIR / raw_name).resolve()
        try:
            fpath.relative_to(LOGS_DIR.resolve())
        except ValueError:
            return JSONResponse({"detail": "Invalid recording path."}, status_code=400)
        if not fpath.exists():
            return JSONResponse({"detail": "Recording file not found."}, status_code=404)
        return FileResponse(
            fpath,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{raw_name}"',
                **_NO_CACHE_HEADERS,
            },
        )

    routes: List[Any] = [
        Route("/", index, methods=["GET"]),
        Route("/overlay", overlay_page, methods=["GET"]),
        Route("/api/status", status, methods=["GET"]),
        Route("/api/resources", resources_status, methods=["GET"]),
        Route("/api/app/update-check", app_update_check, methods=["GET"]),
        Route("/api/app/update-apply", app_update_apply, methods=["POST"]),
        Route("/api/app/restart", app_restart, methods=["POST"]),
        Route("/api/app/create-shortcut", app_create_shortcut, methods=["POST"]),
        Route("/api/recording/start", recording_start, methods=["POST"]),
        Route("/api/recording/stop", recording_stop, methods=["POST"]),
        Route("/api/recording/shrink", recording_shrink, methods=["POST"]),
        Route("/api/recording/download/{filename}", recording_download, methods=["GET"]),
        Route("/api/hud/status", hud_status, methods=["GET"]),
        Route("/api/hud/windows", hud_windows, methods=["GET"]),
        Route("/api/hud/window", hud_set_window, methods=["POST"]),
        Route("/api/hud/live-session", hud_live_session, methods=["POST"]),
        Route("/api/hud/overlay", hud_overlay, methods=["POST"]),
        Route("/api/hud/override", hud_save_override, methods=["POST"]),
        Route("/api/hud/db/sync", hud_db_sync, methods=["POST"]),
        Route("/api/hud/db/upload", hud_db_upload, methods=["POST"]),
        Route("/api/hud/translator", hud_translator, methods=["POST"]),
        Route("/api/hud/import-game-glossary", hud_import_glossary, methods=["POST"]),
        Route("/api/learning/progress", learning_progress, methods=["GET"]),
        Route("/api/learning/known", learning_set_known, methods=["POST"]),
        Route("/api/profile/active", set_profile, methods=["POST"]),
        Route("/api/analyze", analyze, methods=["POST"]),
        Route("/api/ocr/upload", ocr_upload, methods=["POST"]),
        Route("/api/ocr/base64", ocr_base64, methods=["POST"]),
        Route("/api/capture/latest", cap_latest, methods=["GET"]),
        Route("/api/capture/region", cap_region, methods=["POST"]),
        Route("/api/capture/fullscreen", cap_fullscreen, methods=["POST"]),
        Route("/api/capture/recapture", cap_recapture, methods=["POST"]),
        Route("/api/capture/snip", cap_snip, methods=["POST"]),
        Route("/api/capture/autowatch", cap_autowatch, methods=["POST"]),
        Route("/api/capture/simulate", cap_simulate, methods=["POST"]),
        WebSocketRoute("/ws/live", _ws_live_endpoint),
        Route("/api/glossaries", glossaries_root, methods=["GET", "POST"]),
        Route("/api/glossaries/{profile_name}", glossary_detail, methods=["GET"]),
        Route("/api/glossaries/{profile_name}/terms", glossary_add_term, methods=["POST"]),
        Route("/api/glossaries/{profile_name}/terms/{surface}", glossary_del_term, methods=["DELETE"]),
        Route("/api/tts", tts_endpoint, methods=["GET"]),
        Route("/api/vocab", vocab_root, methods=["GET", "POST"]),
        Route("/api/vocab/export-anki", vocab_export, methods=["GET"]),
        Route("/api/vocab/{vocab_id}", vocab_del, methods=["DELETE"]),
        Route("/api/quiz/cards", quiz_cards, methods=["GET"]),
        Route("/api/quiz/review", quiz_review, methods=["POST"]),
        Route("/api/logs", logs_endpoint, methods=["GET"]),
        Route("/api/logs/live", logs_live, methods=["GET"]),
        Route("/api/logs/live/clear", logs_live_clear, methods=["POST"]),
        Route("/api/logs/summary", logs_summary, methods=["GET"]),
        Route("/api/logs/bundle", logs_bundle, methods=["GET"]),
        Route("/api/logs/snapshot", logs_snapshot, methods=["GET"]),
        Route("/api/logs/snapshot/save", logs_snapshot_save, methods=["POST"]),
        Route("/api/logs/open-folder", logs_open_folder, methods=["POST"]),
    ]
    if UI_DIR.exists():
        routes.append(Mount("/static", app=NoCacheStaticFiles(directory=str(UI_DIR)), name="static"))

    return Starlette(routes=routes, lifespan=lifespan)


if HAS_FASTAPI:
    class AnalyzeRequest(BaseModel):
        text: str = Field(..., description="Sentence to tokenize and analyze")
        profile: str = Field(default="general")
        reveal_all: bool = Field(default=False)
        language: str = Field(default=DEFAULT_LANGUAGE)

    class Base64OCRRequest(BaseModel):
        image_base64: str
        profile: str = Field(default="general")
        reveal_all: bool = Field(default=False)
        source: str = Field(default="clipboard")

    class RegionUpdateRequest(BaseModel):
        left: int
        top: int
        width: int = Field(..., ge=10)
        height: int = Field(..., ge=10)
        monitor_index: int = Field(default=1)
        dpi_scale: float = Field(default=1.0)
        mode: str = Field(default="region")

    class AutoWatchRequest(BaseModel):
        enabled: bool
        interval_sec: float = Field(default=0.8, ge=0.5, le=10.0)

    class SimulateCaptureRequest(BaseModel):
        preset: str = Field(default="fullscreen_game")
        text: Optional[str] = None
        profile: Optional[str] = None
        reveal_all: bool = Field(default=False)

    class CreateProfileRequest(BaseModel):
        profile_name: str
        display_name: str = Field(default="")
        description: str = Field(default="")

    class AddGlossaryTermRequest(BaseModel):
        surface: str
        reading: str = Field(default="")
        romaji: str = Field(default="")
        meaning: str
        pos: str = Field(default="glossary")
        notes: str = Field(default="")

    class SaveVocabRequest(BaseModel):
        surface: str
        base_form: str = Field(default="")
        reading: str = Field(default="")
        romaji: str = Field(default="")
        meaning: str
        pos: str = Field(default="noun")
        source_sentence: str = Field(default="")
        game_profile: str = Field(default="general")

    class QuizReviewRequest(BaseModel):
        vocab_id: str
        quality: int = Field(..., ge=0, le=5)

    class ActiveProfileRequest(BaseModel):
        profile: str

    class OverlayConfigRequest(BaseModel):
        enabled: Optional[bool] = None
        style: Optional[str] = None
        placement: Optional[str] = None
        opacity: Optional[float] = Field(default=None, ge=0.55, le=1.0)
        font_scale: Optional[float] = Field(default=None, ge=0.7, le=1.5)
        monitor_index: Optional[int] = Field(default=None, ge=1)
        show_speaker: Optional[bool] = None
        show_hud_covers: Optional[bool] = None
        overlay_db_only: Optional[bool] = None
        wait_for_dialogue_settle: Optional[bool] = None
        redact_uid_in_snapshots: Optional[bool] = None
        redact_player_in_snapshots: Optional[bool] = None
        auto_quit_on_window_close: Optional[bool] = None
        performance_mode: Optional[str] = None
        auto_watch_interval: Optional[float] = Field(default=None, ge=0.5, le=10.0)
        game_preset: Optional[str] = None
        scan_mode: Optional[str] = None
        player_name: Optional[str] = None

    class ShortcutRequest(BaseModel):
        location: str = Field(default="desktop")

    class DBSyncRequest(BaseModel):
        url: Optional[str] = None
        game: Optional[str] = None
        lang: str = Field(default="en")

    class TranslatorConfigRequest(BaseModel):
        provider: str = Field(default="none")
        base_url: str = Field(default="http://127.0.0.1:11434/v1")
        model: str = Field(default="gemma3:4b")
        api_key: Optional[str] = None
        timeout_sec: float = Field(default=6.0, ge=1.0, le=30.0)
        clear_api_key: bool = Field(default=False)

    class ImportGlossaryRequest(BaseModel):
        preset_id: Optional[str] = None
        activate: bool = Field(default=True)

    class WindowTargetRequest(BaseModel):
        mode: Optional[str] = None
        hwnd: Optional[int] = None
        title: Optional[str] = None
        process_name: Optional[str] = None
        pause_on_unfocused: Optional[bool] = None

    class LiveSessionRequest(BaseModel):
        active: bool
        interval_sec: Optional[float] = Field(default=None, ge=0.5, le=10.0)
        game_preset: Optional[str] = None
        scan_mode: Optional[str] = None
        window_mode: Optional[str] = None

    class OverrideRequest(BaseModel):
        source_text: str
        translation: str = Field(default="")
        delete: bool = Field(default=False)

    class KnownWordRequest(BaseModel):
        word: str
        known: bool = Field(default=True)

    class AppRestartRequest(BaseModel):
        mode: str = Field(default="restart")


def _create_fastapi_app() -> Any:
    fast = FastAPI(
        title="LexiLens API",
        description="Universal Game & Media Active-Recall Companion (Monitor 1 HUD Overlay -> Monitor 2)",
        version=APP_VERSION,
        lifespan=lifespan,
    )

    if UI_DIR.exists():
        fast.mount("/static", NoCacheStaticFiles(directory=str(UI_DIR)), name="static")

    def _raise_http(exc: ApiError) -> None:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @fast.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        index_path = UI_DIR / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="UI index.html not found.")
        return FileResponse(index_path, headers=_NO_CACHE_HEADERS)

    @fast.get("/api/status")
    def get_status() -> JSONResponse:
        return JSONResponse(
            runtime.handle_status(),
            headers={"Access-Control-Allow-Origin": "*", **_NO_CACHE_HEADERS},
        )

    @fast.post("/api/profile/active")
    def set_active_profile(req: ActiveProfileRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_set_active_profile(req.profile)
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/analyze")
    def analyze_sentence(req: AnalyzeRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_analyze(req.text, req.profile, req.reveal_all, req.language)
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/ocr/upload")
    async def ocr_upload(
        file: UploadFile = File(...),
        profile: Optional[str] = Form(default=None),
        reveal_all: bool = Form(default=False),
        source: str = Form(default="upload"),
    ) -> Dict[str, Any]:
        raw_bytes = await file.read()
        try:
            return runtime.handle_ocr_bytes(raw_bytes, profile=profile, reveal_all=reveal_all, source=source)
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/ocr/base64")
    def ocr_base64(req: Base64OCRRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_ocr_base64(req.image_base64, req.profile, req.reveal_all, req.source)
        except ApiError as exc:
            _raise_http(exc)

    @fast.get("/api/capture/latest")
    def get_latest_capture() -> Dict[str, Any]:
        return {"latest": runtime.latest_capture}

    @fast.post("/api/capture/region")
    def update_capture_region(req: RegionUpdateRequest) -> Dict[str, Any]:
        region = CaptureRegion(
            left=req.left,
            top=req.top,
            width=req.width,
            height=req.height,
            monitor_index=req.monitor_index,
            dpi_scale=req.dpi_scale,
            mode=req.mode,
        )
        return {"region": runtime.capture_manager.save_last_region(region).to_dict()}

    @fast.post("/api/capture/fullscreen")
    def trigger_fullscreen_capture(
        monitor_index: int = Query(default=1, ge=1),
        profile: Optional[str] = Query(default=None),
    ) -> Dict[str, Any]:
        try:
            return runtime.handle_fullscreen(monitor_index=monitor_index, profile=profile)
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/capture/recapture")
    def trigger_recapture(profile: Optional[str] = Query(default=None)) -> Dict[str, Any]:
        try:
            return runtime.handle_recapture(profile=profile)
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/capture/snip")
    def trigger_snip_overlay() -> Dict[str, Any]:
        try:
            return runtime.handle_snip()
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/capture/autowatch")
    def toggle_auto_watch(req: AutoWatchRequest) -> Dict[str, Any]:
        res = runtime.capture_manager.set_auto_watch(req.enabled, req.interval_sec)
        runtime._save_hud_settings()
        return res

    @fast.post("/api/capture/simulate")
    def simulate_monitor1_capture(req: SimulateCaptureRequest) -> Dict[str, Any]:
        return runtime.handle_simulate(req.preset, req.text, req.profile, req.reveal_all)

    fast.add_api_websocket_route("/ws/live", _ws_live_endpoint)

    @fast.get("/api/glossaries")
    def list_glossaries() -> Dict[str, Any]:
        return {"profiles": runtime.glossary_manager.list_profiles()}

    @fast.post("/api/glossaries")
    def create_glossary(req: CreateProfileRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_create_profile(req.profile_name, req.display_name, req.description)
        except ApiError as exc:
            _raise_http(exc)

    @fast.get("/api/glossaries/{profile_name}")
    def get_glossary(profile_name: str) -> Dict[str, Any]:
        try:
            return runtime.handle_get_glossary(profile_name)
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/glossaries/{profile_name}/terms")
    def add_glossary_term(profile_name: str, req: AddGlossaryTermRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_add_term(
                profile_name, req.surface, req.meaning, req.reading, req.romaji, req.pos, req.notes
            )
        except ApiError as exc:
            _raise_http(exc)

    @fast.delete("/api/glossaries/{profile_name}/terms/{surface}")
    def delete_glossary_term(profile_name: str, surface: str) -> Dict[str, Any]:
        try:
            return runtime.handle_delete_term(profile_name, surface)
        except ApiError as exc:
            _raise_http(exc)

    @fast.get("/api/tts")
    def synthesize_tts(
        text: str = Query(..., min_length=1),
        lang: str = Query(default=DEFAULT_LANGUAGE),
    ) -> Response:
        try:
            return runtime.handle_tts(text, lang)
        except ApiError as exc:
            _raise_http(exc)

    @fast.get("/api/vocab")
    def list_vocab(
        profile: Optional[str] = Query(default=None),
        search: Optional[str] = Query(default=None),
    ) -> Dict[str, Any]:
        items = runtime.quiz_manager.get_vocab(profile=profile, search=search)
        return {"items": items, "count": len(items)}

    @fast.post("/api/vocab")
    def save_vocab_word(req: SaveVocabRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_save_vocab(req.model_dump())
        except ApiError as exc:
            _raise_http(exc)

    @fast.delete("/api/vocab/{vocab_id}")
    def delete_vocab_word(vocab_id: str) -> Dict[str, Any]:
        try:
            return runtime.handle_delete_vocab(vocab_id)
        except ApiError as exc:
            _raise_http(exc)

    @fast.get("/api/vocab/export-anki")
    def export_anki(profile: Optional[str] = Query(default=None)) -> Response:
        return runtime.handle_export_anki(profile=profile)

    @fast.get("/api/quiz/cards")
    def get_quiz_cards(
        profile: Optional[str] = Query(default=None),
        due_only: bool = Query(default=False),
    ) -> Dict[str, Any]:
        cards = runtime.quiz_manager.get_quiz_queue(profile=profile, due_only=due_only)
        return {"cards": cards, "count": len(cards)}

    @fast.post("/api/quiz/review")
    def review_quiz_card(req: QuizReviewRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_review_quiz(req.vocab_id, req.quality)
        except ApiError as exc:
            _raise_http(exc)

    @fast.get("/api/logs")
    def get_logs(lines: int = 200) -> Dict[str, Any]:
        tail_lines = max(1, min(int(lines), 2000))
        return read_logs(tail_lines=tail_lines)

    @fast.get("/api/logs/summary")
    def get_logs_summary() -> Response:
        return JSONResponse(
            {
                "summary": build_diagnostics_summary(
                    runtime.handle_status(),
                    redact_uid=runtime.redact_uid_in_snapshots,
                    redact_player=runtime.redact_player_in_snapshots,
                    player_name=runtime.player_name,
                ),
                "logs_dir": str(LOGS_DIR),
            },
            headers=_NO_CACHE_HEADERS,
        )

    @fast.get("/api/logs/bundle")
    def get_logs_bundle() -> Response:
        zip_bytes, filename = build_diagnostics_zip(
            runtime.handle_status(),
            redact_uid=runtime.redact_uid_in_snapshots,
            redact_player=runtime.redact_player_in_snapshots,
            player_name=runtime.player_name,
        )
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                **_NO_CACHE_HEADERS,
            },
        )

    @fast.get("/api/logs/snapshot")
    def get_logs_snapshot() -> Response:
        frame = runtime.get_last_debug_frame()
        if frame is None:
            return JSONResponse(
                {"detail": "No captured frame yet. Run a capture or enable Auto-Watch first."},
                status_code=404,
                headers=_NO_CACHE_HEADERS,
            )
        zip_bytes, filename = build_debug_snapshot_zip(
            runtime.handle_status(),
            frame,
            redact_uid=runtime.redact_uid_in_snapshots,
            redact_player=runtime.redact_player_in_snapshots,
            player_name=runtime.player_name,
        )
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                **_NO_CACHE_HEADERS,
            },
        )

    @fast.post("/api/logs/snapshot/save")
    def post_logs_snapshot_save() -> Response:
        try:
            return JSONResponse(runtime.handle_save_bug_snapshot(), headers=_NO_CACHE_HEADERS)
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/logs/open-folder")
    def post_open_logs_folder() -> Dict[str, Any]:
        opened, message = open_logs_folder()
        return {"opened": opened, "path": str(LOGS_DIR), "message": message}

    @fast.get("/api/logs/live")
    def get_logs_live(lines: int = 200) -> Response:
        lim = max(1, min(400, int(lines)))
        return JSONResponse(
            {"entries": get_live_log_entries(limit=lim), "resources": runtime.get_resource_stats()},
            headers=_NO_CACHE_HEADERS,
        )

    @fast.post("/api/logs/live/clear")
    def post_logs_live_clear() -> Response:
        clear_live_log_entries()
        return JSONResponse({"cleared": True}, headers=_NO_CACHE_HEADERS)

    @fast.get("/api/resources")
    def get_resources() -> Response:
        return JSONResponse(runtime.get_resource_stats(), headers=_NO_CACHE_HEADERS)

    @fast.post("/api/app/create-shortcut")
    def post_create_shortcut(req: ShortcutRequest) -> Response:
        return JSONResponse(
            runtime.handle_create_shortcut(location=req.location),
            headers=_NO_CACHE_HEADERS,
        )

    @fast.post("/api/recording/start")
    def post_recording_start() -> Response:
        return JSONResponse(runtime.handle_start_recording(), headers=_NO_CACHE_HEADERS)

    @fast.post("/api/recording/stop")
    def post_recording_stop() -> Response:
        return JSONResponse(runtime.handle_stop_recording(), headers=_NO_CACHE_HEADERS)

    @fast.post("/api/recording/shrink")
    def post_recording_shrink(payload: Optional[Dict[str, Any]] = None) -> Response:
        fname = payload.get("filename") if isinstance(payload, dict) else None
        try:
            return JSONResponse(runtime.handle_shrink_recording(filename=fname), headers=_NO_CACHE_HEADERS)
        except ApiError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)

    @fast.get("/api/recording/download/{filename}")
    def get_recording_download(filename: str) -> Response:
        if (
            "/" in filename
            or "\\" in filename
            or ".." in filename
            or not re.fullmatch(r"lexilens-session-[0-9A-Za-z._-]+\.zip", filename)
        ):
            raise HTTPException(status_code=400, detail="Invalid recording filename.")
        fpath = (LOGS_DIR / filename).resolve()
        try:
            fpath.relative_to(LOGS_DIR.resolve())
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid recording path.")
        if not fpath.exists():
            raise HTTPException(status_code=404, detail="Recording file not found.")
        return FileResponse(
            fpath,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                **_NO_CACHE_HEADERS,
            },
        )

    @fast.get("/overlay")
    def serve_overlay() -> Response:
        ov_path = UI_DIR / "overlay.html"
        if not ov_path.exists():
            raise HTTPException(status_code=404, detail="UI overlay.html not found.")
        return FileResponse(ov_path, headers=_NO_CACHE_HEADERS)

    @fast.get("/api/hud/status")
    def get_hud_status() -> Dict[str, Any]:
        return runtime.handle_hud_status()

    @fast.get("/api/hud/windows")
    def get_hud_windows() -> Dict[str, Any]:
        return runtime.handle_list_windows()

    @fast.post("/api/hud/window")
    def set_hud_window_target(req: WindowTargetRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_set_window_target(req.model_dump(exclude_none=True))
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/hud/live-session")
    def toggle_live_session(req: LiveSessionRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_live_session(req.model_dump(exclude_none=True))
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/hud/overlay")
    def configure_hud_overlay(req: OverlayConfigRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_configure_overlay(req.model_dump(exclude_none=True))
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/hud/db/sync")
    def sync_translation_db(req: DBSyncRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_db_sync(url=req.url, game=req.game, lang=req.lang)
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/hud/db/upload")
    async def upload_translation_db(file: UploadFile = File(...)) -> Dict[str, Any]:
        raw = await file.read()
        try:
            return runtime.handle_db_upload(raw, filename=file.filename or "custom.sqlite")
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/hud/translator")
    def configure_live_translator(req: TranslatorConfigRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_configure_translator(req.model_dump())
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/hud/import-game-glossary")
    def import_game_glossary(req: ImportGlossaryRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_import_game_glossary(
                preset_id=req.preset_id,
                activate=req.activate,
            )
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/hud/override")
    def save_hud_override(req: OverrideRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_save_override(req.model_dump())
        except ApiError as exc:
            _raise_http(exc)

    @fast.get("/api/learning/progress")
    def get_learning_progress() -> Dict[str, Any]:
        return runtime.handle_learning_progress()

    @fast.post("/api/learning/known")
    def set_known_word(req: KnownWordRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_set_known_word(req.model_dump())
        except ApiError as exc:
            _raise_http(exc)

    @fast.get("/api/app/update-check")
    def app_update_check() -> Dict[str, Any]:
        return runtime.handle_update_check()

    @fast.post("/api/app/update-apply")
    def app_update_apply() -> Dict[str, Any]:
        try:
            return runtime.handle_update_apply()
        except ApiError as exc:
            _raise_http(exc)

    @fast.post("/api/app/restart")
    def app_restart(req: AppRestartRequest) -> Dict[str, Any]:
        try:
            return runtime.handle_app_restart(req.model_dump())
        except ApiError as exc:
            _raise_http(exc)

    return fast


app: Any = _create_fastapi_app() if HAS_FASTAPI else _create_starlette_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000, reload=False)
