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


def test_dhash_noise_filtering_and_primary_ranking(tmp_path: Path) -> None:
    from ocr_engine import (
        SimpleRGBImage,
        _filter_noisy_ocr_regions,
        compute_dhash,
        hamming_distance,
    )

    w, h = 90, 80
    base = bytearray(w * h * 3)
    jitter = bytearray(w * h * 3)
    for y in range(h):
        for x in range(w):
            val = (x * 2 + y) % 240
            idx = (y * w + x) * 3
            base[idx : idx + 3] = bytes((val, val, val))
            jval = min(255, max(0, val + (1 if (x + y) % 2 == 0 else -1)))
            jitter[idx : idx + 3] = bytes((jval, jval, jval))

    h1 = compute_dhash(SimpleRGBImage((w, h), bytes(base)))
    h2 = compute_dhash(SimpleRGBImage((w, h), bytes(jitter)))
    assert hamming_distance(h1, h2) <= 2

    filtered = _filter_noisy_ocr_regions(
        [
            {"id": 0, "text": "あいう", "box": [5, 5, 6, 12]},
            {"id": 1, "text": "一", "box": [20, 20, 18, 18]},
            {"id": 2, "text": "はじめての芽吹の谷", "box": [400, 600, 220, 32]},
        ]
    )
    assert [r["text"] for r in filtered] == ["はじめての芽吹の谷"]

    gm = GlossaryManager(tmp_path / "glossaries")
    analyzer = LanguageAnalyzerRegistry.get_analyzer("ja", glossary_manager=gm)
    res = analyzer.analyze_blocks(
        [
            {"id": 0, "text": "東", "zone": "Top HUD", "box": [20, 20, 24, 24]},
            {"id": 1, "text": "はじめての芽吹の谷", "zone": "Dialogue Box", "box": [300, 600, 320, 42]},
        ]
    )
    assert res["primary_block_index"] == 1
    assert res["primary_analysis"]["sentence"] == "はじめての芽吹の谷"


def test_autowatch_deduplication_and_reading_controls(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    monkeypatch.setattr(main.runtime, "latest_capture", None)
    monkeypatch.setattr(main.runtime, "_last_autowatch_signature", "")
    monkeypatch.setattr(main.runtime, "_last_autowatch_sentences", set())

    img1, _ = generate_sample_dialogue_image("キボに乗る")
    p1 = main.runtime.process_image_pipeline(img1, source="auto_watch")
    cid1 = p1["capture_id"]

    # Same text on a static screen should NOT emit a new capture_id
    img2, _ = generate_sample_dialogue_image("キボに乗る")
    p2 = main.runtime.process_image_pipeline(img2, source="auto_watch")
    assert p2["capture_id"] == cid1

    # Subset of prior frame (1 dropped HUD line) should NOT wipe screen
    img_multi, _ = generate_sample_dialogue_image("キボに乗る")
    img_multi.info["lexilens_regions_json"] = json.dumps(
        [
            {"id": 0, "text": "キボに乗る", "zone": "Prompt", "box": [100, 500, 140, 30]},
            {"id": 1, "text": "芽吹の谷", "zone": "Top HUD", "box": [30, 30, 120, 28]},
        ],
        ensure_ascii=False,
    )
    p3 = main.runtime.process_image_pipeline(img_multi, source="auto_watch")
    cid3 = p3["capture_id"]
    assert cid3 != cid1

    img_subset, _ = generate_sample_dialogue_image("キボに乗る")
    p4 = main.runtime.process_image_pipeline(img_subset, source="auto_watch")
    assert p4["capture_id"] == cid3

    # >= 70% overlap with preserved primary sentence suppresses partial-HUD ping-pong flicker
    img_four, _ = generate_sample_dialogue_image("はじめての芽吹の谷")
    img_four.info["lexilens_regions_json"] = json.dumps(
        [
            {"id": 0, "text": "ピーチィ1体とスターリンクする", "zone": "Dialogue Box", "box": [300, 700, 320, 40]},
            {"id": 1, "text": "はじめての芽吹の谷", "zone": "Quest", "box": [40, 40, 220, 30]},
            {"id": 2, "text": "キボに乗る", "zone": "Prompt", "box": [200, 500, 140, 30]},
            {"id": 3, "text": "編成", "zone": "Top HUD", "box": [900, 40, 60, 28]},
        ],
        ensure_ascii=False,
    )
    p_base = main.runtime.process_image_pipeline(img_four, source="auto_watch")
    cid_base = p_base["capture_id"]
    assert cid_base != cid3

    img_pingpong, _ = generate_sample_dialogue_image("はじめての芽吹の谷")
    img_pingpong.info["lexilens_regions_json"] = json.dumps(
        [
            {"id": 0, "text": "ピーチィ1体とスターリンクする", "zone": "Dialogue Box", "box": [300, 700, 320, 40]},
            {"id": 1, "text": "はじめての芽吹の谷", "zone": "Quest", "box": [40, 40, 220, 30]},
            {"id": 2, "text": "キボに乗る", "zone": "Prompt", "box": [200, 500, 140, 30]},
            {"id": 3, "text": "召喚", "zone": "Top HUD", "box": [900, 40, 60, 28]},
        ],
        ensure_ascii=False,
    )
    p_pingpong = main.runtime.process_image_pipeline(img_pingpong, source="auto_watch")
    assert p_pingpong["capture_id"] == cid_base

    # Empty frame (0 regions) must also keep current screen
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {"regions": [], "engine": "windows-ocr", "processing_ms": 1.0, "text": "", "warning": None},
    )
    p5 = main.runtime.process_image_pipeline(img_subset, source="auto_watch")
    assert p5["capture_id"] == cid_base

    # UI assets expose speed selector, freeze toggle, and reading hold state
    home = client.get("/").text
    assert 'id="autoWatchIntervalSelect"' in home
    assert 'id="pauseLiveBtn"' in home
    app_js = client.get("/static/app.js").text
    assert "revealedSurfaces" in app_js
    assert "liveFrozen" in app_js


def test_ensure_local_jamdict_db_extracts_archive_safely(tmp_path: Path) -> None:
    import io
    import lzma
    import tarfile
    from nlp_analyzer import ensure_local_jamdict_db

    fake_db = b"SQLite format 3\x00" + (b"lexilens-jamdict-payload" * 100)
    xz_bytes = lzma.compress(fake_db)
    tar_path = tmp_path / "jamdict_data-1.5.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tf:
        info = tarfile.TarInfo(name="jamdict_data-1.5/jamdict_data/jamdict.db.xz")
        info.size = len(xz_bytes)
        tf.addfile(info, io.BytesIO(xz_bytes))

    out_db = tmp_path / "data" / "jamdict.db"
    assert ensure_local_jamdict_db(target_db_path=out_db, sdist_url=tar_path.as_uri()) is True
    assert out_db.exists()
    assert out_db.read_bytes() == fake_db




