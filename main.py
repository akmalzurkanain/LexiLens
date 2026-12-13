"""FastAPI application and Monitor 1 -> Monitor 2 live companion coordinator for LexiLens."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import shutil
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import pykakasi
from fastapi import (
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, PngImagePlugin
from pydantic import BaseModel, Field

from glossary_manager import GlossaryManager
from nlp_analyzer import (
    DEFAULT_LANGUAGE,
    SUPPORTED_LANGUAGES,
    LanguageAnalyzerRegistry,
    UnsupportedLanguageError,
)
from ocr_engine import (
    OCREngineRegistry,
    generate_sample_dialogue_image,
    generate_sample_fullscreen_hud_image,
)
from quiz_manager import QuizManager
from screen_capture import CaptureRegion, ScreenCaptureManager
from tts_engine import TTSEngineRegistry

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
# Request Schemas
# ---------------------------------------------------------------------------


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
    interval_sec: float = Field(default=1.5, ge=0.5, le=10.0)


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


# ---------------------------------------------------------------------------
# Companion State & WebSocket Hub
# ---------------------------------------------------------------------------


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
        self.ws_clients: Set[WebSocket] = set()
        self.event_loop: Optional[asyncio.AbstractEventLoop] = None

        self.capture_manager.set_capture_callback(self._on_desktop_capture)

    def _to_romaji(self, text: str) -> str:
        if not text:
            return ""
        chunks = self._kakasi.convert(text)
        return "".join(c.get("hepburn", "") for c in chunks)

    @staticmethod
    def _encode_image_data_url(image: Image.Image) -> str:
        buf = io.BytesIO()
        preview = image.copy()
        preview.thumbnail((1280, 720))
        if preview.mode not in ("RGB", "RGBA"):
            preview = preview.convert("RGB")
        preview.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/png;base64,{b64}"

    def process_image_pipeline(
        self,
        image: Image.Image,
        profile: Optional[str] = None,
        reveal_all: Optional[bool] = None,
        source: str = "upload",
        image_data_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        active_profile = profile or self.active_profile
        reveal_flag = self.reveal_all_default if reveal_all is None else bool(reveal_all)

        ocr_result = self.ocr_engine.extract_regions(image)
        regions = ocr_result.get("regions") or []
        blocks_result = self.nlp_analyzer.analyze_blocks(
            regions=regions,
            profile_name=active_profile,
            reveal_all=reveal_flag,
        )

        payload = {
            "capture_id": uuid.uuid4().hex[:10],
            "timestamp": time.time(),
            "source": source,
            "image_data_url": image_data_url or self._encode_image_data_url(image),
            "ocr": ocr_result,
            "analysis": blocks_result["primary_analysis"],
            "blocks": blocks_result["blocks"],
            "block_count": blocks_result["block_count"],
        }
        with self._lock:
            self.latest_capture = payload
        self.schedule_broadcast({"type": "capture_update", "payload": payload})
        return payload

    def _on_desktop_capture(
        self, image: Image.Image, region: CaptureRegion, source: str
    ) -> None:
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


runtime = CompanionRuntime()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    runtime.event_loop = asyncio.get_running_loop()
    hotkeys_flag = os.environ.get("LEXILENS_ENABLE_HOTKEYS", os.environ.get("YOMILENS_ENABLE_HOTKEYS", "1"))
    if hotkeys_flag == "1":
        runtime.capture_manager.start_hotkeys()
    try:
        yield
    finally:
        runtime.capture_manager.set_auto_watch(False)
        runtime.capture_manager.stop_hotkeys()


app = FastAPI(
    title="LexiLens API",
    description="Universal Game & Media Active-Recall Companion (Monitor 1 -> Monitor 2)",
    version="1.1.0",
    lifespan=lifespan,
)

if UI_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(UI_DIR)), name="static")


# ---------------------------------------------------------------------------
# UI & Diagnostics Routes
# ---------------------------------------------------------------------------


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    index_path = UI_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="UI index.html not found.")
    return FileResponse(index_path)


@app.get("/api/status")
def get_status() -> Dict[str, Any]:
    return {
        "app": "LexiLens",
        "language": DEFAULT_LANGUAGE,
        "supported_languages": list(SUPPORTED_LANGUAGES),
        "active_profile": runtime.active_profile,
        "reveal_all_default": runtime.reveal_all_default,
        "capture": runtime.capture_manager.get_status(),
        "ocr": runtime.ocr_engine.get_engine_status(),
        "profiles": runtime.glossary_manager.list_profiles(),
        "simulator_presets": {
            key: {"label": val["label"], "profile": val["profile"], "text": val["text"]}
            for key, val in SIMULATOR_PRESETS.items()
        },
    }


@app.post("/api/profile/active")
def set_active_profile(req: ActiveProfileRequest) -> Dict[str, Any]:
    try:
        profile = runtime.glossary_manager.get_profile(req.profile)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    runtime.active_profile = profile["profile_name"]
    return {"active_profile": runtime.active_profile}


# ---------------------------------------------------------------------------
# NLP Analysis & OCR Routes
# ---------------------------------------------------------------------------


@app.post("/api/analyze")
def analyze_sentence(req: AnalyzeRequest) -> Dict[str, Any]:
    try:
        analyzer = LanguageAnalyzerRegistry.get_analyzer(
            req.language, glossary_manager=runtime.glossary_manager
        )
    except UnsupportedLanguageError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        return analyzer.analyze_sentence(
            text=req.text,
            profile_name=req.profile or runtime.active_profile,
            reveal_all=req.reveal_all,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/ocr/upload")
async def ocr_upload(
    file: UploadFile = File(...),
    profile: Optional[str] = Form(default=None),
    reveal_all: bool = Form(default=False),
    source: str = Form(default="upload"),
) -> Dict[str, Any]:
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded image file is empty.")
    try:
        image = Image.open(io.BytesIO(raw_bytes))
        image.load()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid image file: {exc}") from exc

    return runtime.process_image_pipeline(
        image=image,
        profile=profile,
        reveal_all=reveal_all,
        source=source,
    )


@app.post("/api/ocr/base64")
def ocr_base64(req: Base64OCRRequest) -> Dict[str, Any]:
    payload_str = req.image_base64.strip()
    if "," in payload_str and payload_str.startswith("data:"):
        payload_str = payload_str.split(",", 1)[1]
    try:
        raw_bytes = base64.b64decode(payload_str)
        image = Image.open(io.BytesIO(raw_bytes))
        image.load()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid base64 image payload: {exc}") from exc

    return runtime.process_image_pipeline(
        image=image,
        profile=req.profile,
        reveal_all=req.reveal_all,
        source=req.source,
    )


# ---------------------------------------------------------------------------
# Monitor 1 -> Monitor 2 Full-Screen & Region Capture Routes
# ---------------------------------------------------------------------------


@app.get("/api/capture/latest")
def get_latest_capture() -> Dict[str, Any]:
    return {"latest": runtime.latest_capture}


@app.post("/api/capture/region")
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
    saved = runtime.capture_manager.save_last_region(region)
    return {"region": saved.to_dict()}


@app.post("/api/capture/fullscreen")
def trigger_fullscreen_capture(
    monitor_index: int = Query(default=1, ge=1),
    profile: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    """Capture the entire Monitor 1 game screen and translate every detected text region."""
    try:
        img, _ = runtime.capture_manager.capture_full_monitor(
            monitor_index=monitor_index,
            source="fullscreen_capture",
        )
        return runtime.process_image_pipeline(
            image=img,
            profile=profile,
            source="fullscreen_capture",
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/capture/recapture")
def trigger_recapture(profile: Optional[str] = Query(default=None)) -> Dict[str, Any]:
    try:
        region = runtime.capture_manager.load_last_region()
        if region is None:
            img, _ = runtime.capture_manager.capture_full_monitor(
                monitor_index=1, source="manual_recapture"
            )
        else:
            img = runtime.capture_manager.capture_region(region)
        return runtime.process_image_pipeline(
            image=img,
            profile=profile,
            source="manual_recapture",
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/capture/snip")
def trigger_snip_overlay() -> Dict[str, Any]:
    if not runtime.capture_manager.has_display():
        raise HTTPException(
            status_code=409,
            detail=(
                "Desktop snipping requires an active graphical display. "
                "Use Ctrl+V paste, image upload, or Try Full Screen."
            ),
        )
    threading.Thread(target=runtime.capture_manager.open_snip_overlay, daemon=True).start()
    return {"started": True, "message": "Snipping overlay opened across virtual desktop."}


@app.post("/api/capture/autowatch")
def toggle_auto_watch(req: AutoWatchRequest) -> Dict[str, Any]:
    return runtime.capture_manager.set_auto_watch(
        enabled=req.enabled,
        interval_sec=req.interval_sec,
    )


@app.post("/api/capture/simulate")
def simulate_monitor1_capture(req: SimulateCaptureRequest) -> Dict[str, Any]:
    preset = SIMULATOR_PRESETS.get(req.preset, SIMULATOR_PRESETS["fullscreen_game"])
    active_profile = req.profile or preset["profile"] or runtime.active_profile
    kind = preset.get("kind", "dialogue")

    if kind == "fullscreen_sample" and SAMPLE_FULLSCREEN_PATH.exists():
        raw_img = Image.open(SAMPLE_FULLSCREEN_PATH).convert("RGB")
        png_info = PngImagePlugin.PngInfo()
        png_info.add_text("lexilens_regions_json", json.dumps(SAMPLE_FULLSCREEN_REGIONS, ensure_ascii=False))
        buf = io.BytesIO()
        raw_img.save(buf, format="PNG", pnginfo=png_info)
        png_bytes = buf.getvalue()
        img = Image.open(io.BytesIO(png_bytes))
    elif kind == "fullscreen_live":
        img, png_bytes = generate_sample_fullscreen_hud_image()
    else:
        dialogue_text = (req.text or preset["text"]).strip()
        img, png_bytes = generate_sample_dialogue_image(
            text=dialogue_text,
            style=preset.get("style", "jrpg"),
            speaker=preset.get("speaker", "MONITOR 1"),
        )

    b64 = base64.b64encode(png_bytes).decode("ascii")
    data_url = f"data:image/png;base64,{b64}"
    return runtime.process_image_pipeline(
        image=img,
        profile=active_profile,
        reveal_all=req.reveal_all,
        source=f"monitor1:{req.preset}",
        image_data_url=data_url,
    )


@app.websocket("/ws/live")
async def websocket_live(websocket: WebSocket) -> None:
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


# ---------------------------------------------------------------------------
# Glossary Profile Routes (FR-06)
# ---------------------------------------------------------------------------


@app.get("/api/glossaries")
def list_glossaries() -> Dict[str, Any]:
    return {"profiles": runtime.glossary_manager.list_profiles()}


@app.post("/api/glossaries")
def create_glossary(req: CreateProfileRequest) -> Dict[str, Any]:
    try:
        created = runtime.glossary_manager.create_profile(
            profile_name=req.profile_name,
            display_name=req.display_name,
            description=req.description,
            language=DEFAULT_LANGUAGE,
        )
        runtime.active_profile = created["profile_name"]
        return created
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/glossaries/{profile_name}")
def get_glossary(profile_name: str) -> Dict[str, Any]:
    try:
        data = runtime.glossary_manager.get_profile(profile_name)
        merged = runtime.glossary_manager.get_merged_terms(profile_name)
        return {
            **data,
            "merged_term_count": len(merged),
        }
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/glossaries/{profile_name}/terms")
def add_glossary_term(profile_name: str, req: AddGlossaryTermRequest) -> Dict[str, Any]:
    try:
        reading = req.reading.strip() or req.surface.strip()
        romaji = req.romaji.strip() or runtime._to_romaji(reading)
        entry = runtime.glossary_manager.add_term(
            profile_name=profile_name,
            surface=req.surface,
            reading=reading,
            romaji=romaji,
            meaning=req.meaning,
            pos=req.pos,
            notes=req.notes,
        )
        return {"term": entry.to_dict()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/glossaries/{profile_name}/terms/{surface}")
def delete_glossary_term(profile_name: str, surface: str) -> Dict[str, Any]:
    removed = runtime.glossary_manager.delete_term(profile_name, surface)
    if not removed:
        raise HTTPException(status_code=404, detail=f"Term '{surface}' not found in '{profile_name}'.")
    return {"deleted": True, "profile": profile_name, "surface": surface}


# ---------------------------------------------------------------------------
# Audio TTS Route (FR-07)
# ---------------------------------------------------------------------------


@app.get("/api/tts")
def synthesize_tts(
    text: str = Query(..., min_length=1),
    lang: str = Query(default=DEFAULT_LANGUAGE),
) -> Response:
    try:
        engine = TTSEngineRegistry.get_engine(lang, cache_dir=BASE_DIR / "data" / "tts_cache")
        audio_bytes, media_type, engine_used = engine.synthesize(text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return Response(
        content=audio_bytes,
        media_type=media_type,
        headers={"X-TTS-Engine": engine_used, "Cache-Control": "public, max-age=86400"},
    )


# ---------------------------------------------------------------------------
# Vocabulary Bank, SRS Quiz & Anki Export Routes (FR-08, FR-09)
# ---------------------------------------------------------------------------


@app.get("/api/vocab")
def list_vocab(
    profile: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    items = runtime.quiz_manager.get_vocab(profile=profile, search=search)
    return {"items": items, "count": len(items)}


@app.post("/api/vocab")
def save_vocab_word(req: SaveVocabRequest) -> Dict[str, Any]:
    try:
        saved = runtime.quiz_manager.save_word(
            surface=req.surface,
            base_form=req.base_form,
            reading=req.reading,
            romaji=req.romaji,
            meaning=req.meaning,
            source_sentence=req.source_sentence,
            game_profile=req.game_profile,
            pos=req.pos,
        )
        return {"item": saved}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/vocab/{vocab_id}")
def delete_vocab_word(vocab_id: str) -> Dict[str, Any]:
    removed = runtime.quiz_manager.delete_word(vocab_id)
    if not removed:
        raise HTTPException(status_code=404, detail=f"Vocabulary item '{vocab_id}' not found.")
    return {"deleted": True, "id": vocab_id}


@app.get("/api/vocab/export-anki")
def export_anki(profile: Optional[str] = Query(default=None)) -> Response:
    csv_content = runtime.quiz_manager.export_anki_csv(profile=profile)
    suffix = f"_{profile}" if profile and profile.lower() != "all" else "_all"
    filename = f"lexilens_anki{suffix}.csv"
    return Response(
        content=csv_content.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/quiz/cards")
def get_quiz_cards(
    profile: Optional[str] = Query(default=None),
    due_only: bool = Query(default=False),
) -> Dict[str, Any]:
    cards = runtime.quiz_manager.get_quiz_queue(profile=profile, due_only=due_only)
    return {"cards": cards, "count": len(cards)}


@app.post("/api/quiz/review")
def review_quiz_card(req: QuizReviewRequest) -> Dict[str, Any]:
    try:
        updated = runtime.quiz_manager.record_review(req.vocab_id, req.quality)
        return {"card": updated}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=False)
