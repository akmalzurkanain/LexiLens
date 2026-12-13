"""End-to-end FastAPI API and full-screen multi-region OCR tests for LexiLens."""

import os
from pathlib import Path

os.environ["LEXILENS_DISABLE_MANGA_OCR"] = "1"
os.environ["LEXILENS_ENABLE_HOTKEYS"] = "0"

import pytest
from fastapi.testclient import TestClient

import main
from glossary_manager import GlossaryManager
from nlp_analyzer import LanguageAnalyzerRegistry
from ocr_engine import generate_sample_dialogue_image
from quiz_manager import QuizManager
from screen_capture import ScreenCaptureManager


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    gm = GlossaryManager(tmp_path / "glossaries")
    monkeypatch.setattr(main.runtime, "glossary_manager", gm)
    monkeypatch.setattr(
        main.runtime,
        "nlp_analyzer",
        LanguageAnalyzerRegistry.get_analyzer("ja", glossary_manager=gm),
    )
    monkeypatch.setattr(main.runtime, "quiz_manager", QuizManager(tmp_path / "saved_vocab.csv"))
    monkeypatch.setattr(
        main.runtime,
        "capture_manager",
        ScreenCaptureManager(region_file=tmp_path / "last_region.json"),
    )
    monkeypatch.setattr(main.runtime, "active_profile", "general")
    return TestClient(main.app)


def test_status_default_general_profile_and_language_scope(client: TestClient) -> None:
    res = client.get("/api/status")
    assert res.status_code == 200
    body = res.json()
    assert body["app"] == "LexiLens"
    assert body["language"] == "ja"
    assert body["active_profile"] == "general"
    assert len(body["profiles"]) == 1
    assert body["profiles"][0]["profile_name"] == "general"

    bad_lang = client.post("/api/analyze", json={"text": "hello", "language": "fr"})
    assert bad_lang.status_code == 400


def test_fullscreen_multi_region_simulation_and_live_hud_ocr(client: TestClient) -> None:
    # 1. Full-screen open-world game sample (user's screenshot layout)
    sim = client.post("/api/capture/simulate", json={"preset": "fullscreen_game"})
    assert sim.status_code == 200
    payload = sim.json()
    assert payload["block_count"] == 8
    sentences = [b["sentence"] for b in payload["blocks"]]
    assert "はじめての芽吹の谷" in sentences
    assert "ピーチィ1体とスターリンクする" in sentences
    assert "キボに乗る" in sentences
    assert payload["analysis"]["sentence_masked"] is True

    # 2. Real RapidOCR DBNet + Tesseract Japanese OCR on crisp 720p synthetic HUD
    live_hud = client.post("/api/capture/simulate", json={"preset": "hud_live_ocr"})
    assert live_hud.status_code == 200
    live_body = live_hud.json()
    assert live_body["block_count"] >= 4
    joined = "\n".join(b["sentence"] for b in live_body["blocks"])
    assert "芽吹" in joined
    assert "スターリンク" in joined
    assert "キボ" in joined


def test_ocr_upload_and_custom_profile_glossary_flow(client: TestClient) -> None:
    _, png_bytes = generate_sample_dialogue_image("勇者は回復薬を使った。")
    upload = client.post(
        "/api/ocr/upload",
        files={"file": ("dialogue.png", png_bytes, "image/png")},
        data={"profile": "general", "reveal_all": "false"},
    )
    assert upload.status_code == 200
    assert upload.json()["ocr"]["text"] == "勇者は回復薬を使った。"

    # User explicitly creates a new profile and adds a custom term
    prof = client.post(
        "/api/glossaries",
        json={"profile_name": "custom_rpg", "display_name": "Custom RPG"},
    )
    assert prof.status_code == 200

    add_term = client.post(
        "/api/glossaries/custom_rpg/terms",
        json={"surface": "星絆", "reading": "せいはん", "meaning": "Star Bond"},
    )
    assert add_term.status_code == 200
    assert add_term.json()["term"]["romaji"]


