"""LexiLens Server — FastAPI primary app with pure-Python Starlette fallback for Smart App Control."""

from __future__ import annotations

import asyncio
import base64
import ctypes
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
from typing import Any, Dict, List, Optional, Set, Tuple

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

try:
    from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
    from pydantic import BaseModel, Field

    HAS_FASTAPI = True
except (ImportError, OSError):
    FastAPI = None  # type: ignore
    HAS_FASTAPI = False

from glossary_manager import GlossaryManager
from logger_utils import get_logger, read_logs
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
    open_image_bytes,
)
from quiz_manager import QuizManager
from screen_capture import CaptureRegion, ScreenCaptureManager
from tts_engine import TTSEngineRegistry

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
        self._kakasi = pykakasi.kakasi()
        self._lock = threading.RLock()
        self.active_profile = "general"
        self.reveal_all_default = False
        self.latest_capture: Optional[Dict[str, Any]] = None
        self._last_autowatch_signature: str = ""
        self._last_autowatch_sentences: Set[str] = set()
        self.ws_clients: Set[WebSocket] = set()
        self.event_loop: Optional[asyncio.AbstractEventLoop] = None

        self.capture_manager.set_capture_callback(self._on_desktop_capture)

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

    def process_image_pipeline(
        self,
        image: Any,
        profile: Optional[str] = None,
        reveal_all: Optional[bool] = None,
        source: str = "upload",
        image_data_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        active_profile = profile or self.active_profile
        reveal_flag = self.reveal_all_default if reveal_all is None else bool(reveal_all)

        ocr_result = self.ocr_engine.extract_regions(image)
        regions = ocr_result.get("regions") or []
        if ocr_result.get("warning"):
            _LOG.warning("OCR (%s) warning: %s", source, ocr_result["warning"])
        else:
            preview_txt = " | ".join(str(r.get("text") or "") for r in regions[:5])[:140]
            _LOG.info(
                "Processed %s via %s -> %d region(s) in %sms [%s].",
                source,
                ocr_result.get("engine"),
                len(regions),
                ocr_result.get("processing_ms"),
                preview_txt,
            )
        blocks_result = self.nlp_analyzer.analyze_blocks(
            regions=regions,
            profile_name=active_profile,
            reveal_all=reveal_flag,
        )

        blocks = blocks_result["blocks"]
        sig, sentence_set = self._compute_blocks_signature(blocks)
        new_primary = re.sub(
            r"\s+",
            "",
            str(blocks_result["primary_analysis"].get("sentence") or "").strip(),
        )

        if source == "auto_watch":
            with self._lock:
                if not blocks and self.latest_capture is not None:
                    _LOG.info("Auto-Watch skipped frame with 0 Japanese regions (keeping current screen).")
                    return self.latest_capture
                old_primary = re.sub(
                    r"\s+",
                    "",
                    str((self.latest_capture or {}).get("analysis", {}).get("sentence") or "").strip(),
                )
                overlap_ratio = (
                    (len(sentence_set & self._last_autowatch_sentences) / len(sentence_set))
                    if (sentence_set and self._last_autowatch_sentences)
                    else 0.0
                )
                if self.latest_capture is not None and (
                    (sig and sig == self._last_autowatch_signature)
                    or (
                        self._last_autowatch_sentences
                        and sentence_set
                        and sentence_set.issubset(self._last_autowatch_sentences)
                    )
                    or (
                        overlap_ratio >= 0.70
                        and new_primary
                        and (new_primary == old_primary or new_primary in self._last_autowatch_sentences)
                    )
                ):
                    _LOG.info(
                        "Auto-Watch frame text unchanged (%d region(s), overlap=%.0f%%); skipping UI refresh.",
                        len(blocks),
                        overlap_ratio * 100,
                    )
                    return self.latest_capture

        payload = {
            "capture_id": uuid.uuid4().hex[:10],
            "timestamp": time.time(),
            "source": source,
            "image_data_url": image_data_url or encode_image_data_url(image),
            "ocr": ocr_result,
            "analysis": blocks_result["primary_analysis"],
            "primary_block_index": blocks_result.get("primary_block_index", 0),
            "blocks": blocks,
            "block_count": blocks_result["block_count"],
        }
        with self._lock:
            self.latest_capture = payload
            if sig:
                self._last_autowatch_signature = sig
                self._last_autowatch_sentences = sentence_set
        self.schedule_broadcast({"type": "capture_update", "payload": payload})
        return payload

    def _on_desktop_capture(self, image: Any, region: CaptureRegion, source: str) -> None:
        self.process_image_pipeline(image=image, source=source)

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
            "language": DEFAULT_LANGUAGE,
            "supported_languages": list(SUPPORTED_LANGUAGES),
            "active_profile": self.active_profile,
            "reveal_all_default": self.reveal_all_default,
            "capture": self.capture_manager.get_status(),
            "ocr": self.ocr_engine.get_engine_status(),
            "profiles": self.glossary_manager.list_profiles(),
            "simulator_presets": {
                key: {"label": val["label"], "profile": val["profile"], "text": val["text"]}
                for key, val in SIMULATOR_PRESETS.items()
            },
        }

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
            img, _ = self.capture_manager.capture_full_monitor(
                monitor_index=monitor_index,
                source="fullscreen_capture",
                invoke_callback=False,
            )
            return self.process_image_pipeline(
                image=img,
                profile=profile,
                source="fullscreen_capture",
            )
        except RuntimeError as exc:
            raise ApiError(409, str(exc)) from exc

    def handle_recapture(self, profile: Optional[str] = None) -> Dict[str, Any]:
        try:
            region = self.capture_manager.load_last_region()
            if region is None:
                img, _ = self.capture_manager.capture_full_monitor(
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


async def _ws_live_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    runtime.ws_clients.add(websocket)
    try:
        if runtime.latest_capture is not None:
            await websocket.send_json(
                {"type": "capture_update", "payload": runtime.latest_capture}
            )
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        runtime.ws_clients.discard(websocket)
    except Exception:
        runtime.ws_clients.discard(websocket)


def _create_starlette_app() -> Starlette:
    """Pure-Python Starlette ASGI app (zero pydantic_core unsigned .pyd dependencies)."""

    def _err(exc: ApiError) -> JSONResponse:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

    async def index(_req: Request) -> Response:
        index_path = UI_DIR / "index.html"
        if not index_path.exists():
            return JSONResponse({"detail": "UI index.html not found."}, status_code=404)
        return FileResponse(index_path)

    async def status(_req: Request) -> JSONResponse:
        return JSONResponse(runtime.handle_status())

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
        return JSONResponse(
            runtime.capture_manager.set_auto_watch(
                enabled=bool(body.get("enabled", False)),
                interval_sec=float(body.get("interval_sec", 3.5)),
            )
        )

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

    routes: List[Any] = [
        Route("/", index, methods=["GET"]),
        Route("/api/status", status, methods=["GET"]),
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
    ]
    if UI_DIR.exists():
        routes.append(Mount("/static", app=StaticFiles(directory=str(UI_DIR)), name="static"))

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
        interval_sec: float = Field(default=3.5, ge=0.5, le=10.0)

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


def _create_fastapi_app() -> Any:
    fast = FastAPI(
        title="LexiLens API",
        description="Universal Game & Media Active-Recall Companion (Monitor 1 -> Monitor 2)",
        version="1.0.2",
        lifespan=lifespan,
    )

    if UI_DIR.exists():
        fast.mount("/static", StaticFiles(directory=str(UI_DIR)), name="static")

    def _raise_http(exc: ApiError) -> None:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @fast.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        index_path = UI_DIR / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="UI index.html not found.")
        return FileResponse(index_path)

    @fast.get("/api/status")
    def get_status() -> Dict[str, Any]:
        return runtime.handle_status()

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
        return runtime.capture_manager.set_auto_watch(req.enabled, req.interval_sec)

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

    return fast


app: Any = _create_fastapi_app() if HAS_FASTAPI else _create_starlette_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000, reload=False)