def test_vocab_quiz_anki_and_tts_endpoints(client: TestClient) -> None:
    save = client.post(
        "/api/vocab",
        json={
            "surface": "編成",
            "base_form": "編成",
            "reading": "へんせい",
            "romaji": "hensei",
            "meaning": "party formation",
            "source_sentence": "編成",
            "game_profile": "general",
        },
    )
    assert save.status_code == 200
    vocab_id = save.json()["item"]["id"]

    deck = client.get("/api/quiz/cards?profile=general")
    assert deck.status_code == 200
    assert deck.json()["count"] == 1

    review = client.post("/api/quiz/review", json={"vocab_id": vocab_id, "quality": 4})
    assert review.status_code == 200
    assert review.json()["card"]["interval"] == 1

    anki = client.get("/api/vocab/export-anki?profile=general")
    assert anki.status_code == 200
    assert "lexilens::general" in anki.text

    tts = client.get("/api/tts?text=編成&lang=ja")
    assert tts.status_code == 200
    assert len(tts.content) > 0


def test_simplified_ui_assets_served(client: TestClient) -> None:
    index = client.get("/")
    assert index.status_code == 200
    assert "LexiLens" in index.text
    assert "Capture Full Screen" in index.text
    assert "screenMapPanel" in index.text

    css = client.get("/static/styles.css")
    assert css.status_code == 200
    assert ".ocr-box-marker" in css.text

    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert "renderScreenMap" in js.text


def test_pure_python_png_and_starlette_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from ocr_engine import SimpleRGBImage, compute_dhash

    raw_rgb = bytes([30, 60, 90] * (16 * 12))
    img = SimpleRGBImage((16, 12), raw_rgb, info={"lexilens_text": "編成"})
    png_bytes = img.to_png_bytes()
    decoded = SimpleRGBImage.from_bytes(png_bytes)
    assert decoded.size == (16, 12)
    assert decoded.info.get("lexilens_text") == "編成"
    assert isinstance(compute_dhash(decoded), int)

    gm = GlossaryManager(tmp_path / "glossaries")
    monkeypatch.setattr(main.runtime, "glossary_manager", gm)
    monkeypatch.setattr(main.runtime, "nlp_analyzer", LanguageAnalyzerRegistry.get_analyzer("ja", glossary_manager=gm))
    monkeypatch.setattr(main.runtime, "quiz_manager", QuizManager(tmp_path / "saved_vocab.csv"))
    monkeypatch.setattr(main.runtime, "capture_manager", ScreenCaptureManager(region_file=tmp_path / "last_region.json"))

    starlette_client = TestClient(main._create_starlette_app())
    assert starlette_client.get("/api/status").status_code == 200
    sim = starlette_client.post("/api/capture/simulate", json={"preset": "fullscreen_game"})
    assert sim.status_code == 200
    assert sim.json()["block_count"] == 8
    analyzed = starlette_client.post("/api/analyze", json={"text": "キボに乗る", "profile": "general"})
    assert analyzed.status_code == 200
    assert "kibo" in analyzed.json()["sentence_romaji"].lower()
    starlette_logs = starlette_client.get("/api/logs?lines=50")
    assert starlette_logs.status_code == 200
    assert "runtime_log_path" in starlette_logs.json()
    assert "install_log_path" in starlette_logs.json()


def test_logs_endpoint_and_ui_modal(client: TestClient) -> None:
    from logger_utils import get_logger

    marker = "lexilens-log-smoke-marker"
    get_logger("test_suite").info(marker)

    res = client.get("/api/logs?lines=50")
    assert res.status_code == 200
    payload = res.json()
    assert payload["install_log_path"].endswith("install.log")
    assert payload["runtime_log_path"].endswith("runtime.log")
    assert marker in payload["runtime_log"]

    home = client.get("/")
    assert home.status_code == 200
    assert 'id="logsBtn"' in home.text
    assert 'id="logsModal"' in home.text


