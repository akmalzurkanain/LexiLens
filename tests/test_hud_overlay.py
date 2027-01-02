"""Offline tests for LexiLens v1.1.0 Monitor 1 HUD Overlay, Translation DB,
Game Layout Presets, Luminance-Grid Change Detector, and Starlette/FastAPI HUD routes.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

os.environ["LEXILENS_DISABLE_MANGA_OCR"] = "1"
os.environ["LEXILENS_ENABLE_HOTKEYS"] = "0"

import pytest
from fastapi.testclient import TestClient

import main
from game_profiles import (
    compute_dialogue_capture_region,
    filter_and_group_regions,
    import_preset_glossary,
)
from glossary_manager import GlossaryManager
from nlp_analyzer import LanguageAnalyzerRegistry
from ocr_engine import SimpleRGBImage, compute_grid_change_ratio, compute_luma_grid
from overlay_hud import OverlayHUDManager, build_overlay_covers
from quiz_manager import QuizManager
from screen_capture import ScreenCaptureManager
from translation_db import (
    TranslationDBManager,
    bare_key,
    fill_template,
    fold_key,
    format_key_prompts,
    normalize_key,
    parse_drive_folder_html,
    sanitize_sqlite_file,
    strip_count_suffix,
    templatize,
)


def _make_sample_sqlite(path: Path, include_evil_trigger: bool = False) -> bytes:
    """Create a minimal valid translation SQLite database for testing."""
    with sqlite3.connect(str(path)) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE lines (
                key TEXT PRIMARY KEY,
                source_text TEXT NOT NULL,
                speaker TEXT,
                screen_type TEXT,
                is_template INTEGER,
                translation TEXT,
                tier TEXT,
                source TEXT
            );
            CREATE TABLE names (
                source TEXT PRIMARY KEY,
                translation TEXT NOT NULL,
                type TEXT,
                notes TEXT
            );
            """
        )
        if include_evil_trigger:
            conn.executescript(
                """
                CREATE TABLE evil_audit (msg TEXT);
                CREATE TRIGGER evil_trig AFTER INSERT ON lines
                BEGIN
                    INSERT INTO evil_audit VALUES ('pwned');
                END;
                CREATE VIEW evil_view AS SELECT * FROM lines;
                """
            )
        conn.execute("INSERT INTO meta VALUES ('game', 'azur-promilia')")
        conn.executemany(
            "INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("おはよう！", "おはよう！", "テララ", "dialogue", 0, "Good morning!", "human", "batch"),
                ("レベルが{n}に上がった！", "レベルが10に上がった！", None, "hud", 1, "Reached Level {n}!", "reviewed", "batch"),
                ("繊維", "繊維", None, "hud", 0, "Fiber", "reviewed", "batch"),
                ("回避する", "回避する", None, "hud", 0, "Press MainInput/MainEvade to dodge", "machine", "batch"),
                ("キボと一緒に冒険しよう！", "キボと一緒に冒険しよう！", "ルルカ", "dialogue", 0, "Let's adventure with Kibo!", "reviewed", "batch"),
                ("{player}、こっちへ！", "アキラ、こっちへ！", "テララ", "dialogue", 1, "Over here, {player}!", "human", "batch"),
            ],
        )
        conn.executemany(
            "INSERT INTO names VALUES (?, ?, ?, ?)",
            [
                ("テララ", "Terara", "character", ""),
                ("ルルカ", "Luluka", "character", ""),
            ],
        )
        conn.commit()
    return path.read_bytes()


def test_normalization_templates_counts_and_key_prompts() -> None:
    assert normalize_key("『おはよう!!』…") == "「おはよう！！」…"
    assert normalize_key("ちょっと待ってー") == "ちよつと待つてー"
    assert fold_key("ゾンド") == "ンント"
    assert bare_key("「おはよう！」") == "おはよう"

    t = templatize("アキラは1,250ゴールドを手に入れた！", player_name="アキラ")
    assert "{player}" in t.key and "{n}" in t.key
    assert t.values == ["1250"]
    assert fill_template("{player} got {n} gold!", t) == "アキラ got 1250 gold!"

    base, suffix = strip_count_suffix("繊維×2")
    assert base == "繊維"
    assert suffix == " ×2"
    assert strip_count_suffix("剣+5") == ("剣", " +5")

    assert format_key_prompts("Press MainInput/MainEvade or UI/Submit!") == "Press [Evade] or [Submit]!"
    assert format_key_prompts("Move GamepadUI/Common_RStickMove") == "Move [R Stick Move]"


def test_drive_folder_html_parsing_picks_newest_version() -> None:
    sample_html = """
    <div id="entry-old_id_1"><div class="flip-entry-title">azur-promilia.en.2026.11.20.sqlite</div></div>
    <div id="entry-new_id_2"><div class="flip-entry-title">azur-promilia.en.2026.11.30.sqlite</div></div>
    <div id="entry-es_id_3"><div class="flip-entry-title">azur-promilia.es.2026.12.01.sqlite</div></div>
    """
    picked = parse_drive_folder_html(sample_html, game="azur-promilia", lang="en")
    assert picked["file_id"] == "new_id_2"
    assert picked["version"] == "2026.11.30"
    assert "new_id_2" in picked["download_url"]

    with pytest.raises(ValueError):
        parse_drive_folder_html("<html>login page</html>")


def test_sqlite_sanitizer_and_multi_tier_lookup(tmp_path: Path) -> None:
    # Reject non-SQLite bytes
    bad_file = tmp_path / "bad.sqlite"
    bad_file.write_bytes(b"<html>not a db</html>")
    with pytest.raises(ValueError):
        sanitize_sqlite_file(bad_file, tmp_path / "out_bad.sqlite")

    # Sanitize DB and ensure foreign triggers/views are dropped
    raw_path = tmp_path / "raw.sqlite"
    _make_sample_sqlite(raw_path, include_evil_trigger=True)
    clean_path = tmp_path / "clean.sqlite"
    stats = sanitize_sqlite_file(raw_path, clean_path)
    assert stats["lines"] == 6
    assert stats["names"] == 2

    with sqlite3.connect(str(clean_path)) as conn:
        objs = {r[0] for r in conn.execute("SELECT type FROM sqlite_master").fetchall()}
        assert "trigger" not in objs
        assert "view" not in objs

    mgr = TranslationDBManager(data_dir=tmp_path / "dbs", config_path=tmp_path / "tr.json")
    mgr.load_active_db(clean_path)

    # Exact
    assert mgr.lookup("おはよう！")["translation"] == "Good morning!"
    # Folded (voiced/punctuation mismatch)
    assert mgr.lookup("おはよう")["translation"] == "Good morning!"
    # Template {n}
    assert mgr.lookup("レベルが42に上がった！")["translation"] == "Reached Level 42!"
    # Template {player}
    assert mgr.lookup("ケン、こっちへ！", player_name="ケン")["translation"] == "Over here, ケン!"
    # Count suffix
    assert mgr.lookup("繊維×3")["translation"] == "Fiber ×3"
    # Key prompt formatting
    assert mgr.lookup("回避する")["translation"] == "Press [Evade] to dodge"
    # Fuzzy match (1 wrong char inside a longer sentence)
    fuzzy_hit = mgr.lookup("キボと一緒に冒険しよう!")
    assert fuzzy_hit is not None and fuzzy_hit["translation"] == "Let's adventure with Kibo!"
    # Speaker name lookup
    assert mgr.lookup_name("テララ") == "Terara"


def test_game_profiles_noise_filter_dialogue_merge_and_cover_projection() -> None:
    regions = [
        {"id": 0, "text": "UID: 12345678", "box": [10, 1050, 120, 20], "norm_box": {"x": 0.01, "y": 0.97, "w": 0.08, "h": 0.02}},
        {"id": 1, "text": "42ms", "box": [1800, 10, 50, 20], "norm_box": {"x": 0.94, "y": 0.01, "w": 0.03, "h": 0.02}},
        {"id": 2, "text": "1200/3000", "box": [200, 900, 100, 20], "norm_box": {"x": 0.10, "y": 0.83, "w": 0.06, "h": 0.02}},
        {"id": 3, "text": "テララ", "box": [900, 835, 120, 32], "norm_box": {"x": 0.46, "y": 0.77, "w": 0.06, "h": 0.03}},
        {"id": 4, "text": "おはよう！", "box": [780, 900, 360, 38], "norm_box": {"x": 0.40, "y": 0.83, "w": 0.20, "h": 0.035}},
        {"id": 5, "text": "今日もいい天気だね。", "box": [720, 945, 480, 38], "norm_box": {"x": 0.37, "y": 0.875, "w": 0.26, "h": 0.035}},
        {"id": 6, "text": "芽吹の谷へ向かう", "box": [60, 260, 240, 30], "norm_box": {"x": 0.03, "y": 0.24, "w": 0.13, "h": 0.028}},
    ]

    grouped = filter_and_group_regions(regions, preset_id="azur-promilia", scan_mode="all")
    assert len(grouped) == 2
    dlg = grouped[0]
    assert dlg["kind"] == "dialogue"
    assert dlg["speaker"] == "テララ"
    assert dlg["text"] == "おはよう！今日もいい天気だね。"
    assert grouped[1]["text"] == "芽吹の谷へ向かう"

    dlg_only = filter_and_group_regions(regions, preset_id="azur-promilia", scan_mode="dialogue")
    assert len(dlg_only) == 1
    assert dlg_only[0]["kind"] == "dialogue"

    mon = {"left": 0, "top": 0, "width": 1920, "height": 1080, "index": 1}
    band = compute_dialogue_capture_region(mon, "azur-promilia")
    assert band is not None and band["width"] > 1000 and band["top"] > 700

    # Test cover projection onto Monitor 1 from a dialogue-band capture
    covers = build_overlay_covers(
        blocks=[
            {
                "sentence": "おはよう！",
                "display_translation": "Good morning!",
                "speaker_en": "Terara",
                "kind": "dialogue",
                "align": "center",
                "norm_box": {"x": 0.25, "y": 0.5, "w": 0.5, "h": 0.15},
            }
        ],
        capture_region=band,
        monitor=mon,
    )
    assert len(covers) == 1
    assert covers[0].speaker == "Terara"
    assert covers[0].y > 700
    assert 0.65 < covers[0].norm_y < 0.98

    # Headless overlay manager stays safe on Linux
    ov = OverlayHUDManager()
    st = ov.configure(enabled=True, style="outlined_text", font_scale=1.2, monitor=mon)
    assert st["style"] == "outlined_text"
    assert st["font_scale"] == 1.2


def test_luma_grid_suppresses_single_cell_speckle() -> None:
    w, h = 64, 36
    base = SimpleRGBImage((w, h), bytes([80, 80, 80] * (w * h)))
    g1 = compute_luma_grid(base, grid_w=w, grid_h=h)

    # Single bright pixel speckle -> ratio should stay 0.0
    speck_buf = bytearray([80, 80, 80] * (w * h))
    idx = (10 * w + 10) * 3
    speck_buf[idx : idx + 3] = b"\xff\xff\xff"
    g_speck = compute_luma_grid(SimpleRGBImage((w, h), bytes(speck_buf)), grid_w=w, grid_h=h)
    assert compute_grid_change_ratio(g1, g_speck, grid_w=w, grid_h=h) == 0.0

    # Contiguous block change (like a new dialogue line) -> detected
    blk_buf = bytearray([80, 80, 80] * (w * h))
    for r in range(28, 33):
        for c in range(12, 40):
            off = (r * w + c) * 3
            blk_buf[off : off + 3] = b"\xf0\xf0\xf0"
    g_blk = compute_luma_grid(SimpleRGBImage((w, h), bytes(blk_buf)), grid_w=w, grid_h=h)
    assert compute_grid_change_ratio(g1, g_blk, grid_w=w, grid_h=h) > 0.05


@pytest.fixture()
def hud_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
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
    monkeypatch.setattr(
        main.runtime,
        "translation_db",
        TranslationDBManager(
            data_dir=tmp_path / "translation_dbs",
            config_path=tmp_path / "translator_config.json",
        ),
    )
    from overlay_stability import MenuRecallCache, SceneLayoutLearner, StickyCoverTracker
    from quiz_manager import WordProgressTracker

    monkeypatch.setattr(main.runtime, "overlay_hud", OverlayHUDManager())
    monkeypatch.setattr(main.runtime, "sticky_tracker", StickyCoverTracker())
    monkeypatch.setattr(main.runtime, "menu_recall", MenuRecallCache(storage_path=tmp_path / "menu_recall.json"))
    monkeypatch.setattr(main.runtime, "scene_learner", SceneLayoutLearner(storage_path=tmp_path / "scene_layouts.json"))
    monkeypatch.setattr(main.runtime, "word_progress", WordProgressTracker(tmp_path / "learning_progress.json"))
    monkeypatch.setattr(main.runtime, "current_screen_lines", [])
    monkeypatch.setattr(main.runtime, "recent_live_lines", [])
    monkeypatch.setattr(main.runtime, "_hud_settings_path", tmp_path / "hud_settings.json")
    monkeypatch.setattr(main.runtime, "hud_game_preset", "generic")
    monkeypatch.setattr(main.runtime, "_preset_explicit", False)
    monkeypatch.setattr(main.runtime, "_pending_dialogue_last_seen", 0.0)
    monkeypatch.setattr(main.runtime, "hud_scan_mode", "all")
    monkeypatch.setattr(main.runtime, "active_profile", "general")
    return TestClient(main.app)


def test_hud_api_routes_and_starlette_parity(hud_client: TestClient, tmp_path: Path) -> None:
    # /overlay HTML route
    ov_res = hud_client.get("/overlay")
    assert ov_res.status_code == 200
    assert "LexiLens HUD Overlay" in ov_res.text

    # Status route
    st = hud_client.get("/api/hud/status")
    assert st.status_code == 200
    assert st.json()["game_preset"] == "generic"

    # Configure overlay
    cfg = hud_client.post(
        "/api/hud/overlay",
        json={
            "enabled": True,
            "game_preset": "azur-promilia",
            "scan_mode": "dialogue",
            "style": "outlined_text",
            "font_scale": 1.25,
            "player_name": "Akira",
        },
    )
    assert cfg.status_code == 200
    data = cfg.json()
    assert data["game_preset"] == "azur-promilia"
    assert data["scan_mode"] == "dialogue"
    assert data["overlay"]["enabled"] is True
    assert data["overlay"]["style"] == "outlined_text"

    # Upload SQLite translation DB
    db_bytes = _make_sample_sqlite(tmp_path / "up.sqlite")
    up = hud_client.post(
        "/api/hud/db/upload",
        files={"file": ("azur-promilia.en.test.sqlite", db_bytes, "application/octet-stream")},
    )
    assert up.status_code == 200
    assert up.json()["line_count"] == 6

    # Configure live translator & verify API key is masked
    tr = hud_client.post(
        "/api/hud/translator",
        json={
            "provider": "openai_compatible",
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "gemma3:4b",
            "api_key": "super-secret-token-123",
        },
    )
    assert tr.status_code == 200
    assert "super-secret-token-123" not in tr.text
    assert tr.json()["translator"]["api_key_masked"] == "***"
    assert tr.json()["translator"]["has_api_key"] is True

    # Import Azur Promilia glossary on demand
    gl = hud_client.post("/api/hud/import-game-glossary", json={"preset_id": "azur-promilia", "activate": True})
    assert gl.status_code == 200
    assert gl.json()["profile_name"] == "azur_promilia"
    assert gl.json()["imported_count"] >= 35

    # Verify Starlette fallback parity too
    star_app = main._create_starlette_app()
    star_client = TestClient(star_app)
    assert star_client.get("/overlay").status_code == 200
    assert star_client.get("/api/hud/status").status_code == 200
    assert star_client.post("/api/hud/overlay", json={"style": "dark_box"}).status_code == 200
    assert star_client.get("/api/hud/windows").status_code == 200
    assert star_client.post("/api/hud/window", json={"mode": "monitor"}).status_code == 200
    assert star_client.post("/api/hud/live-session", json={"active": False}).status_code == 200


def test_smart_window_picker_auto_detect_manual_and_alt_tab() -> None:
    from game_profiles import get_preset
    from window_tracker import WindowInfo, match_preset_window, resolve_target_window

    preset = get_preset("azur-promilia")
    browser = WindowInfo(
        hwnd=101, title="LexiLens - Edge", process_name="msedge.exe",
        left=0, top=0, width=1920, height=1080, is_foreground=True,
    )
    game_bg = WindowInfo(
        hwnd=202, title="AzurPromiliaJP", process_name="AzurPromiliaJP.exe",
        left=0, top=0, width=1920, height=1080, is_foreground=False,
    )
    game_fg = WindowInfo(
        hwnd=202, title="AzurPromiliaJP", process_name="AzurPromiliaJP.exe",
        left=0, top=0, width=1920, height=1080, is_foreground=True,
    )

    # Waiting when only browser is open (never captures browser!)
    res_wait = resolve_target_window("auto", preset, [browser])
    assert res_wait["status"] == "waiting"
    assert res_wait["active"] is False
    assert res_wait["window"] is None

    # Auto-detected in background -> paused on Alt+Tab
    assert match_preset_window([browser, game_bg], preset) is game_bg
    res_bg = resolve_target_window("auto", preset, [browser, game_bg], pause_on_unfocused=True)
    assert res_bg["status"] == "background"
    assert res_bg["auto_detected"] is True
    assert res_bg["active"] is False
    assert "[Auto-Detected]" in res_bg["label"]

    # Auto-detected in foreground -> active
    res_fg = resolve_target_window("auto", preset, [game_fg], pause_on_unfocused=True)
    assert res_fg["status"] == "matched"
    assert res_fg["active"] is True
    assert res_fg["auto_detected"] is True

    # Manual override to any window works
    res_man = resolve_target_window("manual", preset, [browser, game_bg], manual_hwnd=101)
    assert res_man["status"] == "matched"
    assert res_man["auto_detected"] is False
    assert "[Manual]" in res_man["label"]

    # Monitor fallback always active
    res_mon = resolve_target_window("monitor", preset, [])
    assert res_mon["status"] == "monitor"
    assert res_mon["active"] is True


def test_japanese_ratio_filter_rejects_browser_url_noise() -> None:
    from ocr_engine import is_genuine_japanese_line

    # Real game Japanese lines stay
    assert is_genuine_japanese_line("はじめての芽吹の谷") is True
    assert is_genuine_japanese_line("ピーチィ1体とスターリンクする") is True
    assert is_genuine_japanese_line("編成") is True
    assert is_genuine_japanese_line("キボに乗る") is True

    # Garbled browser/URL OCR lines dropped
    assert is_genuine_japanese_line("a 猷 iq | goog 厄 com/u/0/remote/9b4775bb") is False
    assert is_genuine_japanese_line("朝 Review 4 ゆ llmagosk 聞 yng GeminiNeonHigh") is False
    assert is_genuine_japanese_line("127.0.0.1:8000/overlay 物") is False
    assert is_genuine_japanese_line("ChatGPT GitHub") is False
    assert is_genuine_japanese_line("LexiLensArchit 聞 d") is False


def test_overlay_autofit_expands_and_separates_overlaps() -> None:
    mon = {"left": 0, "top": 0, "width": 1920, "height": 1080, "index": 1}
    covers = build_overlay_covers(
        blocks=[
            {
                "sentence": "最初の長い文章です",
                "display_translation": "This is a much longer English quest description that would definitely clip inside a tiny Japanese OCR box.",
                "kind": "hud",
                "align": "left",
                "box": [60, 200, 120, 22],
            },
            {
                "sentence": "二つ目の文章です",
                "display_translation": "Second objective right below the first one!",
                "kind": "hud",
                "align": "left",
                "box": [60, 226, 120, 22],
            },
        ],
        capture_region=mon,
        monitor=mon,
        font_scale=1.0,
    )
    assert len(covers) == 2
    # Auto-expanded wider & taller than original 120x22 Japanese box
    assert covers[0].w > 260
    assert covers[0].h > 22
    # Overlap separation pushes second box cleanly below first box
    assert covers[1].y >= covers[0].y + covers[0].h + 4


def test_v12_ui_separation_and_window_endpoints(hud_client: TestClient) -> None:
    home = hud_client.get("/")
    assert home.status_code == 200
    assert "Live Overlay" in home.text
    assert "Companion Learn" in home.text
    assert 'id="windowTargetSelect"' in home.text
    assert 'id="liveSessionBtn"' in home.text
    assert "OBS Browser Source (Streaming Only)" in home.text

    wins = hud_client.get("/api/hud/windows")
    assert wins.status_code == 200
    assert "target" in wins.json() and "windows" in wins.json()

    set_win = hud_client.post("/api/hud/window", json={"mode": "monitor", "pause_on_unfocused": True})
    assert set_win.status_code == 200
    assert set_win.json()["target"]["status"] == "monitor"

    sess = hud_client.post("/api/hud/live-session", json={"active": True, "interval_sec": 1.5})
    assert sess.status_code == 200
    assert sess.json()["overlay"]["enabled"] is True

    stop = hud_client.post("/api/hud/live-session", json={"active": False})
    assert stop.status_code == 200
    assert stop.json()["overlay"]["enabled"] is False


def test_smart_autodetect_works_even_from_generic_preset() -> None:
    from game_profiles import GAME_PRESETS, get_preset
    from window_tracker import WindowInfo, resolve_target_window

    azur = WindowInfo(
        hwnd=303,
        title="AzurPromiliaJP",
        process_name="AzurPromiliaJP.exe",
        left=0,
        top=0,
        width=1920,
        height=1080,
        is_foreground=True,
    )
    res = resolve_target_window(
        "auto",
        get_preset("generic"),
        [azur],
        all_presets=GAME_PRESETS,
    )
    assert res["auto_detected"] is True
    assert res["matched_preset_id"] == "azur-promilia"
    assert res["status"] == "matched"
    assert "[Auto-Detected]" in res["label"]

    # Variant exe name without exact match still caught by process_patterns
    azur_alt = WindowInfo(
        hwnd=404,
        title="Game",
        process_name="PromiliaClient.exe",
        left=0,
        top=0,
        width=1920,
        height=1080,
        is_foreground=True,
    )
    res_alt = resolve_target_window(
        "auto",
        get_preset("generic"),
        [azur_alt],
        all_presets=GAME_PRESETS,
    )
    assert res_alt["auto_detected"] is True
    assert res_alt["matched_preset_id"] == "azur-promilia"


def test_winrt_horizontal_word_clustering_splits_hud_buttons_keeps_dialogue() -> None:
    from ocr_engine import split_ocr_words_into_clusters

    hud_words = [
        {"text": "ショップ", "x": 100, "y": 40, "w": 84, "h": 24},
        {"text": "キボ", "x": 300, "y": 40, "w": 42, "h": 24},
        {"text": "図鑑", "x": 344, "y": 40, "w": 44, "h": 24},
        {"text": "農園から出る", "x": 520, "y": 40, "w": 120, "h": 24},
    ]
    hud_clusters = split_ocr_words_into_clusters(hud_words)
    assert [c["text"] for c in hud_clusters] == ["ショップ", "キボ図鑑", "農園から出る"]
    assert hud_clusters[0]["x"] == 100
    assert hud_clusters[1]["x"] == 300
    assert hud_clusters[2]["x"] == 520

    dlg_words = [
        {"text": "今日", "x": 760, "y": 880, "w": 52, "h": 28},
        {"text": "も", "x": 815, "y": 880, "w": 24, "h": 28},
        {"text": "いい", "x": 842, "y": 880, "w": 48, "h": 28},
        {"text": "天気", "x": 894, "y": 880, "w": 52, "h": 28},
    ]
    dlg_clusters = split_ocr_words_into_clusters(dlg_words)
    assert len(dlg_clusters) == 1
    assert dlg_clusters[0]["text"] == "今日もいい天気"


def test_azur_menu_buttons_not_merged_into_dialogue_and_digit_noise_dropped() -> None:
    from ocr_engine import is_genuine_japanese_line

    assert is_genuine_japanese_line("タ0000000,000") is False
    assert is_genuine_japanese_line("キボを呼び戻す") is True

    menu_regions = [
        {"id": 0, "text": "作業台", "box": [420, 880, 90, 32], "norm_box": {"x": 0.22, "y": 0.815, "w": 0.047, "h": 0.03}},
        {"id": 1, "text": "生産", "box": [680, 880, 70, 32], "norm_box": {"x": 0.35, "y": 0.815, "w": 0.036, "h": 0.03}},
        {"id": 2, "text": "装飾", "box": [940, 880, 70, 32], "norm_box": {"x": 0.49, "y": 0.815, "w": 0.036, "h": 0.03}},
        {"id": 3, "text": "冒険", "box": [1200, 880, 70, 32], "norm_box": {"x": 0.625, "y": 0.815, "w": 0.036, "h": 0.03}},
    ]
    grouped = filter_and_group_regions(menu_regions, preset_id="azur-promilia", scan_mode="all")
    assert len(grouped) == 4
    assert all(r["kind"] == "hud" for r in grouped)
    assert [r["text"] for r in grouped] == ["作業台", "生産", "装飾", "冒険"]


def test_overlay_covers_align_to_window_rect() -> None:
    win_rect = {"left": 120, "top": 80, "width": 1600, "height": 900, "index": 1}
    covers = build_overlay_covers(
        blocks=[
            {
                "sentence": "編成",
                "display_translation": "Party",
                "kind": "hud",
                "align": "left",
                "box": [100, 200, 80, 28],
            }
        ],
        capture_region=win_rect,
        monitor=win_rect,
        font_scale=1.0,
    )
    assert len(covers) == 1
    assert 85 <= covers[0].x <= 105
    assert 190 <= covers[0].y <= 205


def test_edge_noise_trimming_improves_db_hit_rate(tmp_path: Path) -> None:
    from translation_db import strip_ocr_edge_noise

    assert strip_ocr_edge_noise("9芽吹の谷へ移動-") == "芽吹の谷へ移動"
    assert strip_ocr_edge_noise("ショップ.") == "ショップ"
    assert strip_ocr_edge_noise("12345") == ""

    db_path = tmp_path / "edge.sqlite"
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE lines (
                key TEXT PRIMARY KEY,
                source_text TEXT NOT NULL,
                speaker TEXT,
                screen_type TEXT,
                is_template INTEGER,
                translation TEXT,
                tier TEXT,
                source TEXT
            );
            CREATE TABLE names (
                source TEXT PRIMARY KEY,
                translation TEXT NOT NULL,
                type TEXT,
                notes TEXT
            );
            """
        )
        conn.execute("INSERT INTO meta VALUES ('game', 'azur-promilia')")
        conn.executemany(
            "INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("芽吹の谷へ移動", "芽吹の谷へ移動", None, "hud", 0, "Travel to Sprout Valley", "reviewed", "batch"),
                ("ショップ", "ショップ", None, "hud", 0, "Shop", "human", "batch"),
            ],
        )
        conn.commit()

    mgr = TranslationDBManager(data_dir=tmp_path / "dbs", config_path=tmp_path / "tr.json")
    mgr.load_active_db(db_path)

    hit_quest = mgr.lookup("9芽吹の谷へ移動-")
    assert hit_quest is not None
    assert hit_quest["translation"] == "Travel to Sprout Valley"
    assert "trimmed" in hit_quest["match_kind"]

    hit_shop = mgr.lookup("ショップ.")
    assert hit_shop is not None
    assert hit_shop["translation"] == "Shop"
    assert hit_shop["match_kind"] in ("bare", "exact+trimmed") or "trimmed" in hit_shop["match_kind"]


def test_sticky_cover_tracker_protects_db_cover_and_expires_on_change() -> None:
    from overlay_hud import OverlayCover
    from overlay_stability import StickyCoverTracker

    w, h = 64, 36
    # Draw a high-contrast text-like stripe inside box (x=0.1..0.4, y=0.2..0.4)
    buf_same = bytearray([40, 40, 40] * (w * h))
    for r in range(8, 13):
        for c in range(8, 24):
            off = (r * w + c) * 3
            if (c + r) % 2 == 0:
                buf_same[off : off + 3] = b"\xf0\xf0\xf0"
    img_a = SimpleRGBImage((w, h), bytes(buf_same))

    # Slight uniform brightness shift only — contrast-normalized patch should stay alive
    buf_bright = bytearray([min(255, b + 15) for b in buf_same])
    img_a_bright = SimpleRGBImage((w, h), bytes(buf_bright))

    # Sharply different pattern inside the patch — sticky cover must expire
    buf_diff = bytearray([40, 40, 40] * (w * h))
    for r in range(8, 13):
        for c in range(8, 24):
            off = (r * w + c) * 3
            if r < 10:
                buf_diff[off : off + 3] = b"\xff\xff\xff"
            else:
                buf_diff[off : off + 3] = b"\x00\x00\x00"
    img_b = SimpleRGBImage((w, h), bytes(buf_diff))

    tracker = StickyCoverTracker(diff_threshold=0.22, max_age_sec=45.0)
    db_cov = OverlayCover(
        x=192, y=216, w=576, h=144, text="Shop", source_jp="ショップ",
        kind="hud", align="left", speaker="",
        norm_x=0.1, norm_y=0.2, norm_w=0.3, norm_h=0.2,
    )
    gloss_cov = OverlayCover(
        x=192, y=216, w=576, h=144, text="shoppe rough", source_jp="ショップ.",
        kind="hud", align="left", speaker="",
        norm_x=0.1, norm_y=0.2, norm_w=0.3, norm_h=0.2,
    )

    merged1, kept1 = tracker.merge_with_new(img_a, [db_cov], ["db"], now=10.0)
    assert kept1 == 0
    assert len(merged1) == 1 and merged1[0].text == "Shop"

    # Overlapping lower-priority gloss cover on unchanged patch -> DB cover stays locked
    merged2, kept2 = tracker.merge_with_new(img_a_bright, [gloss_cov], ["gloss"], now=12.0)
    assert kept2 == 1
    assert len(merged2) == 1 and merged2[0].text == "Shop"

    # Changed patch pixels -> old DB cover expires and new cover replaces it
    merged3, kept3 = tracker.merge_with_new(img_b, [gloss_cov], ["gloss"], now=14.0)
    assert kept3 == 0
    assert len(merged3) == 1 and merged3[0].text == "shoppe rough"


def test_menu_recall_cache_restores_menu_without_ocr() -> None:
    from overlay_hud import OverlayCover
    from overlay_stability import MenuRecallCache

    w, h = 64, 36
    buf_menu = bytearray([30, 30, 30] * (w * h))
    for r in range(6, 28, 6):
        for c in range(8, 56):
            off = (r * w + c) * 3
            buf_menu[off : off + 3] = b"\xd0\xd0\xd0"
    img_menu = SimpleRGBImage((w, h), bytes(buf_menu))

    # Tiny 1-pixel change -> should recall
    buf_near = bytearray(buf_menu)
    buf_near[0:3] = b"\xff\xff\xff"
    img_near = SimpleRGBImage((w, h), bytes(buf_near))

    # Completely different frame -> should miss
    img_other = SimpleRGBImage((w, h), bytes([220, 220, 220] * (w * h)))

    cache = MenuRecallCache(max_entries=8, grid_w=32, grid_h=18)
    covers = [
        OverlayCover(x=100, y=100, w=200, h=40, text="Shop", source_jp="ショップ", norm_x=0.05, norm_y=0.09, norm_w=0.1, norm_h=0.04),
        OverlayCover(x=100, y=160, w=200, h=40, text="Bag", source_jp="バッグ", norm_x=0.05, norm_y=0.15, norm_w=0.1, norm_h=0.04),
        OverlayCover(x=100, y=220, w=200, h=40, text="Party", source_jp="編成", norm_x=0.05, norm_y=0.20, norm_w=0.1, norm_h=0.04),
    ]
    blocks = [
        {"sentence": "ショップ", "display_translation": "Shop", "translation_source": "db"},
        {"sentence": "バッグ", "display_translation": "Bag", "translation_source": "db"},
        {"sentence": "編成", "display_translation": "Party", "translation_source": "db"},
    ]

    # Too few verified blocks (<3) must not be remembered
    assert cache.remember(img_menu, covers[:2], blocks[:2], 0, {"sentence": "ショップ"}) is False
    assert cache.count() == 0

    # >=3 verified blocks remembered and recalled
    assert cache.remember(img_menu, covers, blocks, 0, {"sentence": "ショップ"}) is True
    assert cache.count() == 1

    recalled = cache.recall(img_near)
    assert recalled is not None
    assert len(recalled["covers"]) == 3
    assert [c.text for c in recalled["covers"]] == ["Shop", "Bag", "Party"]

    assert cache.recall(img_other) is None


def test_overlay_db_only_hides_gloss_on_overlay_keeps_companion_blocks(
    hud_client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_bytes = _make_sample_sqlite(tmp_path / "db_only.sqlite")
    up = hud_client.post(
        "/api/hud/db/upload",
        files={"file": ("azur-promilia.en.test.sqlite", db_bytes, "application/octet-stream")},
    )
    assert up.status_code == 200

    # Confirm /api/hud/status exposes v1.2.2 stability telemetry fields
    st_json = hud_client.get("/api/hud/status").json()
    assert st_json["overlay_db_only"] is True
    assert "sticky_cover_count" in st_json
    assert "menu_recall_count" in st_json
    assert "recall_hits" in st_json

    fake_img = SimpleRGBImage((64, 36), bytes([50, 50, 50] * (64 * 36)))
    fake_regions = [
        {"id": 0, "text": "おはよう！", "box": [10, 10, 20, 8], "norm_box": {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.06}},
        {"id": 1, "text": "未知の文章です", "box": [10, 22, 20, 8], "norm_box": {"x": 0.1, "y": 0.5, "w": 0.3, "h": 0.06}},
    ]
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {"language": "ja", "text": "", "regions": fake_regions, "region_count": 2, "engine": "mock", "processing_ms": 1.0, "warning": None},
    )
    monkeypatch.setattr(main.runtime, "overlay_db_only", True)
    monkeypatch.setattr(main.runtime.overlay_hud, "show_hud_covers", True)

    # DB-only ON: gloss block omitted from overlay_covers, kept in blocks for Companion Learn
    res_on = main.runtime.process_image_pipeline(image=fake_img, source="manual")
    assert len(res_on["blocks"]) == 2
    assert {b["translation_source"] for b in res_on["blocks"]} == {"db", "gloss"}
    assert [c["source_jp"] for c in res_on["overlay_covers"]] == ["おはよう！"]

    # DB-only OFF via API: both blocks appear on overlay_covers
    cfg = hud_client.post("/api/hud/overlay", json={"overlay_db_only": False})
    assert cfg.status_code == 200
    assert cfg.json()["overlay_db_only"] is False

    res_off = main.runtime.process_image_pipeline(image=fake_img, source="manual")
    assert len(res_off["blocks"]) == 2
    assert len(res_off["overlay_covers"]) == 2
    assert {c["source_jp"] for c in res_off["overlay_covers"]} == {"おはよう！", "未知の文章です"}


def test_simple_rgb_image_bmp_bytes_valid_header() -> None:
    import struct

    # Width=5 forces row padding ((5 * 3) = 15 -> pad 1 byte -> stride 16)
    w, h = 5, 3
    rgb = bytearray()
    for y in range(h):
        for x in range(w):
            # Distinctive pixel values so bottom-up + BGR swap are both verified
            rgb.extend([10 + x * 20, 50 + y * 30, 200 - x * 10])
    img = SimpleRGBImage((w, h), bytes(rgb))
    bmp = img.to_bmp_bytes()

    assert bmp[:2] == b"BM"
    file_size, _r1, _r2, data_offset = struct.unpack("<IHHI", bmp[2:14])
    assert data_offset == 54
    assert file_size == len(bmp) == 54 + 16 * 3
    dib_size, bw, bh, planes, bpp, compression = struct.unpack("<IiiHHI", bmp[14:34])
    assert (dib_size, bw, bh, planes, bpp, compression) == (40, 5, -3, 1, 24, 0)
    # Top-down BMP stores image top row (y=0, x=0) first: RGB (10, 50, 200) -> BGR (200, 50, 10)
    assert bmp[54:57] == bytes([200, 50, 10])
    # Last byte of padded first row is 0x00
    assert bmp[54 + 15] == 0


def test_trigram_db_lookup_rescues_icon_prefixed_and_truncated_quests(tmp_path: Path) -> None:
    db_path = tmp_path / "trigram.sqlite"
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE lines (
                key TEXT PRIMARY KEY,
                source_text TEXT NOT NULL,
                speaker TEXT,
                screen_type TEXT,
                is_template INTEGER,
                translation TEXT,
                tier TEXT,
                source TEXT
            );
            CREATE TABLE names (
                source TEXT PRIMARY KEY,
                translation TEXT NOT NULL,
                type TEXT,
                notes TEXT
            );
            """
        )
        conn.execute("INSERT INTO meta VALUES ('game', 'azur-promilia')")
        conn.executemany(
            "INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("はじめての芽吹の谷", "はじめての芽吹の谷", None, "hud", 0, "First Time in Sprout Valley", "human", "batch"),
                ("キボファイトをはじめよう！", "キボファイトをはじめよう！", None, "hud", 0, "Let's Start Kibo Duel!", "reviewed", "batch"),
                ("テララと話す", "テララと話す", None, "hud", 0, "Talk to Terara", "human", "batch"),
            ],
        )
        conn.commit()

    mgr = TranslationDBManager(data_dir=tmp_path / "dbs", config_path=tmp_path / "tr.json")
    mgr.load_active_db(db_path)

    hit1 = mgr.lookup(":十ュレめての芽吹の谷")
    assert hit1 is not None and hit1["translation"] == "First Time in Sprout Valley"
    assert hit1["match_kind"] == "trigram"

    hit2 = mgr.lookup(".率.キホファイトをはし:")
    assert hit2 is not None and hit2["translation"] == "Let's Start Kibo Duel!"
    assert hit2["match_kind"] == "trigram"

    hit3 = mgr.lookup("◆テララと話す")
    assert hit3 is not None and hit3["translation"] == "Talk to Terara"


def test_hud_noise_blocks_single_kana_and_symbol_db_hits(
    hud_client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from translation_db import is_valid_hud_db_query

    assert is_valid_hud_db_query("あ") is False
    assert is_valid_hud_db_query("ー:") is False
    assert is_valid_hud_db_query("一") is False
    assert is_valid_hud_db_query("◆") is False
    assert is_valid_hud_db_query("農") is True
    assert is_valid_hud_db_query("編成") is True

    db_path = tmp_path / "noise_db.sqlite"
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE lines (
                key TEXT PRIMARY KEY,
                source_text TEXT NOT NULL,
                speaker TEXT,
                screen_type TEXT,
                is_template INTEGER,
                translation TEXT,
                tier TEXT,
                source TEXT
            );
            CREATE TABLE names (
                source TEXT PRIMARY KEY,
                translation TEXT NOT NULL,
                type TEXT,
                notes TEXT
            );
            """
        )
        conn.executemany(
            "INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("あ", "あ", None, "dialogue", 0, "Oh...", "human", "batch"),
                ("一", "一", None, "hud", 0, "One", "human", "batch"),
                ("おはよう！", "おはよう！", None, "hud", 0, "Good morning!", "human", "batch"),
            ],
        )
        conn.commit()
    main.runtime.translation_db.load_active_db(db_path)

    fake_img = SimpleRGBImage((64, 36), bytes([50, 50, 50] * (64 * 36)))
    fake_regions = [
        {"id": 0, "text": "あ", "box": [1720, 54, 24, 28], "norm_box": {"x": 0.90, "y": 0.05, "w": 0.02, "h": 0.03}},
        {"id": 1, "text": "ー:", "box": [20, 260, 24, 28], "norm_box": {"x": 0.01, "y": 0.24, "w": 0.02, "h": 0.03}},
        {"id": 2, "text": "おはよう！", "box": [76, 300, 140, 30], "norm_box": {"x": 0.04, "y": 0.28, "w": 0.08, "h": 0.03}},
    ]
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {"language": "ja", "text": "", "regions": fake_regions, "region_count": 3, "engine": "mock", "processing_ms": 1.0, "warning": None},
    )
    res = main.runtime.process_image_pipeline(image=fake_img, source="manual")
    assert [c["text"] for c in res["overlay_covers"]] == ["Good morning!"]


def test_sticky_cover_dimming_clears_and_deduplicates_stacked_covers() -> None:
    from overlay_hud import OverlayCover
    from overlay_stability import StickyCoverTracker

    w, h = 64, 36
    buf_base = bytearray([160, 160, 160] * (w * h))
    for r in range(8, 13):
        for c in range(8, 24):
            off = (r * w + c) * 3
            if (c + r) % 2 == 0:
                buf_base[off : off + 3] = b"\xff\xff\xff"
            else:
                buf_base[off : off + 3] = b"\x50\x50\x50"
    img_base = SimpleRGBImage((w, h), bytes(buf_base))
    # Dimmed modal overlay: uniform -60 brightness shift keeps contrast signature similar
    img_dimmed = SimpleRGBImage((w, h), bytes([max(0, b - 60) for b in buf_base]))

    tracker = StickyCoverTracker(diff_threshold=0.22, max_age_sec=45.0, mean_shift_threshold=34.0)
    cov1 = OverlayCover(
        x=76, y=291, w=143, h=31, text="Talk to Terara", source_jp="テララと話す",
        kind="hud", align="left", speaker="",
        norm_x=0.04, norm_y=0.27, norm_w=0.08, norm_h=0.03,
    )
    cov1_shifted = OverlayCover(
        x=76, y=328, w=143, h=31, text="Talk to Terara", source_jp="ルルカと話す",
        kind="hud", align="left", speaker="",
        norm_x=0.04, norm_y=0.30, norm_w=0.08, norm_h=0.03,
    )

    # Identical text within small vertical radius deduplicates to a single cover
    merged, _kept = tracker.merge_with_new(img_base, [cov1, cov1_shifted], ["db", "db"], now=1.0)
    assert len(merged) == 1
    assert merged[0].text == "Talk to Terara"

    # Dimming shift (-60 mean luma) expires the sticky cover even though contrast stays similar
    alive = tracker.filter_alive(img_dimmed, now=2.0)
    assert alive == []


def test_autowatch_scene_change_clears_sticky_and_empty_cutscene_hides_overlay(
    hud_client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_bytes = _make_sample_sqlite(tmp_path / "scene.sqlite")
    hud_client.post(
        "/api/hud/db/upload",
        files={"file": ("azur-promilia.en.test.sqlite", db_bytes, "application/octet-stream")},
    )
    cleared_calls = []
    monkeypatch.setattr(main.runtime.overlay_hud, "update_covers", lambda covs: cleared_calls.append(list(covs)))

    img1 = SimpleRGBImage((64, 36), bytes([40, 40, 40] * (64 * 36)))
    img2 = SimpleRGBImage((64, 36), bytes([200, 200, 200] * (64 * 36)))

    monkeypatch.setattr(main.runtime.capture_manager, "get_last_change_ratio", lambda: 0.10)
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {
            "language": "ja",
            "text": "おはよう！",
            "regions": [{"id": 0, "text": "おはよう！", "box": [76, 300, 140, 30], "norm_box": {"x": 0.04, "y": 0.28, "w": 0.08, "h": 0.03}}],
            "region_count": 1,
            "engine": "mock",
            "processing_ms": 1.0,
            "warning": None,
        },
    )
    main.runtime.menu_recall.clear()
    main.runtime.sticky_tracker.clear()
    monkeypatch.setattr(main.runtime, "latest_capture", None)
    monkeypatch.setattr(main.runtime, "_last_autowatch_signature", "")
    monkeypatch.setattr(main.runtime, "_last_autowatch_sentences", set())
    main.runtime.process_image_pipeline(image=img1, source="auto_watch")
    assert main.runtime.sticky_tracker.count() == 1

    # Large empty scene transition (cutscene/loading, grid >= 35%) clears sticky & hides overlay
    monkeypatch.setattr(main.runtime.capture_manager, "get_last_change_ratio", lambda: 0.90)
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {
            "language": "ja",
            "text": "",
            "regions": [],
            "region_count": 0,
            "engine": "mock",
            "processing_ms": 1.0,
            "warning": None,
        },
    )
    res_empty = main.runtime.process_image_pipeline(image=img2, source="auto_watch")
    assert main.runtime.sticky_tracker.count() == 0
    assert cleared_calls[-1] == []
    # Companion Learn state is still preserved
    assert res_empty is not None and res_empty["block_count"] == 1


def test_azur_quest_tracker_merges_wrapped_continuation_line() -> None:
    regions = [
        {
            "id": 0,
            "text": "・農園でキボの食堂を建設し、配置",
            "box": [40, 290, 290, 26],
            "norm_box": {"x": 0.02, "y": 0.268, "w": 0.15, "h": 0.024},
        },
        {
            "id": 1,
            "text": "する",
            "box": [42, 320, 48, 26],
            "norm_box": {"x": 0.022, "y": 0.296, "w": 0.025, "h": 0.024},
        },
        {
            "id": 2,
            "text": "◆テララと話す",
            "box": [40, 355, 130, 26],
            "norm_box": {"x": 0.02, "y": 0.329, "w": 0.068, "h": 0.024},
        },
    ]
    grouped = filter_and_group_regions(regions, preset_id="azur-promilia", scan_mode="all")
    assert len(grouped) == 2
    assert grouped[0]["text"] == "・農園でキボの食堂を建設し、配置する"
    assert grouped[1]["text"] == "◆テララと話す"


def test_self_learning_ocr_fix_memory_and_user_override_priority(
    hud_client: TestClient,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "learn.sqlite"
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE lines (
                key TEXT PRIMARY KEY,
                source_text TEXT NOT NULL,
                speaker TEXT,
                screen_type TEXT,
                is_template INTEGER,
                translation TEXT,
                tier TEXT,
                source TEXT
            );
            CREATE TABLE names (
                source TEXT PRIMARY KEY,
                translation TEXT NOT NULL,
                type TEXT,
                notes TEXT
            );
            """
        )
        conn.execute(
            "INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("はじめての芽吹の谷", "はじめての芽吹の谷", None, "hud", 0, "First Time in Sprout Valley", "human", "batch"),
        )
        conn.commit()
    main.runtime.translation_db.load_active_db(db_path)

    # First lookup hits trigram and auto-learns the OCR quirk
    hit_first = main.runtime.translation_db.lookup(":十ュレめての芽吹の谷")
    assert hit_first is not None and hit_first["match_kind"] == "trigram"
    # Second lookup hits learned_ocr memory directly
    hit_second = main.runtime.translation_db.lookup(":十ュレめての芽吹の谷")
    assert hit_second is not None and hit_second["match_kind"] == "learned_ocr"
    assert hit_second["translation"] == "First Time in Sprout Valley"
    assert main.runtime.translation_db.get_status()["learned_ocr_count"] == 1

    # Save a user override via FastAPI route -> takes #1 priority
    ov = hud_client.post(
        "/api/hud/override",
        json={"source_text": "はじめての芽吹の谷", "translation": "My Custom Valley Title"},
    )
    assert ov.status_code == 200
    assert ov.json()["hud"]["translation_db"]["user_override_count"] == 1
    ov_hit = main.runtime.translation_db.lookup("はじめての芽吹の谷")
    assert ov_hit is not None
    assert ov_hit["source"] == "override"
    assert ov_hit["translation"] == "My Custom Valley Title"

    # Starlette fallback parity for /api/hud/override
    star_client = TestClient(main._create_starlette_app())
    del_res = star_client.post(
        "/api/hud/override",
        json={"source_text": "はじめての芽吹の谷", "delete": True},
    )
    assert del_res.status_code == 200
    assert main.runtime.translation_db.get_status()["user_override_count"] == 0

    # Internal learned_memory.sqlite must never be auto-selected or overwritten by uploads
    fresh_mgr = TranslationDBManager(data_dir=tmp_path / "empty_dbs", config_path=tmp_path / "tr_empty.json")
    assert fresh_mgr._find_default_db() is None
    assert fresh_mgr._safe_filename("learned_memory.sqlite") != "learned_memory.sqlite"


def test_persistent_menu_recall_cache_survives_restart(tmp_path: Path) -> None:
    from overlay_hud import OverlayCover
    from overlay_stability import MenuRecallCache

    cache_file = tmp_path / "menu_recall_cache.json"
    w, h = 64, 36
    buf_menu = bytearray([35, 35, 35] * (w * h))
    for r in range(6, 28, 6):
        for c in range(8, 56):
            off = (r * w + c) * 3
            buf_menu[off : off + 3] = b"\xd8\xd8\xd8"
    img_menu = SimpleRGBImage((w, h), bytes(buf_menu))

    covers = [
        OverlayCover(x=100, y=100, w=200, h=40, text="Shop", source_jp="ショップ", norm_x=0.05, norm_y=0.09, norm_w=0.1, norm_h=0.04),
        OverlayCover(x=100, y=160, w=200, h=40, text="Bag", source_jp="バッグ", norm_x=0.05, norm_y=0.15, norm_w=0.1, norm_h=0.04),
        OverlayCover(x=100, y=220, w=200, h=40, text="Party", source_jp="編成", norm_x=0.05, norm_y=0.20, norm_w=0.1, norm_h=0.04),
    ]
    blocks = [
        {"sentence": "ショップ", "sentence_romaji": "shoppu", "display_translation": "Shop", "translation_source": "db"},
        {"sentence": "バッグ", "sentence_romaji": "baggu", "display_translation": "Bag", "translation_source": "db"},
        {"sentence": "編成", "sentence_romaji": "hensei", "display_translation": "Party", "translation_source": "db"},
    ]

    cache1 = MenuRecallCache(max_entries=8, storage_path=cache_file)
    assert cache1.remember(img_menu, covers, blocks, 0, {"sentence": "ショップ"}) is True
    assert cache_file.exists()

    # Simulate app restart with a fresh cache instance pointing at the same file
    cache2 = MenuRecallCache(max_entries=8, storage_path=cache_file)
    assert cache2.count() == 1
    recalled = cache2.recall(img_menu)
    assert recalled is not None
    assert [c.text for c in recalled["covers"]] == ["Shop", "Bag", "Party"]
    assert recalled["blocks"][0]["sentence_romaji"] == "shoppu"


def test_word_progress_known_words_and_seen_counts_api(hud_client: TestClient) -> None:
    # Seed seen counts
    updated = main.runtime.word_progress.record_seen_tokens(
        [
            {"surface": "農園", "base_form": "農園", "pos": "noun"},
            {"surface": "話す", "base_form": "話す", "pos": "verb"},
            {"surface": "の", "base_form": "の", "pos": "particle"},
        ]
    )
    assert updated == 2

    prog = hud_client.get("/api/learning/progress")
    assert prog.status_code == 200
    assert prog.json()["seen_counts"]["農園"] == 1
    assert "の" not in prog.json()["seen_counts"]

    # Mark known via FastAPI
    mk = hud_client.post("/api/learning/known", json={"word": "農園", "known": True})
    assert mk.status_code == 200
    assert "農園" in mk.json()["known_words"]

    # Starlette fallback parity
    star_client = TestClient(main._create_starlette_app())
    assert star_client.get("/api/learning/progress").status_code == 200
    unmk = star_client.post("/api/learning/known", json={"word": "農園", "known": False})
    assert unmk.status_code == 200
    assert "農園" not in unmk.json()["known_words"]


def test_live_feed_syncs_all_covered_items_with_romaji_and_deduped_history(
    hud_client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_bytes = _make_sample_sqlite(tmp_path / "feed.sqlite")
    hud_client.post(
        "/api/hud/db/upload",
        files={"file": ("azur-promilia.en.test.sqlite", db_bytes, "application/octet-stream")},
    )
    monkeypatch.setattr(main.runtime, "hud_game_preset", "azur-promilia")

    fake_img = SimpleRGBImage((64, 36), bytes([50, 50, 50] * (64 * 36)))
    fake_regions = [
        {"id": 0, "text": "繊維", "box": [76, 120, 80, 28], "norm_box": {"x": 0.04, "y": 0.11, "w": 0.05, "h": 0.03}},
        {"id": 1, "text": "おはよう！", "box": [780, 900, 320, 38], "norm_box": {"x": 0.41, "y": 0.83, "w": 0.17, "h": 0.04}},
    ]
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {"language": "ja", "text": "", "regions": fake_regions, "region_count": 2, "engine": "mock", "processing_ms": 1.0, "warning": None},
    )

    res1 = main.runtime.process_image_pipeline(image=fake_img, source="manual")
    cur = res1["current_screen_lines"]
    assert len(cur) == 2
    # Dialogue pinned first with romaji and tokens populated
    assert cur[0]["kind"] == "dialogue"
    assert cur[0]["sentence"] == "おはよう！"
    assert cur[0]["sentence_romaji"]
    assert isinstance(cur[0]["tokens"], list) and len(cur[0]["tokens"]) >= 1
    assert cur[1]["sentence"] == "繊維"

    # Re-processing same screen deduplicates History (still 2 entries, not 4)
    main.runtime.process_image_pipeline(image=fake_img, source="manual")
    st = hud_client.get("/api/hud/status").json()
    assert len(st["current_screen_lines"]) == 2
    assert len(st["recent_live_lines"]) == 2


def test_v124_live_feed_ui_controls_present(hud_client: TestClient) -> None:
    home = hud_client.get("/")
    assert home.status_code == 200
    for elem_id in (
        'id="feedTabNowBtn"',
        'id="feedTabHistoryBtn"',
        'id="feedRomajiCheck"',
        'id="feedFuriganaCheck"',
        'id="feedLearningStats"',
    ):
        assert elem_id in home.text


def test_show_speaker_false_hides_standalone_speaker_and_character_names(
    hud_client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "names_types.sqlite"
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE lines (
                key TEXT PRIMARY KEY,
                source_text TEXT NOT NULL,
                speaker TEXT,
                screen_type TEXT,
                is_template INTEGER,
                translation TEXT,
                tier TEXT,
                source TEXT
            );
            CREATE TABLE names (
                source TEXT PRIMARY KEY,
                translation TEXT NOT NULL,
                type TEXT,
                notes TEXT
            );
            """
        )
        conn.execute("INSERT INTO meta VALUES ('game', 'azur-promilia')")
        conn.execute(
            "INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("閉じる", "閉じる", None, "hud", 0, "Close", "human", "batch"),
        )
        conn.executemany(
            "INSERT INTO names VALUES (?, ?, ?, ?)",
            [
                ("ルルカ", "Luruka", "character", ""),
                ("ルミィ", "Lumi", "character", ""),
                ("ノノ", "Nono", "character", ""),
                ("星結の丘", "Starbond Hill", "place", ""),
            ],
        )
        conn.commit()

    up = hud_client.post(
        "/api/hud/db/upload",
        files={"file": ("azur-promilia.en.v126.sqlite", db_path.read_bytes(), "application/octet-stream")},
    )
    assert up.status_code == 200
    assert main.runtime.translation_db.is_character_name("ルルカ") is True
    assert main.runtime.translation_db.is_character_name("星結の丘") is False

    # Non-character names table entries resolve in lookup()
    place_hit = main.runtime.translation_db.lookup("星結の丘")
    assert place_hit is not None
    assert place_hit["translation"] == "Starbond Hill"
    assert place_hit["name_type"] == "place"

    # Key prompt spacing fix
    from translation_db import format_key_prompts
    assert format_key_prompts("Quick WheelMainInput/OpenWheel") == "Quick Wheel [Open Wheel]"

    monkeypatch.setattr(main.runtime, "hud_game_preset", "azur-promilia")
    monkeypatch.setattr(main.runtime, "hud_scan_mode", "all")
    monkeypatch.setattr(main.runtime.overlay_hud, "show_hud_covers", True)

    fake_img = SimpleRGBImage((64, 36), bytes([50, 50, 50] * (64 * 36)))
    fake_regions = [
        # Standalone centered nameplate in speaker band (no dialogue row below)
        {"id": 0, "text": "ルルカ", "box": [860, 820, 120, 32], "norm_box": {"x": 0.45, "y": 0.76, "w": 0.06, "h": 0.03}},
        # Character name appearing outside speaker band
        {"id": 1, "text": "ノノ", "box": [200, 300, 80, 28], "norm_box": {"x": 0.10, "y": 0.28, "w": 0.04, "h": 0.03}},
        # Centered UI button in speaker band must remain visible
        {"id": 2, "text": "閉じる", "box": [880, 820, 100, 30], "norm_box": {"x": 0.46, "y": 0.77, "w": 0.05, "h": 0.03}},
        # Place name from names table must remain visible
        {"id": 3, "text": "星結の丘", "box": [100, 120, 140, 30], "norm_box": {"x": 0.05, "y": 0.11, "w": 0.07, "h": 0.03}},
    ]
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {"language": "ja", "text": "", "regions": fake_regions, "region_count": 4, "engine": "mock", "processing_ms": 1.0, "warning": None},
    )

    # With show_speaker=False: Luruka & Nono hidden; Close & Starbond Hill visible
    hud_client.post("/api/hud/overlay", json={"show_speaker": False})
    res_off = main.runtime.process_image_pipeline(image=fake_img, source="manual")
    shown_off = {c["text"] for c in res_off["overlay_covers"]}
    assert "Luruka" not in shown_off
    assert "Nono" not in shown_off
    assert "Close" in shown_off
    assert "Starbond Hill" in shown_off

    # Turning show_speaker=True restores character names
    reproj = hud_client.post("/api/hud/overlay", json={"show_speaker": True}).json()
    shown_on = {c["text"] for c in reproj["overlay_covers"]}
    assert "Luruka" in shown_on
    assert "Nono" in shown_on


def test_cutscene_clear_resets_autowatch_signature_so_returning_scene_redraws(
    hud_client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_bytes = _make_sample_sqlite(tmp_path / "cutscene.sqlite")
    hud_client.post(
        "/api/hud/db/upload",
        files={"file": ("azur-promilia.en.cutscene.sqlite", db_bytes, "application/octet-stream")},
    )
    monkeypatch.setattr(main.runtime, "hud_game_preset", "azur-promilia")
    monkeypatch.setattr(main.runtime, "hud_scan_mode", "all")
    main.runtime.latest_capture = None
    main.runtime._last_autowatch_signature = ""
    main.runtime._last_autowatch_sentences = set()
    main.runtime.sticky_tracker.clear()

    img = SimpleRGBImage((64, 36), bytes([40, 40, 40] * (64 * 36)))
    world_regions = [
        {"id": 0, "text": "おはよう！", "box": [780, 900, 320, 38], "norm_box": {"x": 0.41, "y": 0.83, "w": 0.17, "h": 0.04}},
    ]
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {"language": "ja", "text": "", "regions": world_regions, "region_count": 1, "engine": "mock", "processing_ms": 1.0, "warning": None},
    )
    monkeypatch.setattr(main.runtime.capture_manager, "get_last_change_ratio", lambda: 0.50)

    first = main.runtime.process_image_pipeline(image=img, source="auto_watch")
    assert len(first["overlay_covers"]) == 1
    assert main.runtime.overlay_hud.get_status()["cover_count"] == 1

    # Empty cutscene clears covers AND resets _last_autowatch_signature
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {"language": "ja", "text": "", "regions": [], "region_count": 0, "engine": "mock", "processing_ms": 1.0, "warning": None},
    )
    monkeypatch.setattr(main.runtime.capture_manager, "get_last_change_ratio", lambda: 0.60)
    main.runtime.process_image_pipeline(image=img, source="auto_watch")
    assert main.runtime.overlay_hud.get_status()["cover_count"] == 0
    assert main.runtime._last_autowatch_signature == ""
    assert main.runtime._last_autowatch_sentences == set()

    # Returning to the exact same overworld line MUST redraw instead of skipping
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {"language": "ja", "text": "", "regions": world_regions, "region_count": 1, "engine": "mock", "processing_ms": 1.0, "warning": None},
    )
    monkeypatch.setattr(main.runtime.capture_manager, "get_last_change_ratio", lambda: 0.10)
    returned = main.runtime.process_image_pipeline(image=img, source="auto_watch")
    assert main.runtime.overlay_hud.get_status()["cover_count"] == 1
    assert len(returned["overlay_covers"]) == 1


def test_icon_noise_0no_rejected_and_adjacent_quests_not_merged() -> None:
    from game_profiles import filter_and_group_regions
    from ocr_engine import is_genuine_japanese_line

    for noisy in ("0の", "0つ", "◎の", "2ま", "こ", "う", "ラ", "し"):
        assert is_genuine_japanese_line(noisy) is False, f"expected noise rejected: {noisy}"
    for valid in ("鍛", "旅", "はい", "地図", "マップ", "おはよう！"):
        assert is_genuine_japanese_line(valid) is True, f"expected valid JP kept: {valid}"

    # Two distinct adjacent quests must NOT merge into one
    separate_quests = [
        {"text": "・大狼の像へ向かう", "box": [40, 260, 200, 24], "norm_box": {"x": 0.02, "y": 0.24, "w": 0.10, "h": 0.022}},
        {"text": "輝かしい記憶・", "box": [40, 300, 160, 24], "norm_box": {"x": 0.02, "y": 0.278, "w": 0.08, "h": 0.022}},
    ]
    grouped_sep = filter_and_group_regions(separate_quests, preset_id="azur-promilia", scan_mode="all")
    assert len(grouped_sep) == 2

    # Short wrapped continuation line right underneath ('する') MUST still merge
    wrapped_quest = [
        {"text": "ピーチィを牧場に配置", "box": [40, 260, 220, 24], "norm_box": {"x": 0.02, "y": 0.24, "w": 0.11, "h": 0.022}},
        {"text": "する", "box": [40, 290, 48, 22], "norm_box": {"x": 0.02, "y": 0.270, "w": 0.025, "h": 0.020}},
    ]
    grouped_wrap = filter_and_group_regions(wrapped_quest, preset_id="azur-promilia", scan_mode="all")
    assert len(grouped_wrap) == 1
    assert grouped_wrap[0]["text"] == "ピーチィを牧場に配置する"


def test_icon_safe_tight_boxes_clamp_height_and_above_placement() -> None:
    from overlay_hud import build_overlay_covers

    mon = {"left": 0, "top": 0, "width": 1920, "height": 1080}
    blocks = [
        {
            "sentence": "地図",
            "display_translation": "Map",
            "kind": "hud",
            "align": "left",
            "box": [100, 100, 40, 24],
            "norm_box": {"x": 100 / 1920, "y": 100 / 1080, "w": 40 / 1920, "h": 24 / 1080},
        },
        {
            "sentence": "手を振る",
            "display_translation": "Wave",
            "kind": "hud",
            "align": "right",
            "box": [1015, 119, 289, 170],  # artificially bloated OCR box height
            "norm_box": {"x": 1015 / 1920, "y": 119 / 1080, "w": 289 / 1920, "h": 170 / 1080},
        },
    ]

    covers_tight = build_overlay_covers(blocks, None, mon, placement="cover")
    map_cov = next(c for c in covers_tight if c.text == "Map")
    wave_cov = next(c for c in covers_tight if c.text == "Wave")

    # Dropped forced 96px minimum width & left-aligned starts cleanly at icon text edge (100px)
    assert map_cov.w < 96
    assert map_cov.x == 100
    # Bloated 170px OCR height clamped snugly to measured text height
    assert wave_cov.h < 60
    assert wave_cov.x + wave_cov.w <= 1015 + 289 + 4

    # placement="above" floats HUD labels above the original button text
    covers_above = build_overlay_covers(blocks, None, mon, placement="above")
    map_above = next(c for c in covers_above if c.text == "Map")
    assert map_above.y + map_above.h <= 100


def test_in_place_updater_updates_code_preserves_user_data_and_routes(
    hud_client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import zipfile
    import app_updater

    assert app_updater.is_newer_version("v1.3.2", "1.3.1") is True
    assert app_updater.is_newer_version("v1.3.1", "1.3.1") is False
    fa_home = hud_client.get("/")
    assert 'id="appVersionBadge"' in fa_home.text
    assert "no-store" in fa_home.headers.get("cache-control", "").lower()
    fa_js = hud_client.get("/static/app.js")
    assert fa_js.status_code == 200
    assert "no-store" in fa_js.headers.get("cache-control", "").lower()
    assert hud_client.get("/api/status").json()["version"] == app_updater.APP_VERSION

    # Build a synthetic GitHub release zipball with protected user dirs & traversal attempt
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        prefix = "akmalzurkanain-LexiLens-abc1234"
        zf.writestr(f"{prefix}/main.py", "# updated main\n")
        zf.writestr(f"{prefix}/Start-LexiLens.bat", "@echo off\necho hi\n")
        zf.writestr(f"{prefix}/ui/app.js", "// updated js\n")
        zf.writestr(f"{prefix}/data/saved_vocab.csv", "WIPED")
        zf.writestr(f"{prefix}/glossaries/general.json", "{}")
        zf.writestr(f"{prefix}/logs/runtime.log", "WIPED")
        zf.writestr(f"{prefix}/.tools/psf-python/python.exe", "WIPED")
        zf.writestr(f"{prefix}/../evil.py", "PWNED")

    app_root = tmp_path / "lexilens_app"
    (app_root / "data").mkdir(parents=True)
    (app_root / "glossaries").mkdir(parents=True)
    (app_root / "logs").mkdir(parents=True)
    (app_root / ".tools" / "psf-python").mkdir(parents=True)
    (app_root / "data" / "saved_vocab.csv").write_text("KEEP_VOCAB", encoding="utf-8")
    (app_root / "glossaries" / "general.json").write_text('{"keep": true}', encoding="utf-8")
    (app_root / "logs" / "runtime.log").write_text("KEEP_LOG", encoding="utf-8")
    (app_root / ".tools" / "psf-python" / "python.exe").write_text("KEEP_PY", encoding="utf-8")

    res = app_updater.apply_update_from_zip_bytes(buf.getvalue(), app_root)
    assert res["ok"] is True
    assert set(res["updated_files"]) == {"main.py", "Start-LexiLens.bat", "ui/app.js"}
    assert (app_root / "main.py").read_text(encoding="utf-8") == "# updated main\n"
    assert (app_root / "Start-LexiLens.bat").read_bytes() == b"@echo off\r\necho hi\r\n"
    assert (app_root / "ui" / "app.js").read_text(encoding="utf-8") == "// updated js\n"
    # User data 100% preserved and zip-slip blocked
    assert (app_root / "data" / "saved_vocab.csv").read_text(encoding="utf-8") == "KEEP_VOCAB"
    assert (app_root / "glossaries" / "general.json").read_text(encoding="utf-8") == '{"keep": true}'
    assert (app_root / "logs" / "runtime.log").read_text(encoding="utf-8") == "KEEP_LOG"
    assert (app_root / ".tools" / "psf-python" / "python.exe").read_text(encoding="utf-8") == "KEEP_PY"
    assert not (tmp_path / "evil.py").exists()

    # Verify download_and_apply_update avoids Accept: application/octet-stream (HTTP 415 fix)
    dl_headers_seen = []

    class _FakeResp:
        def __init__(self, payload: bytes) -> None:
            self._stream = io.BytesIO(payload)

        def read(self, n: int = -1) -> bytes:
            return self._stream.read(n)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(
        app_updater,
        "check_for_update",
        lambda current_version=app_updater.APP_VERSION, repo=app_updater.GITHUB_REPO, timeout=15.0: {
            "current_version": current_version,
            "latest_version": "1.2.8",
            "tag_name": "v1.2.8",
            "update_available": True,
            "release_url": "https://github.com/akmalzurkanain/LexiLens/releases/tag/v1.2.8",
            "zipball_url": "https://api.github.com/repos/akmalzurkanain/LexiLens/zipball/v1.2.8",
        },
    )

    def _fake_urlopen(req, timeout=30.0):
        dl_headers_seen.append((req.full_url, req.get_header("Accept")))
        return _FakeResp(buf.getvalue())

    monkeypatch.setattr(app_updater.urllib.request, "urlopen", _fake_urlopen)
    dl_root = tmp_path / "dl_app"
    (dl_root / "data").mkdir(parents=True)
    (dl_root / "data" / "saved_vocab.csv").write_text("KEEP_ME", encoding="utf-8")
    dl_res = app_updater.download_and_apply_update(dl_root, current_version="1.2.6")
    assert dl_res["ok"] is True
    assert dl_headers_seen
    for _url, accept in dl_headers_seen:
        assert accept != "application/octet-stream"
    assert (dl_root / "data" / "saved_vocab.csv").read_text(encoding="utf-8") == "KEEP_ME"

    # FastAPI + Starlette parity for /api/app/update-check and /api/hud/overlay (placement/opacity)
    monkeypatch.setattr(
        main,
        "check_for_update",
        lambda current_version=app_updater.APP_VERSION: {
            "current_version": current_version,
            "latest_version": "1.2.6",
            "update_available": False,
        },
    )
    fa_chk = hud_client.get("/api/app/update-check")
    assert fa_chk.status_code == 200 and fa_chk.json()["current_version"] == app_updater.APP_VERSION
    fa_ov = hud_client.post("/api/hud/overlay", json={"placement": "above", "opacity": 0.75})
    assert fa_ov.status_code == 200
    assert fa_ov.json()["overlay"]["placement"] == "above"
    assert fa_ov.json()["overlay"]["opacity"] == 0.75

    st_app = main._create_starlette_app()
    st_client = TestClient(st_app)
    st_chk = st_client.get("/api/app/update-check")
    assert st_chk.status_code == 200 and st_chk.json()["current_version"] == app_updater.APP_VERSION
    st_ov = st_client.post("/api/hud/overlay", json={"placement": "cover", "opacity": 0.9})
    assert st_ov.status_code == 200
    assert st_ov.json()["overlay"]["placement"] == "cover"
    assert st_ov.json()["overlay"]["opacity"] == 0.9
    st_home = st_client.get("/")
    assert "no-store" in st_home.headers.get("cache-control", "").lower()
    st_js = st_client.get("/static/app.js")
    assert st_js.status_code == 200
    assert "no-store" in st_js.headers.get("cache-control", "").lower()


def test_app_restart_and_close_endpoint_fastapi_and_starlette_parity(
    hud_client: TestClient,
    tmp_path: Path,
) -> None:
    import io
    import threading
    import zipfile
    import app_updater

    # UI modal and pending pill are present in served HTML
    home = hud_client.get("/")
    assert home.status_code == 200
    assert 'id="updateModal"' in home.text
    assert 'id="restartPendingBtn"' in home.text

    # Unchanged .bat files are skipped safely instead of rewritten
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("LexiLens-1.3.0/Start-LexiLens.bat", "@echo off\necho same\n")
    bat_root = tmp_path / "bat_test"
    bat_root.mkdir()
    bat_file = bat_root / "Start-LexiLens.bat"
    bat_file.write_bytes(b"@echo off\r\necho same\r\n")
    same_res = app_updater.apply_update_from_zip_bytes(buf.getvalue(), bat_root)
    assert same_res["updated_count"] == 0
    assert same_res["skipped_count"] == 1
    assert bat_file.read_bytes() == b"@echo off\r\necho same\r\n"

    # Without a registered desktop lifecycle callback, returns supported=False cleanly
    main.runtime.set_lifecycle_callback(None)
    assert hud_client.get("/api/status").json()["can_restart"] is False
    un_res = hud_client.post("/api/app/restart", json={"mode": "restart"})
    assert un_res.status_code == 200
    assert un_res.json()["ok"] is False
    assert un_res.json()["supported"] is False

    # Invalid mode returns 400
    bad = hud_client.post("/api/app/restart", json={"mode": "explode"})
    assert bad.status_code == 400

    # With lifecycle callback registered: both FastAPI and Starlette dispatch restart/close
    seen_modes = []
    done_evt = threading.Event()

    def _mock_lifecycle(mode: str) -> None:
        seen_modes.append(mode)
        if len(seen_modes) >= 2:
            done_evt.set()

    try:
        main.runtime.set_lifecycle_callback(_mock_lifecycle)
        assert hud_client.get("/api/status").json()["can_restart"] is True

        fa_res = hud_client.post("/api/app/restart", json={"mode": "restart"})
        assert fa_res.status_code == 200
        assert fa_res.json() == {"ok": True, "supported": True, "mode": "restart"}

        st_client = TestClient(main._create_starlette_app())
        assert st_client.get("/api/status").json()["can_restart"] is True
        st_bad = st_client.post("/api/app/restart", json={"mode": "invalid"})
        assert st_bad.status_code == 400
        st_res = st_client.post("/api/app/restart", json={"mode": "close"})
        assert st_res.status_code == 200
        assert st_res.json() == {"ok": True, "supported": True, "mode": "close"}

        assert done_evt.wait(timeout=2.0)
        assert seen_modes == ["restart", "close"]
    finally:
        main.runtime.set_lifecycle_callback(None)


def test_smart_autodetect_skips_game_launcher_windows() -> None:
    from game_profiles import GAME_PRESETS, get_preset
    from window_tracker import WindowInfo, match_preset_window, resolve_target_window

    preset = get_preset("azur-promilia")
    launcher = WindowInfo(
        hwnd=10,
        title="アズールプロミリア",
        process_name="AZUPRO_JP_Gamelauncher.exe",
        left=100,
        top=100,
        width=1300,
        height=754,
        is_foreground=True,
    )
    game = WindowInfo(
        hwnd=20,
        title="アズールプロミリア",
        process_name="AzurPromiliaJP.exe",
        left=0,
        top=0,
        width=1920,
        height=1080,
        is_foreground=False,
    )

    # Launcher alone: Smart Auto-Detect waits cleanly instead of locking onto launcher
    assert match_preset_window([launcher], preset) is None
    waiting = resolve_target_window(
        mode="auto",
        preset=preset,
        windows=[launcher],
        all_presets=GAME_PRESETS,
    )
    assert waiting["status"] == "waiting"

    # Both open: Smart Auto-Detect picks the real game client over the launcher
    assert match_preset_window([launcher, game], preset) == game
    matched = resolve_target_window(
        mode="auto",
        preset=preset,
        windows=[launcher, game],
        all_presets=GAME_PRESETS,
    )
    assert matched["window"]["process_name"] == "AzurPromiliaJP.exe"

    # Manual picker still allows explicitly targeting the launcher window
    manual = resolve_target_window(
        mode="manual",
        preset=preset,
        windows=[launcher],
        manual_hwnd=10,
        all_presets=GAME_PRESETS,
    )
    assert manual["status"] == "matched"
    assert manual["window"]["process_name"] == "AZUPRO_JP_Gamelauncher.exe"


def test_winrt_worker_safe_unlink_defers_locked_temp_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ocr_engine import _WINRT_WORKER_PS, _WindowsWinRTWorker

    # Worker PS script must load retry bitmap via MemoryStream and dispose before writing JSON
    assert "System.IO.MemoryStream" in _WINRT_WORKER_PS
    assert "[System.IO.File]::ReadAllBytes($imgPath)" in _WINRT_WORKER_PS
    assert "$srcBmp = [System.Drawing.Bitmap]::new($imgPath)" not in _WINRT_WORKER_PS
    dispose_idx = _WINRT_WORKER_PS.index("$srcBmp.Dispose()")
    writeline_idx = _WINRT_WORKER_PS.index("[Console]::Out.WriteLine($outObj)")
    assert dispose_idx < writeline_idx

    worker = _WindowsWinRTWorker()
    locked_file = tmp_path / "locked_frame.bmp"
    locked_file.write_bytes(b"BMtest")

    real_unlink = Path.unlink
    fail_lock = {"active": True}

    def _mock_unlink(self: Path, missing_ok: bool = False) -> None:
        if self == locked_file and fail_lock["active"]:
            raise PermissionError(32, "The process cannot access the file because it is being used by another process")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", _mock_unlink)
    monkeypatch.setattr("ocr_engine.time.sleep", lambda _s: None)

    # While locked: _safe_unlink must NOT raise and must defer the path
    worker._safe_unlink(locked_file)
    assert locked_file.exists()
    assert locked_file in worker._stale_temps

    # Once unlocked: _sweep_stale_temps cleans it up
    fail_lock["active"] = False
    worker._sweep_stale_temps()
    assert not locked_file.exists()
    assert locked_file not in worker._stale_temps


def test_ascii_dialogue_punct_trailing_comma_speaker_and_close_button_protection(
    tmp_path: Path,
) -> None:
    from game_profiles import filter_and_group_regions
    from translation_db import TranslationDBManager

    # 1. ASCII '!' in dialogue line merges with the main dialogue row below it
    dlg_regions = [
        {
            "id": 0,
            "text": "ディティ、",
            "box": [887, 836, 120, 28],
            "norm_box": {"x": 887 / 1920, "y": 836 / 1080, "w": 120 / 1920, "h": 28 / 1080},
        },
        {
            "id": 1,
            "text": "そうなんです!",
            "box": [860, 880, 200, 32],
            "norm_box": {"x": 860 / 1920, "y": 880 / 1080, "w": 200 / 1920, "h": 32 / 1080},
        },
        {
            "id": 2,
            "text": "鷹の連峰にはすごくいい星輝鉱がたくさんあるんですって!",
            "box": [400, 940, 1100, 36],
            "norm_box": {"x": 400 / 1920, "y": 940 / 1080, "w": 1100 / 1920, "h": 36 / 1080},
        },
    ]
    grouped_dlg = filter_and_group_regions(dlg_regions, preset_id="azur-promilia", scan_mode="all")
    dlg_items = [r for r in grouped_dlg if r["kind"] == "dialogue"]
    assert len(dlg_items) == 1
    assert "そうなんです!" in dlg_items[0]["text"]
    assert "鷹の連峰" in dlg_items[0]["text"]
    assert dlg_items[0]["speaker"] == "ディティ、"
    assert dlg_items[0]["norm_box"]["y"] <= 880 / 1080 + 0.001

    # 2. OCR-corrupted close button '閉しる' below tutorial paragraph stays a separate HUD item
    tut_regions = [
        {
            "id": 0,
            "text": "特に注意すべき点として、緊急依頼には制限時間が存在します。早めにフレンドへシェアし、協力して挑戦をクリアしましょう。",
            "box": [460, 810, 1000, 36],
            "norm_box": {"x": 460 / 1920, "y": 810 / 1080, "w": 1000 / 1920, "h": 36 / 1080},
        },
        {
            "id": 1,
            "text": "閉しる",
            "box": [900, 895, 110, 32],
            "norm_box": {"x": 900 / 1920, "y": 895 / 1080, "w": 110 / 1920, "h": 32 / 1080},
        },
    ]
    grouped_tut = filter_and_group_regions(tut_regions, preset_id="azur-promilia", scan_mode="all")
    tut_dlg = [r for r in grouped_tut if r["kind"] == "dialogue"]
    tut_hud = [r for r in grouped_tut if r["kind"] == "hud"]
    assert len(tut_dlg) == 1
    assert "閉しる" not in tut_dlg[0]["text"]
    assert any(r["text"] == "閉しる" for r in tut_hud)

    # 3. is_character_name catches trailing punctuation & npc/lines.speaker entries
    db_path = tmp_path / "spk_check.sqlite"
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE lines (
                key TEXT PRIMARY KEY,
                source_text TEXT NOT NULL,
                speaker TEXT,
                screen_type TEXT,
                is_template INTEGER,
                translation TEXT,
                tier TEXT,
                source TEXT
            );
            CREATE TABLE names (
                source TEXT PRIMARY KEY,
                translation TEXT NOT NULL,
                type TEXT,
                notes TEXT
            );
            """
        )
        conn.execute(
            "INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("こんにちは", "こんにちは", "ディティ", "dialogue", 0, "Hello", "human", "batch"),
        )
        conn.execute("INSERT INTO names VALUES (?, ?, ?, ?)", ("ボアラーガ", "Boaraga", "npc", ""))
        conn.execute("INSERT INTO names VALUES (?, ?, ?, ?)", ("星結の丘", "Starbond Hill", "place", ""))
        conn.commit()

    mgr = TranslationDBManager(data_dir=tmp_path / "dbs", config_path=tmp_path / "cfg.json")
    mgr.load_active_db(db_path)
    assert mgr.is_character_name("ディティ、") is True
    assert mgr.is_character_name("ボアラーガ") is True
    assert mgr.is_character_name("星結の丘") is False


def test_wrapped_tutorial_tooltip_merges_and_above_keeps_tall_paragraph_in_place() -> None:
    from game_profiles import filter_and_group_regions
    from overlay_hud import build_overlay_covers, clean_hud_keybind_label

    # 1. Clean redundant trailing [Action] keybind tags while preserving action sentences
    assert clean_hud_keybind_label("Recall Kibo [Hide Show Pet]", kind="hud") == "Recall Kibo"
    assert clean_hud_keybind_label("Quick Wheel [Input OpenWheel]", kind="hud") == "Quick Wheel"
    assert clean_hud_keybind_label("Ascend [Fly Up]", kind="hud") == "Ascend"
    assert clean_hud_keybind_label("Descend [Fly Fall]", kind="hud") == "Descend"
    assert clean_hud_keybind_label("Press [Evade]", kind="hud") == "Press [Evade]"

    # 2. 4-line wrapped tutorial tooltip merges into 1 region without swallowing bulleted objectives
    tooltip_regions = [
        {
            "id": 0,
            "text": "危機討伐と危機討伐-緊急依頼",
            "box": [1040, 100, 360, 26],
            "norm_box": {"x": 1040 / 1920, "y": 100 / 1080, "w": 360 / 1920, "h": 26 / 1080},
        },
        {
            "id": 1,
            "text": "の報酬を受け取るには、それそ",
            "box": [1040, 134, 360, 26],
            "norm_box": {"x": 1040 / 1920, "y": 134 / 1080, "w": 360 / 1920, "h": 26 / 1080},
        },
        {
            "id": 2,
            "text": "れ晶鍵石と異彩の品鍵石を消費",
            "box": [1040, 168, 360, 26],
            "norm_box": {"x": 1040 / 1920, "y": 168 / 1080, "w": 360 / 1920, "h": 26 / 1080},
        },
        {
            "id": 3,
            "text": "する必要があるんだ。",
            "box": [1040, 202, 260, 26],
            "norm_box": {"x": 1040 / 1920, "y": 202 / 1080, "w": 260 / 1920, "h": 26 / 1080},
        },
        {
            "id": 4,
            "text": "◆依頼を完了する",
            "box": [1040, 238, 220, 26],
            "norm_box": {"x": 1040 / 1920, "y": 238 / 1080, "w": 220 / 1920, "h": 26 / 1080},
        },
    ]
    grouped = filter_and_group_regions(tooltip_regions, preset_id="azur-promilia", scan_mode="all")
    assert len(grouped) == 2
    assert grouped[0]["text"] == "危機討伐と危機討伐-緊急依頼の報酬を受け取るには、それそれ晶鍵石と異彩の品鍵石を消費する必要があるんだ。"
    assert grouped[1]["text"] == "◆依頼を完了する"

    # 3. placement="above" floats compact labels above, but keeps tall paragraphs centered in place
    mon = {"left": 0, "top": 0, "width": 1920, "height": 1080}
    blocks = [
        {
            "sentence": "マップ",
            "display_translation": "Map",
            "kind": "hud",
            "align": "left",
            "box": [1500, 500, 60, 26],
            "norm_box": {"x": 1500 / 1920, "y": 500 / 1080, "w": 60 / 1920, "h": 26 / 1080},
        },
        {
            "sentence": "長い説明",
            "display_translation": "Lately I have been camped out near the Giant Tree Ruins, keeping watch for anything unusual and strange going on with the Kibo living nearby at night.",
            "kind": "hud",
            "align": "left",
            "box": [700, 520, 500, 120],
            "norm_box": {"x": 700 / 1920, "y": 520 / 1080, "w": 500 / 1920, "h": 120 / 1080},
        },
    ]
    covers = build_overlay_covers(blocks, None, mon, placement="above")
    compact = next(c for c in covers if c.text == "Map")
    tall = next(c for c in covers if c.text.startswith("Lately I have been"))
    assert compact.y + compact.h <= 500
    # Tall multi-line paragraph must remain overlapping its own y=[520..640] box, not pushed above 520
    assert tall.y >= 500 and tall.y <= 600


def test_menu_recall_rejects_localized_popup_change() -> None:
    from overlay_hud import OverlayCover
    from overlay_stability import MenuRecallCache

    w, h = 64, 36
    # Base menu image
    base_buf = bytearray([40, 40, 40] * (w * h))
    img_menu = SimpleRGBImage((w, h), bytes(base_buf))

    # Copy with a bright popup card in the top-right corner (~3% global diff, >30% inside top-right tile)
    popup_buf = bytearray(base_buf)
    for r in range(0, 7):
        for c in range(48, 60):
            off = (r * w + c) * 3
            popup_buf[off : off + 3] = b"\xf0\xf0\xf0"
    img_popup = SimpleRGBImage((w, h), bytes(popup_buf))

    covers = [
        OverlayCover(x=100, y=100, w=200, h=40, text="Shop", source_jp="ショップ", norm_x=0.05, norm_y=0.09, norm_w=0.1, norm_h=0.04),
        OverlayCover(x=100, y=160, w=200, h=40, text="Bag", source_jp="バッグ", norm_x=0.05, norm_y=0.15, norm_w=0.1, norm_h=0.04),
        OverlayCover(x=100, y=220, w=200, h=40, text="Party", source_jp="編成", norm_x=0.05, norm_y=0.20, norm_w=0.1, norm_h=0.04),
    ]
    blocks = [
        {"sentence": "ショップ", "display_translation": "Shop", "translation_source": "db"},
        {"sentence": "バッグ", "display_translation": "Bag", "translation_source": "db"},
        {"sentence": "編成", "display_translation": "Party", "translation_source": "db"},
    ]

    cache = MenuRecallCache(max_entries=8, grid_w=32, grid_h=18)
    assert cache.remember(img_menu, covers, blocks, 0, {"sentence": "ショップ"}) is True
    assert cache.recall(img_menu) is not None
    assert cache.recall(img_popup) is None


def test_smart_autodetect_skips_browsers_and_non_game_apps_on_title_match() -> None:
    from game_profiles import GAME_PRESETS, get_preset
    from window_tracker import WindowInfo, match_preset_window, resolve_target_window

    preset = get_preset("azur-promilia")
    opera = WindowInfo(
        hwnd=101,
        title="Azur Promilia - Google Gemini - Opera",
        process_name="opera.exe",
        left=0,
        top=0,
        width=1920,
        height=1032,
        is_foreground=True,
    )
    chrome = WindowInfo(
        hwnd=102,
        title="Azur Promilia Wiki - Google Chrome",
        process_name="chrome.exe",
        left=0,
        top=0,
        width=1920,
        height=1080,
    )
    discord = WindowInfo(
        hwnd=103,
        title="Azur Promilia | General - Discord",
        process_name="Discord.exe",
        left=0,
        top=0,
        width=1280,
        height=800,
    )
    explorer = WindowInfo(
        hwnd=104,
        title="Azur Promilia - File Explorer",
        process_name="explorer.exe",
        left=0,
        top=0,
        width=1000,
        height=700,
    )
    game = WindowInfo(
        hwnd=200,
        title="AzurPromiliaJP",
        process_name="AzurPromiliaJP.exe",
        left=0,
        top=0,
        width=1920,
        height=1080,
        is_foreground=False,
    )

    non_game_windows = [opera, chrome, discord, explorer]
    assert match_preset_window(non_game_windows, preset) is None
    waiting = resolve_target_window(
        mode="auto",
        preset=preset,
        windows=non_game_windows,
        all_presets=GAME_PRESETS,
    )
    assert waiting["status"] == "waiting"

    # Manual picker still allows selecting Opera explicitly
    manual = resolve_target_window(
        mode="manual",
        preset=preset,
        windows=non_game_windows,
        manual_hwnd=opera.hwnd,
        all_presets=GAME_PRESETS,
    )
    assert manual["status"] == "matched"
    assert manual["window"]["process_name"] == "opera.exe"

    # With the real game running alongside Opera, Auto-Detect picks the game client
    assert match_preset_window([*non_game_windows, game], preset) == game


def test_sticky_cover_replaces_stale_db_line_when_new_db_text_differs() -> None:
    from overlay_hud import OverlayCover
    from overlay_stability import StickyCoverTracker

    # Pure black narration background where pixel brightness barely changes between cards
    w, h = 64, 36
    img_black = SimpleRGBImage((w, h), bytes([6, 6, 6] * (w * h)))

    tracker = StickyCoverTracker(diff_threshold=0.22, max_age_sec=45.0)
    card1 = OverlayCover(
        x=480, y=500, w=960, h=64, text="The chief sat right down.", source_jp="村長はそのまま地面に座り",
        kind="dialogue", align="center", norm_x=0.25, norm_y=0.46, norm_w=0.5, norm_h=0.06,
    )
    card2 = OverlayCover(
        x=480, y=500, w=960, h=96, text="As each page of the adventure log was turned...", source_jp="冒険記録を1枚、また1枚とめくるたびに",
        kind="dialogue", align="center", norm_x=0.25, norm_y=0.46, norm_w=0.5, norm_h=0.09,
    )
    gloss_card = OverlayCover(
        x=480, y=500, w=960, h=64, text="adventure rough gloss", source_jp="冒険記録",
        kind="dialogue", align="center", norm_x=0.25, norm_y=0.46, norm_w=0.5, norm_h=0.06,
    )

    m1, k1 = tracker.merge_with_new(img_black, [card1], ["db"], now=10.0)
    assert k1 == 0 and m1[0].text == "The chief sat right down."

    # Same DB text on unchanged black bg -> stays sticky (no jitter)
    m_same, k_same = tracker.merge_with_new(img_black, [card1], ["db"], now=11.0)
    assert k_same == 1 and m_same[0].text == "The chief sat right down."

    # Lower-priority gloss cannot downgrade verified DB cover
    m_gloss, k_gloss = tracker.merge_with_new(img_black, [gloss_card], ["gloss"], now=12.0)
    assert k_gloss == 1 and m_gloss[0].text == "The chief sat right down."

    # New verified DB text replacing old card on black bg -> MUST replace immediately
    m2, k2 = tracker.merge_with_new(img_black, [card2], ["db"], now=13.0)
    assert k2 == 0 and m2[0].text == "As each page of the adventure log was turned..."


def test_centered_black_screen_narration_merges_and_fills_s_placeholders_and_long_keybinds() -> None:
    from game_profiles import filter_and_group_regions
    from overlay_hud import build_overlay_covers, clean_hud_keybind_label
    from translation_db import fill_template, templatize

    # 1. Centered 6-line narration merges cleanly & promotes to wide centered dialogue box
    regions = [
        {"id": 0, "text": "冒険記録を1枚、また1枚とめくるたびに、", "box": [630, 475, 860, 42], "norm_box": {"x": 630/1920, "y": 475/1080, "w": 860/1920, "h": 42/1080}},
        {"id": 1, "text": "細い糸で不思議な品が綴しられているのに気付いた——", "box": [500, 527, 1120, 42], "norm_box": {"x": 500/1920, "y": 527/1080, "w": 1120/1920, "h": 42/1080}},
        {"id": 2, "text": "オレンジ色の琥珀に封しられた胚胎、", "box": [690, 579, 740, 42], "norm_box": {"x": 690/1920, "y": 579/1080, "w": 740/1920, "h": 42/1080}},
        {"id": 3, "text": "燃えるような美しい眼球、", "box": [800, 631, 520, 42], "norm_box": {"x": 800/1920, "y": 631/1080, "w": 520/1920, "h": 42/1080}},
        {"id": 4, "text": "歪んた五体が生えた真紅のタマゴ、", "box": [710, 683, 700, 42], "norm_box": {"x": 710/1920, "y": 683/1080, "w": 700/1920, "h": 42/1080}},
        {"id": 5, "text": "ささやくような金色の指輪・・", "box": [740, 735, 640, 42], "norm_box": {"x": 740/1920, "y": 735/1080, "w": 640/1920, "h": 42/1080}},
    ]
    grouped = filter_and_group_regions(regions, preset_id="azur-promilia", scan_mode="all")
    assert len(grouped) == 1
    assert grouped[0]["kind"] == "dialogue"
    assert grouped[0]["align"] == "center"
    assert "冒険記録" in grouped[0]["text"] and "金色の指輪・・" in grouped[0]["text"]

    mon = {"left": 0, "top": 0, "width": 1920, "height": 1080}
    covers = build_overlay_covers(
        [{**grouped[0], "sentence": grouped[0]["text"], "display_translation": "As each page of the adventure log was turned, you noticed curious objects bound to it with fine thread..."}],
        None,
        mon,
    )
    assert len(covers) == 1
    assert covers[0].w >= 800

    # 2. {s} placeholders filled cleanly from extracted values
    assert fill_template("Order limit: {s}/{s}", templatize("注文上限: 3/5")) == "Order limit: 3/5"
    assert fill_template("Not dispatched: {s}", templatize("未派遣: 2")) == "Not dispatched: 2"

    # 3. Long internal keybind tags (>28 chars inside brackets) stripped cleanly
    assert clean_hud_keybind_label("Quick Wheel [Input Open Quick Wheel Action]", kind="hud") == "Quick Wheel"
    assert clean_hud_keybind_label("Rotate [Page Player Preview Rotate]", kind="hud") == "Rotate"
    assert clean_hud_keybind_label("Press [Evade]", kind="hud") == "Press [Evade]"


def test_wait_for_dialogue_fade_in_settles_growing_line(
    hud_client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "settle.sqlite"
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE lines (
                key TEXT PRIMARY KEY,
                source_text TEXT NOT NULL,
                speaker TEXT,
                screen_type TEXT,
                is_template INTEGER,
                translation TEXT,
                tier TEXT,
                source TEXT
            );
            CREATE TABLE names (source TEXT PRIMARY KEY, translation TEXT NOT NULL, type TEXT, notes TEXT);
            """
        )
        conn.execute(
            "INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("こんにちは世界！", "こんにちは世界！", None, "dialogue", 0, "Hello world!", "human", "batch"),
        )
        conn.commit()

    hud_client.post(
        "/api/hud/db/upload",
        files={"file": ("azur-promilia.en.settle.sqlite", db_path.read_bytes(), "application/octet-stream")},
    )
    monkeypatch.setattr(main.runtime, "hud_game_preset", "azur-promilia")
    monkeypatch.setattr(main.runtime, "wait_for_dialogue_settle", True)
    monkeypatch.setattr(main.runtime, "overlay_db_only", False)

    fake_img = SimpleRGBImage((64, 36), bytes([30, 30, 30] * (64 * 36)))
    ocr_state = {"text": "この冒険記録と記念品は"}

    def _mock_extract(_img: Any) -> Dict[str, Any]:
        return {
            "language": "ja",
            "text": ocr_state["text"],
            "regions": [
                {
                    "id": 0,
                    "text": ocr_state["text"],
                    "box": [400, 900, 900, 40],
                    "norm_box": {"x": 400 / 1920, "y": 900 / 1080, "w": 900 / 1920, "h": 40 / 1080},
                }
            ],
            "region_count": 1,
            "engine": "mock",
            "processing_ms": 1.0,
            "warning": None,
        }

    monkeypatch.setattr(main.runtime.ocr_engine, "extract_regions", _mock_extract)

    # Tick 1: incomplete growing line -> held (no dialogue cover yet)
    r1 = main.runtime.process_image_pipeline(image=fake_img, source="auto_watch")
    assert all(c["kind"] != "dialogue" for c in r1["overlay_covers"])

    # Tick 2: still growing without ending punctuation -> still held
    ocr_state["text"] = "この冒険記録と記念品はわしの大切なもので"
    r2 = main.runtime.process_image_pipeline(image=fake_img, source="auto_watch")
    assert all(c["kind"] != "dialogue" for c in r2["overlay_covers"])

    # Tick 3: identical text on consecutive read (stopped growing) -> shown now!
    r3 = main.runtime.process_image_pipeline(image=fake_img, source="auto_watch")
    assert any(c["kind"] == "dialogue" for c in r3["overlay_covers"])

    # Complete line with terminal punctuation & exact DB hit -> shown immediately on tick 1
    ocr_state["text"] = "こんにちは世界！"
    r4 = main.runtime.process_image_pipeline(image=fake_img, source="auto_watch")
    dlg4 = [c for c in r4["overlay_covers"] if c["kind"] == "dialogue"]
    assert len(dlg4) == 1 and dlg4[0]["text"] == "Hello world!"


def test_pure_python_furigana_resolves_okurigana_and_compounds(tmp_path: Path) -> None:
    from glossary_manager import GlossaryManager
    from nlp_analyzer import JapaneseNLPAnalyzer

    gm = GlossaryManager(tmp_path / "gloss")
    nlp = JapaneseNLPAnalyzer(gm)
    if nlp._jamdict is None:
        pytest.skip("jamdict DB unavailable")
    # Force pure-Python Windows Smart App Control tokenization path
    nlp._tagger = None

    expected = {
        "細い": "ほそい",
        "燃える": "もえる",
        "生えた": "はえた",
        "気付いた": "きづいた",
        "真紅": "しんく",
        "歪んだ": "ゆがんだ",
    }
    for word, want_hira in expected.items():
        res = nlp.analyze_sentence(word, profile_name="general", reveal_all=True)
        assert res["sentence_hiragana"] == want_hira, f"{word}: got {res['sentence_hiragana']!r}, expected {want_hira!r}"


def test_diagnostics_summary_and_zip_bundle_fastapi_and_starlette_parity(
    hud_client: TestClient,
    tmp_path: Path,
) -> None:
    import zipfile as _zf
    import io as _io

    # Verify UI controls are present
    home = hud_client.get("/")
    assert home.status_code == 200
    for elem_id in (
        'id="copyQuickReportBtn"',
        'id="exportLogsZipBtn"',
        'id="openLogsFolderBtn"',
        'id="hudWaitDialogueCheck"',
    ):
        assert elem_id in home.text

    # FastAPI endpoints
    sum_res = hud_client.get("/api/logs/summary")
    assert sum_res.status_code == 200
    assert "LexiLens Diagnostics Report" in sum_res.json()["summary"]

    zip_res = hud_client.get("/api/logs/bundle")
    assert zip_res.status_code == 200
    assert zip_res.headers.get("content-type") == "application/zip"
    with _zf.ZipFile(_io.BytesIO(zip_res.content), "r") as zf:
        assert "summary.txt" in zf.namelist()

    open_res = hud_client.post("/api/logs/open-folder")
    assert open_res.status_code == 200
    assert "opened" in open_res.json()

    # Starlette fallback parity
    star_client = TestClient(main._create_starlette_app())
    assert star_client.get("/api/logs/summary").status_code == 200
    star_zip = star_client.get("/api/logs/bundle")
    assert star_zip.status_code == 200
    assert star_zip.headers.get("content-type") == "application/zip"
    assert star_client.post("/api/logs/open-folder").status_code == 200


def test_dialogue_settle_keeps_active_cover_on_partial_reread_and_garbled_frame(
    hud_client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "steady_dlg.sqlite"
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE lines (
                key TEXT PRIMARY KEY,
                source_text TEXT NOT NULL,
                speaker TEXT,
                screen_type TEXT,
                is_template INTEGER,
                translation TEXT,
                tier TEXT,
                source TEXT
            );
            CREATE TABLE names (source TEXT PRIMARY KEY, translation TEXT NOT NULL, type TEXT, notes TEXT);
            """
        )
        conn.execute(
            "INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "諸君ひとつ頼みがあるもうすこし手を貸してもらえないだろうか",
                "諸君、ひとつ頼みがある。もうすこし手を貸してもらえないだろうか。",
                "ザンク",
                "dialogue",
                0,
                "Friends, I have a favor to ask. Could you lend me a hand a little longer?",
                "human",
                "batch",
            ),
        )
        conn.commit()

    hud_client.post(
        "/api/hud/db/upload",
        files={"file": ("azur-promilia.en.steady.sqlite", db_path.read_bytes(), "application/octet-stream")},
    )
    monkeypatch.setattr(main.runtime, "hud_game_preset", "azur-promilia")
    monkeypatch.setattr(main.runtime, "wait_for_dialogue_settle", True)
    monkeypatch.setattr(main.runtime, "overlay_db_only", True)

    w, h = 64, 36
    img_base = SimpleRGBImage((w, h), bytes([60, 60, 60] * (w * h)))
    # Simulate animated 3D character changing pixels behind translucent dialogue (within luma grace)
    buf_anim = bytearray([68, 68, 68] * (w * h))
    for r in range(24, 36):
        for c in range(10, 54):
            off = (r * w + c) * 3
            if (r + c) % 2 == 0:
                buf_anim[off : off + 3] = b"\x80\x80\x80"
            else:
                buf_anim[off : off + 3] = b"\x18\x18\x18"
    img_anim = SimpleRGBImage((w, h), bytes(buf_anim))

    ocr_state: Dict[str, Any] = {
        "regions": [
            {
                "id": 0,
                "text": "諸君、ひとつ頼みがある。もうすこし手を貸してもらえないだろうか。",
                "box": [400, 900, 1100, 44],
                "norm_box": {"x": 400 / 1920, "y": 900 / 1080, "w": 1100 / 1920, "h": 44 / 1080},
            }
        ]
    }
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {
            "language": "ja",
            "text": "",
            "regions": ocr_state["regions"],
            "region_count": len(ocr_state["regions"]),
            "engine": "mock",
            "processing_ms": 1.0,
            "warning": None,
        },
    )

    # Frame 1: full dialogue shown immediately
    monkeypatch.setattr(main.runtime.capture_manager, "get_last_change_ratio", lambda: 0.42)
    r1 = main.runtime.process_image_pipeline(image=img_base, source="auto_watch")
    assert len(r1["overlay_covers"]) == 1
    assert r1["overlay_covers"][0]["text"].startswith("Friends, I have a favor")

    # Frame 2: partial Line 1 prefix re-read MUST NOT wipe the already-displayed cover
    ocr_state["regions"] = [
        {
            "id": 0,
            "text": "諸君、ひとつ頼みがある。",
            "box": [560, 900, 460, 40],
            "norm_box": {"x": 560 / 1920, "y": 900 / 1080, "w": 460 / 1920, "h": 40 / 1080},
        }
    ]
    monkeypatch.setattr(main.runtime.capture_manager, "get_last_change_ratio", lambda: 0.16)
    r2 = main.runtime.process_image_pipeline(image=img_anim, source="auto_watch")
    assert len(r2["overlay_covers"]) == 1
    assert r2["overlay_covers"][0]["text"].startswith("Friends, I have a favor")

    # Frame 3: single garbled OCR frame (no DB match, animated bg behind dialogue) keeps cover alive
    ocr_state["regions"] = [
        {
            "id": 0,
            "text": "貸1ひ一",
            "box": [800, 900, 120, 32],
            "norm_box": {"x": 800 / 1920, "y": 900 / 1080, "w": 120 / 1920, "h": 32 / 1080},
        }
    ]
    monkeypatch.setattr(main.runtime.capture_manager, "get_last_change_ratio", lambda: 0.22)
    r3 = main.runtime.process_image_pipeline(image=img_anim, source="auto_watch")
    assert len(r3["overlay_covers"]) == 1
    assert r3["overlay_covers"][0]["text"].startswith("Friends, I have a favor")

    # Frame 4: real scene cut (frame_change >= 0.35, 0 regions) clears immediately
    ocr_state["regions"] = []
    monkeypatch.setattr(main.runtime.capture_manager, "get_last_change_ratio", lambda: 0.55)
    main.runtime.process_image_pipeline(image=img_base, source="auto_watch")
    assert main.runtime.overlay_hud.get_status()["cover_count"] == 0


def test_centered_dialogue_snaps_dead_center_and_quick_report_reads_db_keys() -> None:
    from logger_utils import build_diagnostics_summary
    from overlay_hud import build_overlay_covers

    mon = {"left": 0, "top": 0, "width": 1920, "height": 1080}
    c1 = build_overlay_covers(
        [
            {
                "sentence": "テスト",
                "display_translation": "Friends, I have a favor to ask.",
                "kind": "dialogue",
                "align": "center",
                "box": [540, 900, 800, 44],
                "norm_box": {"x": 540 / 1920, "y": 900 / 1080, "w": 800 / 1920, "h": 44 / 1080},
            }
        ],
        None,
        mon,
    )[0]
    c2 = build_overlay_covers(
        [
            {
                "sentence": "テスト",
                "display_translation": "Friends, I have a favor to ask.",
                "kind": "dialogue",
                "align": "center",
                "box": [570, 900, 800, 44],
                "norm_box": {"x": 570 / 1920, "y": 900 / 1080, "w": 800 / 1920, "h": 44 / 1080},
            }
        ],
        None,
        mon,
    )[0]
    # Both jittered OCR boxes snap to exact dead-center of 1920px monitor
    assert c1.x == c2.x
    assert c1.x == (1920 - c1.w) // 2

    report = build_diagnostics_summary(
        {
            "version": "1.3.5",
            "hud": {
                "translation_db": {
                    "active_db": "azur-promilia.en.2026.12.21.1.sqlite",
                    "line_count": 78050,
                    "name_count": 18402,
                    "learned_ocr_count": 5000,
                    "user_override_count": 3,
                }
            },
        }
    )
    assert "azur-promilia.en.2026.12.21.1.sqlite" in report
    assert "5000 OCR fixes" in report


def test_hud_settings_save_scan_speed_and_explicit_generic_preset_parity(
    hud_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from window_tracker import WindowInfo

    # Simulate Azur Promilia window open in background while user explicitly picks 'generic'
    fake_win = WindowInfo(
        hwnd=999,
        title="AzurPromiliaJP",
        process_name="AzurPromiliaJP.exe",
        left=0,
        top=0,
        width=1920,
        height=1080,
        is_foreground=True,
    )
    monkeypatch.setattr(main, "list_open_windows", lambda: [fake_win])
    monkeypatch.setattr(main.runtime, "window_mode", "auto")

    # FastAPI /api/hud/overlay saves scan speed and explicit generic preset
    res = hud_client.post(
        "/api/hud/overlay",
        json={
            "game_preset": "generic",
            "auto_watch_interval": 1.5,
            "opacity": 0.85,
            "show_speaker": False,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["game_preset"] == "generic"
    assert body["auto_watch_interval"] == 1.5
    assert body["overlay"]["show_speaker"] is False
    assert "scene_layout" in body

    # Calling resolve_window_state must NOT override explicit 'generic' preset back to 'azur-promilia'
    main.runtime.resolve_window_state(windows=[fake_win])
    assert main.runtime.hud_game_preset == "generic"

    # Reload from disk and verify persistence
    main.runtime.hud_game_preset = "azur-promilia"
    main.runtime._preset_explicit = False
    main.runtime.capture_manager.set_auto_watch_interval(0.8)
    main.runtime._load_hud_settings()
    assert main.runtime.hud_game_preset == "generic"
    assert main.runtime._preset_explicit is True
    assert main.runtime.capture_manager._auto_watch_interval == 1.5

    # Starlette fallback parity for /api/hud/overlay and /api/capture/autowatch
    star_client = TestClient(main._create_starlette_app())
    star_res = star_client.post(
        "/api/hud/overlay",
        json={"game_preset": "generic", "auto_watch_interval": 2.5},
    )
    assert star_res.status_code == 200
    assert star_res.json()["auto_watch_interval"] == 2.5
    assert star_res.json()["game_preset"] == "generic"

    aw_res = star_client.post("/api/capture/autowatch", json={"enabled": False, "interval_sec": 3.5})
    assert aw_res.status_code == 200
    assert aw_res.json()["auto_watch_interval"] == 3.5
    main.runtime.capture_manager.set_auto_watch_interval(0.8)
    main.runtime._load_hud_settings()
    assert main.runtime.capture_manager._auto_watch_interval == 3.5


def test_autowatch_skips_png_encoding_and_fast_thumbnail(
    hud_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time as _time

    rgb = bytes([120, 140, 160]) * (1920 * 1080)
    big = SimpleRGBImage((1920, 1080), rgb)
    t0 = _time.perf_counter()
    big.thumbnail((1280, 720))
    elapsed_ms = (_time.perf_counter() - t0) * 1000.0
    assert big.size[0] <= 1280 and big.size[1] <= 720
    assert len(big.rgb_bytes) == big.size[0] * big.size[1] * 3
    assert elapsed_ms < 250.0, f"thumbnail too slow: {elapsed_ms:.1f}ms"

    small = SimpleRGBImage((64, 36), bytes([40, 50, 60] * (64 * 36)))
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {
            "language": "ja",
            "text": "テスト表示",
            "regions": [
                {
                    "id": 0,
                    "text": "テスト表示",
                    "box": [100, 100, 180, 32],
                    "norm_box": {"x": 100 / 1920, "y": 100 / 1080, "w": 180 / 1920, "h": 32 / 1080},
                }
            ],
            "region_count": 1,
            "engine": "mock",
            "processing_ms": 1.0,
            "warning": None,
        },
    )
    monkeypatch.setattr(main.runtime, "hud_game_preset", "azur-promilia")
    monkeypatch.setattr(main.runtime, "overlay_db_only", False)
    r_aw = main.runtime.process_image_pipeline(image=small, source="auto_watch")
    assert r_aw["image_data_url"] == ""

    r_manual = main.runtime.process_image_pipeline(image=small, source="upload")
    assert r_manual["image_data_url"].startswith("data:image/png;base64,")


def test_dialogue_settle_instant_full_db_match_with_ocr_noise_and_short_bang_wait(
    hud_client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "settle_v136.sqlite"
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE lines (
                key TEXT PRIMARY KEY,
                source_text TEXT NOT NULL,
                speaker TEXT,
                screen_type TEXT,
                is_template INTEGER,
                translation TEXT,
                tier TEXT,
                source TEXT
            );
            CREATE TABLE names (source TEXT PRIMARY KEY, translation TEXT NOT NULL, type TEXT, notes TEXT);
            """
        )
        conn.executemany(
            "INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "鍛冶に料理に土いじりなんだってできる",
                    "鍛冶に料理に土いじり、なんだってできる！",
                    None,
                    "dialogue",
                    0,
                    "Blacksmithing, cooking, farming—you can do anything!",
                    "human",
                    "batch",
                ),
                (
                    "すごい",
                    "すごい！",
                    None,
                    "dialogue",
                    0,
                    "Amazing!",
                    "human",
                    "batch",
                ),
                (
                    "ここはとても静かな場所だね",
                    "ここはとても静かな場所だね。",
                    None,
                    "dialogue",
                    0,
                    "This is a very quiet place.",
                    "human",
                    "batch",
                ),
            ],
        )
        conn.commit()

    hud_client.post(
        "/api/hud/db/upload",
        files={"file": ("azur-promilia.en.settle136.sqlite", db_path.read_bytes(), "application/octet-stream")},
    )
    monkeypatch.setattr(main.runtime, "hud_game_preset", "azur-promilia")
    monkeypatch.setattr(main.runtime, "wait_for_dialogue_settle", True)
    monkeypatch.setattr(main.runtime, "overlay_db_only", True)

    fake_img = SimpleRGBImage((64, 36), bytes([40, 40, 40] * (64 * 36)))

    # 1. Full DB match >= 12 chars ending with garbled OCR tail displays immediately on tick 1
    out1, wait1 = main.runtime._apply_dialogue_settle(
        [
            {
                "kind": "dialogue",
                "sentence": "鍛冶に料理に土いじり、なんだってできる!ー・",
                "display_translation": "Blacksmithing, cooking, farming—you can do anything!",
                "translation_source": "db",
                "match_kind": "fuzzy",
            }
        ],
        now=10.0,
    )
    assert wait1 is False
    assert len(out1) == 1

    # 2. Short <= 6 char prefix match ending in '!' holds for one quick beat (2nd sentence still fading in)
    out2, wait2 = main.runtime._apply_dialogue_settle(
        [
            {
                "kind": "dialogue",
                "sentence": "すごい！",
                "display_translation": "Amazing!",
                "translation_source": "db",
                "match_kind": "prefix",
            }
        ],
        now=20.0,
    )
    assert wait2 is True
    assert out2 == []

    # 3. Single transient noisy frame (no dialogue block) MUST NOT wipe pending timer
    main.runtime._apply_dialogue_settle([], now=20.4)
    assert main.runtime._pending_dialogue_since == 20.0

    # After >= 0.75s, short '!' line releases
    out3, wait3 = main.runtime._apply_dialogue_settle(
        [
            {
                "kind": "dialogue",
                "sentence": "すごい！",
                "display_translation": "Amazing!",
                "translation_source": "db",
                "match_kind": "prefix",
            }
        ],
        now=20.8,
    )
    assert wait3 is False
    assert len(out3) == 1

    # 4. Stale bottom-center cover gets evicted when a new dialogue cover arrives
    from overlay_hud import OverlayCover
    from overlay_stability import StickyCoverTracker

    tracker = StickyCoverTracker()
    stale = OverlayCover(
        x=714, y=974, w=220, h=28, text="Hehe, Starborn, th...",
        source_jp="ふふっ、星臨者", kind="hud", align="center",
        norm_x=714 / 1920, norm_y=974 / 1080, norm_w=220 / 1920, norm_h=28 / 1080,
    )
    tracker.merge_with_new(fake_img, [stale], ["db"], now=1.0)
    assert tracker.count() == 1

    new_dlg = OverlayCover(
        x=480, y=900, w=960, h=64, text="This is a very quiet place.",
        source_jp="ここはとても静かな場所だね。", kind="dialogue", align="center",
        norm_x=480 / 1920, norm_y=900 / 1080, norm_w=960 / 1920, norm_h=64 / 1080,
    )
    merged, _preserved = tracker.merge_with_new(fake_img, [new_dlg], ["db"], now=2.0)
    assert len(merged) == 1
    assert merged[0].text == "This is a very quiet place."


def test_multi_sentence_clause_split_db_lookup_and_long_trigram_rescue(tmp_path: Path) -> None:
    db_path = tmp_path / "dorm_multi.sqlite"
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE lines (
                key TEXT PRIMARY KEY,
                source_text TEXT NOT NULL,
                speaker TEXT,
                screen_type TEXT,
                is_template INTEGER,
                translation TEXT,
                tier TEXT,
                source TEXT
            );
            CREATE TABLE names (source TEXT PRIMARY KEY, translation TEXT NOT NULL, type TEXT, notes TEXT);
            """
        )
        conn.executemany(
            "INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "寮を建設するとキャラクターを入居させられます",
                    "寮を建設すると、キャラクターを入居させられます。",
                    None,
                    "tutorial",
                    0,
                    "Once you build a Dorm, you can move characters in.",
                    "human",
                    "batch",
                ),
                (
                    "入居後は寮でキャラクターを訪問できます",
                    "入居後は、寮でキャラクターを訪問できます。",
                    None,
                    "tutorial",
                    0,
                    "Afterward, you can visit them inside the Dorm.",
                    "human",
                    "batch",
                ),
                (
                    "まったくこの狼しっぽ娘のカシフォンを見つけられたのはほんとに運がよかったのだ",
                    "まったく、この狼しっぽ娘のカシフォンを見つけられたのは、ほんとに運がよかったのだ……",
                    None,
                    "dialogue",
                    0,
                    "Honestly, we were really lucky to find this wolf-tailed girl Kashifon...",
                    "human",
                    "batch",
                ),
            ],
        )
        conn.commit()

    mgr = TranslationDBManager(data_dir=tmp_path / "dbs", config_path=tmp_path / "tr.json")
    mgr.load_active_db(db_path)

    # Multi-sentence Dorm tutorial joined as one OCR block resolves via clause-split DB fallback
    joined = "寮を建設すると、キャラクターを入居させられます。入居後は、寮でキャラクターを訪問できます。"
    hit = mgr.lookup(joined)
    assert hit is not None
    assert hit["match_kind"] == "multi_sentence"
    assert "Once you build a Dorm" in hit["translation"]
    assert "visit them inside the Dorm" in hit["translation"]

    # Heavily OCR-noisy long dialogue line rescues via relaxed long-line trigram threshold
    noisy_long = "ったく、この狼しつほ娘のカシフォンを見つけられたのは、ほんとにがよかっこのだ・・・"
    tr_hit = mgr.lookup(noisy_long)
    assert tr_hit is not None
    assert "wolf-tailed girl Kashifon" in tr_hit["translation"]


def test_scene_layout_learner_learns_dialogue_band_and_snaps_hud_anchors(tmp_path: Path) -> None:
    from overlay_hud import OverlayCover
    from overlay_stability import SceneLayoutLearner

    store = tmp_path / "scene_layouts.json"
    learner = SceneLayoutLearner(storage_path=store)

    dlg = OverlayCover(
        x=480, y=880, w=960, h=70, text="Sample line",
        source_jp="これはサンプルのセリフです。", kind="dialogue", align="center",
        norm_x=480 / 1920, norm_y=880 / 1080, norm_w=960 / 1920, norm_h=70 / 1080,
    )
    # 5 verified dialogue observations learn the dialogue band
    for _ in range(5):
        learner.observe("mygame.exe", [dlg], ["db"])
    band = learner.get_dialogue_band("mygame.exe")
    assert band is not None
    assert band["y"] <= 880 / 1080 <= band["y"] + band["h"]

    # Generic preset auto-promotes centered lines inside the learned dialogue band
    grouped = filter_and_group_regions(
        [
            {
                "id": 0,
                "text": "これは新しいゲームの会話です。",
                "box": [500, 900, 820, 44],
                "norm_box": {"x": 500 / 1920, "y": 900 / 1080, "w": 820 / 1920, "h": 44 / 1080},
            }
        ],
        preset_id="generic",
        scan_mode="all",
        learned_dialogue_band=band,
    )
    assert grouped[0]["kind"] == "dialogue"
    assert grouped[0]["align"] == "center"

    # HUD anchor snaps jittered positions after 3 verified hits
    for x_px in (100, 102, 101):
        hc = OverlayCover(
            x=x_px, y=200, w=120, h=28, text="Quest",
            source_jp="クエスト", kind="hud", align="left",
            norm_x=x_px / 1920, norm_y=200 / 1080, norm_w=120 / 1920, norm_h=28 / 1080,
        )
        learner.observe("mygame.exe", [hc], ["db"])
    learner.save()

    jittered = OverlayCover(
        x=108, y=206, w=120, h=28, text="Quest",
        source_jp="クエスト", kind="hud", align="left",
        norm_x=108 / 1920, norm_y=206 / 1080, norm_w=120 / 1920, norm_h=28 / 1080,
    )
    reloaded = SceneLayoutLearner(storage_path=store)
    snapped = reloaded.stabilize_covers("mygame.exe", [jittered], 1920, 1080)[0]
    assert abs(snapped.x - 101) <= 2
    assert abs(snapped.y - 200) <= 2


def test_ocr_worker_low_char_contrast_retry_and_batch_prune_learned_fixes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ocr_engine
    import translation_db

    # Verify WinRT worker script contains ColorMatrix contrast boost and low-char trigger
    ps = ocr_engine._WINRT_WORKER_PS
    assert "System.Drawing.Imaging.ColorMatrix" in ps
    assert "$outLines.Count -le 3 -and $charTotal -lt 10" in ps

    # Verify batch pruning respects buffer and trims back to MAX_OCR_FIX_ROWS cleanly
    monkeypatch.setattr(translation_db, "MAX_OCR_FIX_ROWS", 5)
    monkeypatch.setattr(translation_db, "MAX_OCR_FIX_PRUNE_BUFFER", 3)
    mgr = TranslationDBManager(data_dir=tmp_path / "dbs", config_path=tmp_path / "tr.json")
    for i in range(8):
        mgr._record_ocr_fix_locked(f"テスト項目{i}", "fuzzy", f"Item {i}")
    # Within buffer (8 <= 5+3): not pruned yet
    assert len(mgr._ocr_fixes_map) == 8
    # One more crosses buffer (9 > 5+3): batch-pruned back to 5
    mgr._record_ocr_fix_locked("テスト項目8", "fuzzy", "Item 8")
    assert len(mgr._ocr_fixes_map) == 5


def test_v137_no_doubled_multi_sentence_and_chapter_numeral_and_leading_digit_protection(
    tmp_path: Path,
) -> None:
    db_dir = tmp_path / "dbs"
    db_dir.mkdir(parents=True, exist_ok=True)
    db_path = db_dir / "v137.sqlite"
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE lines (
                key TEXT PRIMARY KEY,
                source_text TEXT NOT NULL,
                speaker TEXT,
                screen_type TEXT,
                is_template INTEGER,
                translation TEXT,
                tier TEXT,
                source TEXT
            );
            CREATE TABLE names (source TEXT PRIMARY KEY, translation TEXT NOT NULL, type TEXT, notes TEXT);
            """
        )
        conn.executemany(
            "INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "初めて来た場所だしゆっくり見て回ろう。いろいろ発見があるかもしれないね。",
                    "初めて来た場所だし、ゆっくり見て回ろう。いろいろ発見があるかもしれないね。",
                    "",
                    "dialogue",
                    0,
                    "This is my first time here, so let's take our time looking around. We might find all sorts of things.",
                    "human",
                    "batch",
                ),
                (
                    "星絆の道のり・序",
                    "星絆の道のり・序",
                    "",
                    "quest",
                    0,
                    "Starbond Path: Prelude",
                    "human",
                    "batch",
                ),
                (
                    "シャルル村へ移動",
                    "シャルル村へ移動",
                    "",
                    "hud",
                    0,
                    "Move to Charlulu Village",
                    "human",
                    "batch",
                ),
                (
                    "{n}シャルル村へ移動",
                    "{n}秒後にシャルル村へ移動",
                    "",
                    "hud",
                    1,
                    "Moving to Charlulu Village in {n}s",
                    "human",
                    "batch",
                ),
            ],
        )
        conn.commit()

    mgr = TranslationDBManager(data_dir=db_dir, config_path=tmp_path / "tr.json")
    mgr.load_active_db(db_path)

    # 1. Multi-sentence split must never duplicate identical translation text
    dup_hit = mgr.lookup("初めて来た場所だしゆっくり見て回ろう。いろいろ発見があるかもしれないよ。")
    assert dup_hit is not None
    txt = str(dup_hit["translation"])
    assert txt.count("This is my first time here") == 1
    multi_hit = mgr._lookup_multi_sentence_in_db("初めて来た場所だしゆっくり見て回ろう。いろいろ発見があるかもしれないよ。")
    assert multi_hit is not None
    assert str(multi_hit["translation"]).count("This is my first time here") == 1

    # 2. Mismatched chapter suffix (・三 vs ・序) must NOT fuzzy-match Prelude
    chap_hit = mgr.lookup("星絆の道のり・三")
    assert chap_hit is None

    # 3. Leading OCR digit noise prefers non-template exact match over {n}s timer template
    nav_hit = mgr.lookup("9シャルル村へ移動")
    assert nav_hit is not None
    assert nav_hit["translation"] == "Move to Charlulu Village"


def test_v137_dialogue_geometry_lock_3line_height_and_speaker_peel(tmp_path: Path) -> None:
    import json
    from ocr_engine import SimpleRGBImage
    from overlay_hud import OverlayCover, estimate_cover_box
    from overlay_stability import SceneLayoutLearner, StickyCoverTracker

    # 1. 3-line dialogue height can expand past the old 140px cap up to ~24% of monitor height
    _x, _y, _w, h_3line = estimate_cover_box(
        x=460,
        y=780,
        w=1000,
        h=190,
        text="Line one is quite long and keeps going.\nLine two continues the thought nicely.\nLine three finishes the full paragraph.",
        kind="dialogue",
        align="center",
        font_scale=0.9,
        mon_w=1920,
        mon_h=1080,
    )
    assert h_3line > 140
    assert h_3line <= int(1080 * 0.24)

    # 2. StickyCoverTracker locks fuller dialogue bbox when OCR drops Line 1 on same English line
    img = SimpleRGBImage((64, 36), bytes([40, 40, 40] * (64 * 36)))
    tracker = StickyCoverTracker()
    full_cov = OverlayCover(
        x=460, y=899, w=1000, h=82,
        text="This is my first time here, let's look around.",
        source_jp="初めて来た場所だしゆっくり見て回ろう。",
        kind="dialogue", align="center",
        norm_x=460 / 1920, norm_y=899 / 1080, norm_w=1000 / 1920, norm_h=82 / 1080,
    )
    tracker.merge_with_new(img, [full_cov], ["db"], monitor_size=(1920, 1080), frame_change=0.10)
    dropped_line1 = OverlayCover(
        x=500, y=944, w=920, h=38,
        text="This is my first time here, let's look around.",
        source_jp="ゆっくり見て回ろう。",
        kind="dialogue", align="center",
        norm_x=500 / 1920, norm_y=944 / 1080, norm_w=920 / 1920, norm_h=38 / 1080,
    )
    merged, _kept = tracker.merge_with_new(img, [dropped_line1], ["db"], monitor_size=(1920, 1080), frame_change=0.12)
    assert len(merged) == 1
    assert merged[0].y == 899
    assert merged[0].h >= 82

    # 3. Centered narrow speaker nameplate peels cleanly above wide dialogue lines
    grouped = filter_and_group_regions(
        [
            {"id": 0, "text": "カニア", "box": [890, 818, 140, 32], "norm_box": {"x": 890 / 1920, "y": 818 / 1080, "w": 140 / 1920, "h": 32 / 1080}},
            {"id": 1, "text": "ここは昔から続く港町なんだ。", "box": [520, 864, 880, 40], "norm_box": {"x": 520 / 1920, "y": 864 / 1080, "w": 880 / 1920, "h": 40 / 1080}},
            {"id": 2, "text": "ゆっくりしていってくれよな。", "box": [540, 912, 840, 40], "norm_box": {"x": 540 / 1920, "y": 912 / 1080, "w": 840 / 1920, "h": 40 / 1080}},
        ],
        preset_id="azur-promilia",
        scan_mode="all",
    )
    dialogues = [g for g in grouped if g.get("kind") == "dialogue"]
    assert len(dialogues) == 1
    assert dialogues[0].get("speaker") == "カニア"
    assert "カニア" not in dialogues[0]["text"]

    # 4. SceneLayoutLearner v2 discards stale v1 anchors on load
    store = tmp_path / "scene_layouts.json"
    store.write_text(
        json.dumps(
            {
                "version": 1,
                "games": {
                    "azurpromiliajp.exe": {
                        "anchors": {
                            "クエスト": {"x": 0.05, "y": 0.25, "w": 0.1, "h": 0.03, "count": 10}
                        }
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    learner = SceneLayoutLearner(storage_path=store)
    assert learner.get_summary("azurpromiliajp.exe")["anchor_count"] == 0


def test_v137_right_side_choices_merge_left_align_and_right_keyhint_left_pad() -> None:
    from overlay_hud import build_overlay_covers

    # 1. Right-side wrapped dialogue choice (x=0.73) merges tightly and stays left-aligned
    grouped = filter_and_group_regions(
        [
            {
                "id": 0,
                "text": "村長の話が聞きたいから、行かな",
                "box": [1402, 620, 380, 30],
                "norm_box": {"x": 1402 / 1920, "y": 620 / 1080, "w": 380 / 1920, "h": 30 / 1080},
            },
            {
                "id": 1,
                "text": "いよ。",
                "box": [1404, 656, 70, 30],
                "norm_box": {"x": 1404 / 1920, "y": 656 / 1080, "w": 70 / 1920, "h": 30 / 1080},
            },
            {
                "id": 2,
                "text": "マップ",
                "box": [1740, 220, 110, 28],
                "norm_box": {"x": 1740 / 1920, "y": 220 / 1080, "w": 110 / 1920, "h": 28 / 1080},
            },
        ],
        preset_id="azur-promilia",
        scan_mode="all",
    )
    choice = next(g for g in grouped if "村長の話" in g["text"])
    assert choice["text"] == "村長の話が聞きたいから、行かないよ。"
    assert choice["align"] == "left"

    keyhint = next(g for g in grouped if g["text"] == "マップ")
    assert keyhint["align"] == "right"

    # 2. Right-aligned HUD key hint expands leftward (>= 14px) while keeping right edge tight
    mon = {"left": 0, "top": 0, "width": 1920, "height": 1080}
    cov = build_overlay_covers(
        [
            {
                "sentence": "マップ",
                "display_translation": "Map",
                "kind": "hud",
                "align": "right",
                "box": [1740, 220, 110, 28],
                "norm_box": {"x": 1740 / 1920, "y": 220 / 1080, "w": 110 / 1920, "h": 28 / 1080},
            }
        ],
        None,
        mon,
    )[0]
    assert cov.x <= 1740 - 14
    assert cov.x + cov.w <= 1740 + 110 + 4


def test_v137_bug_snapshot_endpoint_fastapi_and_starlette_parity(
    hud_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import json
    import zipfile
    from ocr_engine import SimpleRGBImage

    star_app = main._create_starlette_app()
    star_client = TestClient(star_app)

    # Clear debug frame -> both FastAPI and Starlette return 404
    monkeypatch.setattr(main.runtime, "_last_debug_frame", None)
    assert hud_client.get("/api/logs/snapshot").status_code == 404
    assert star_client.get("/api/logs/snapshot").status_code == 404

    # Process a sample frame so _last_debug_frame is populated
    img = SimpleRGBImage((128, 72), bytes([32, 48, 64] * (128 * 72)))
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {
            "language": "ja",
            "text": "こんにちは",
            "regions": [
                {
                    "id": 0,
                    "text": "こんにちは",
                    "box": [400, 900, 260, 42],
                    "norm_box": {"x": 400 / 1920, "y": 900 / 1080, "w": 260 / 1920, "h": 42 / 1080},
                }
            ],
            "region_count": 1,
            "engine": "mock",
            "processing_ms": 1.0,
            "warning": None,
        },
    )
    main.runtime.process_image_pipeline(image=img, source="manual")

    for client in (hud_client, star_client):
        resp = client.get("/api/logs/snapshot")
        assert resp.status_code == 200
        assert "application/zip" in resp.headers.get("content-type", "")
        with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
            names = set(zf.namelist())
            assert "snapshot_annotated.png" in names
            assert "frame_debug.json" in names
            assert "summary.txt" in names
            png = zf.read("snapshot_annotated.png")
            assert png.startswith(b"\x89PNG\r\n\x1a\n")
            dbg = json.loads(zf.read("frame_debug.json").decode("utf-8"))
            assert len(dbg["raw_regions"]) == 1
            assert dbg["legend"]["green"]


def test_v138_stray_dialogue_fragment_hey_suppressed_not_nudged_below() -> None:
    from ocr_engine import SimpleRGBImage
    from overlay_hud import OverlayCover, build_overlay_covers
    from overlay_stability import StickyCoverTracker

    # 1. game_profiles drops stray short fragment sitting inside the dialogue box
    grouped = filter_and_group_regions(
        [
            {
                "id": 0,
                "text": "おい",
                "box": [680, 882, 70, 32],
                "norm_box": {"x": 680 / 1920, "y": 882 / 1080, "w": 70 / 1920, "h": 32 / 1080},
            },
            {
                "id": 1,
                "text": "おい、ルミィさまが食べたいものがひとつもないぞ！",
                "box": [520, 864, 880, 42],
                "norm_box": {"x": 520 / 1920, "y": 864 / 1080, "w": 880 / 1920, "h": 42 / 1080},
            },
            {
                "id": 2,
                "text": "星臨者、ぜーんぶムリなのだ！",
                "box": [560, 914, 800, 42],
                "norm_box": {"x": 560 / 1920, "y": 914 / 1080, "w": 800 / 1920, "h": 42 / 1080},
            },
        ],
        preset_id="azur-promilia",
        scan_mode="all",
    )
    assert all(g.get("text") != "おい" for g in grouped)
    assert any(g.get("kind") == "dialogue" for g in grouped)

    # 2. build_overlay_covers suppresses HUD fragment contained inside or matching start of dialogue
    mon = {"left": 0, "top": 0, "width": 1920, "height": 1080}
    covers = build_overlay_covers(
        [
            {
                "sentence": "おい、ルミィさまが食べたいものがひとつもないぞ！",
                "display_translation": "Hey, there's not a single thing left that Lumi wants to eat!",
                "kind": "dialogue",
                "align": "center",
                "box": [520, 864, 880, 92],
                "norm_box": {"x": 520 / 1920, "y": 864 / 1080, "w": 880 / 1920, "h": 92 / 1080},
            },
            {
                "sentence": "おい",
                "display_translation": "Hey!",
                "kind": "hud",
                "align": "left",
                "box": [680, 882, 70, 32],
                "norm_box": {"x": 680 / 1920, "y": 882 / 1080, "w": 70 / 1920, "h": 32 / 1080},
            },
        ],
        None,
        mon,
    )
    assert len(covers) == 1
    assert covers[0].kind == "dialogue"

    # 3. StickyCoverTracker also suppresses stale "Hey!" nudged right beneath dialogue
    img = SimpleRGBImage((64, 36), bytes([32, 32, 32] * (64 * 36)))
    tracker = StickyCoverTracker()
    dlg = OverlayCover(
        x=400, y=858, w=1120, h=112,
        text="Hey, there's not a single thing left that Lumi wants to eat!",
        source_jp="おい、ルミィさまが食べたいものがひとつもないぞ！",
        kind="dialogue", align="center",
        norm_x=400 / 1920, norm_y=858 / 1080, norm_w=1120 / 1920, norm_h=112 / 1080,
    )
    hey = OverlayCover(
        x=680, y=974, w=72, h=28,
        text="Hey!",
        source_jp="おい",
        kind="hud", align="left",
        norm_x=680 / 1920, norm_y=974 / 1080, norm_w=72 / 1920, norm_h=28 / 1080,
    )
    merged, _kept = tracker.merge_with_new(img, [dlg, hey], ["db", "db"], monitor_size=(1920, 1080))
    assert len(merged) == 1
    assert merged[0].kind == "dialogue"


def test_v138_black_screen_centered_narration_triggers_luma_diff_and_promotes() -> None:
    from ocr_engine import SimpleRGBImage, compute_grid_change_ratio, compute_luma_grid

    w, h = 640, 360
    black = SimpleRGBImage((w, h), bytes([8, 8, 8] * (w * h)))
    g_black = compute_luma_grid(black)

    # Single-pixel speckle on dark screen must still return 0.0
    speck_buf = bytearray([8, 8, 8] * (w * h))
    off = (180 * w + 320) * 3
    speck_buf[off : off + 3] = b"\xff\xff\xff"
    # Even wait — 1 pixel may hit one sample cell, still only 1 cell so ratio stays 0.0
    g_speck = compute_luma_grid(SimpleRGBImage((w, h), bytes(speck_buf)))
    assert compute_grid_change_ratio(g_black, g_speck) == 0.0

    # Thin single horizontal line of white centered narration triggers change detection (>= 0.008)
    line_buf = bytearray([8, 8, 8] * (w * h))
    for y in range(178, 184):
        for x in range(210, 430):
            if (x // 6) % 2 == 0:
                idx = (y * w + x) * 3
                line_buf[idx : idx + 3] = b"\xf0\xf0\xf0"
    g_line = compute_luma_grid(SimpleRGBImage((w, h), bytes(line_buf)))
    assert compute_grid_change_ratio(g_black, g_line) >= 0.008

    # Short centered black-screen narration promotes to kind="dialogue" / zone="Narration"
    grouped = filter_and_group_regions(
        [
            {
                "id": 0,
                "text": "ルミィの抗議を受けつつ、できるかぎりの料理を用意した。",
                "box": [660, 560, 600, 34],
                "norm_box": {"x": 660 / 1920, "y": 560 / 1080, "w": 600 / 1920, "h": 34 / 1080},
            }
        ],
        preset_id="azur-promilia",
        scan_mode="all",
    )
    assert len(grouped) == 1
    assert grouped[0]["kind"] == "dialogue"
    assert grouped[0]["zone"] == "Narration"

    # Even a shorter 10-char centered line with punctuation on an empty black screen promotes
    grouped_short = filter_and_group_regions(
        [
            {
                "id": 0,
                "text": "こうして旅が始まった。",
                "box": [820, 540, 280, 34],
                "norm_box": {"x": 820 / 1920, "y": 540 / 1080, "w": 280 / 1920, "h": 34 / 1080},
            }
        ],
        preset_id="azur-promilia",
        scan_mode="all",
    )
    assert grouped_short[0]["kind"] == "dialogue"


def test_v138_shop_grid_horizontal_clamp_no_icon_push_and_no_counter_merge_and_no_digit_box(
    hud_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ocr_engine import SimpleRGBImage
    from overlay_hud import build_overlay_covers

    # 1. 4-column shop grid titles stay inside column widths without spilling onto Col 4 or pushing it down
    mon = {"left": 0, "top": 0, "width": 1920, "height": 1080}
    shop_blocks = [
        {"sentence": "A", "display_translation": "Phosphorus Spirit Essence Very Long Name", "kind": "hud", "align": "left", "box": [120, 320, 140, 26], "norm_box": {"x": 120 / 1920, "y": 320 / 1080, "w": 140 / 1920, "h": 26 / 1080}},
        {"sentence": "B", "display_translation": "Star Blessing Box", "kind": "hud", "align": "left", "box": [300, 320, 140, 26], "norm_box": {"x": 300 / 1920, "y": 320 / 1080, "w": 140 / 1920, "h": 26 / 1080}},
        {"sentence": "C", "display_translation": "Lumber Pack", "kind": "hud", "align": "left", "box": [480, 320, 140, 26], "norm_box": {"x": 480 / 1920, "y": 320 / 1080, "w": 140 / 1920, "h": 26 / 1080}},
        {"sentence": "D", "display_translation": "Soft Wood", "kind": "hud", "align": "left", "box": [660, 320, 140, 26], "norm_box": {"x": 660 / 1920, "y": 320 / 1080, "w": 140 / 1920, "h": 26 / 1080}},
    ]
    covs = build_overlay_covers(shop_blocks, None, mon)
    by_jp = {c.source_jp: c for c in covs}
    assert by_jp["A"].x + by_jp["A"].w <= by_jp["B"].x - 2
    assert by_jp["B"].x + by_jp["B"].w <= by_jp["C"].x - 2
    assert abs(by_jp["D"].y - by_jp["C"].y) <= 16

    # 2. Shop counter ("本日の購入上限: 35") stays HUD and never merges into bottom description
    grouped = filter_and_group_regions(
        [
            {"id": 0, "text": "本日の購入上限: 35", "box": [420, 860, 210, 26], "norm_box": {"x": 420 / 1920, "y": 860 / 1080, "w": 210 / 1920, "h": 26 / 1080}},
            {"id": 1, "text": "何者かの手によって記された書物。星絆に関するあらゆる情報が載っている。", "box": [720, 860, 860, 42], "norm_box": {"x": 720 / 1920, "y": 860 / 1080, "w": 860 / 1920, "h": 42 / 1080}},
        ],
        preset_id="azur-promilia",
        scan_mode="all",
    )
    dlg = next(g for g in grouped if g["kind"] == "dialogue")
    assert "購入上限" not in dlg["text"]
    assert any("購入上限" in g["text"] and g["kind"] == "hud" for g in grouped)

    # 3. Pure-digit HUD cover ("1") is suppressed in process_image_pipeline
    monkeypatch.setattr(main.runtime, "overlay_db_only", False)
    monkeypatch.setattr(
        main.runtime.translation_db,
        "lookup",
        lambda text, player_name=None: {"translation": "1", "match_kind": "exact", "score": 1.0, "source": "db"}
        if text == "一"
        else None,
    )
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {
            "language": "ja",
            "text": "一",
            "regions": [{"id": 0, "text": "一", "box": [120, 200, 30, 28], "norm_box": {"x": 120 / 1920, "y": 200 / 1080, "w": 30 / 1920, "h": 28 / 1080}}],
            "region_count": 1,
            "engine": "mock",
            "processing_ms": 1.0,
            "warning": None,
        },
    )
    img = SimpleRGBImage((64, 36), bytes([40, 40, 40] * (64 * 36)))
    res = main.runtime.process_image_pipeline(image=img, source="manual")
    assert all(c["text"] != "1" for c in res["overlay_covers"])


def test_v138_sticky_tracker_preserves_shop_bottom_cards_and_buttons_beside_description() -> None:
    from ocr_engine import SimpleRGBImage
    from overlay_hud import OverlayCover
    from overlay_stability import StickyCoverTracker

    img = SimpleRGBImage((64, 36), bytes([45, 45, 45] * (64 * 36)))
    tracker = StickyCoverTracker()

    left_card = OverlayCover(
        x=320, y=880, w=240, h=28,
        text="Today's purchase limit: 35",
        source_jp="本日の購入上限: 35",
        kind="hud", align="left",
        norm_x=320 / 1920, norm_y=880 / 1080, norm_w=240 / 1920, norm_h=28 / 1080,
    )
    bulk_btn = OverlayCover(
        x=680, y=1000, w=140, h=28,
        text="Buy in Bulk",
        source_jp="一括購入",
        kind="hud", align="center",
        norm_x=680 / 1920, norm_y=1000 / 1080, norm_w=140 / 1920, norm_h=28 / 1080,
    )
    stale_inside = OverlayCover(
        x=920, y=880, w=100, h=28,
        text="Old Noise",
        source_jp="古い",
        kind="hud", align="left",
        norm_x=920 / 1920, norm_y=880 / 1080, norm_w=100 / 1920, norm_h=28 / 1080,
    )
    tracker.merge_with_new(img, [left_card, bulk_btn, stale_inside], ["db", "db", "db"], monitor_size=(1920, 1080))

    desc_box = OverlayCover(
        x=740, y=855, w=920, h=78,
        text="A manual written by an unknown hand.",
        source_jp="何者かの手によって記された書物。",
        kind="dialogue", align="center",
        norm_x=740 / 1920, norm_y=855 / 1080, norm_w=920 / 1920, norm_h=78 / 1080,
    )
    merged, _kept = tracker.merge_with_new(img, [desc_box], ["db"], monitor_size=(1920, 1080))
    texts = {c.text for c in merged}
    assert "Today's purchase limit: 35" in texts
    assert "Buy in Bulk" in texts
    assert "A manual written by an unknown hand." in texts
    assert "Old Noise" not in texts


def test_v140_nlp_sentence_cache_hits_and_invalidates_on_glossary_change(tmp_path: Path) -> None:
    from glossary_manager import GlossaryManager
    from nlp_analyzer import JapaneseNLPAnalyzer

    gm = GlossaryManager(tmp_path / "glossaries")
    analyzer = JapaneseNLPAnalyzer(glossary_manager=gm, use_fugashi=False)

    r1 = analyzer.analyze_sentence("星臨者の冒険が始まる", profile_name="general", reveal_all=True)
    # Cache hit returns deep copy (mutating r1 must not pollute cached copy)
    r1["tokens"].clear()
    r2 = analyzer.analyze_sentence("星臨者の冒険が始まる", profile_name="general", reveal_all=True)
    assert len(r2["tokens"]) > 0
    assert len(analyzer._sentence_cache) == 1

    # Adding a glossary term bumps GlossaryManager.version -> invalidates cache entry cleanly
    old_ver = gm.version
    gm.add_term("general", "星臨者", "せいりんしゃ", "Starborn", romaji="seirinsha")
    assert gm.version > old_ver
    r3 = analyzer.analyze_sentence("星臨者の冒険が始まる", profile_name="general", reveal_all=True)
    assert any(t.get("surface") == "星臨者" and t.get("meaning") == "Starborn" for t in r3["tokens"])


def test_v140_telemetry_and_uid_noise_dropped_and_cover_diff_gate_skips_redundant_repaint() -> None:
    from game_profiles import is_hud_noise
    from overlay_hud import OverlayCover, OverlayHUDManager

    assert is_hud_noise("20。ん一54,C220MHz0.9号5y..62", {"x": 0.25, "y": 0.01, "w": 0.4, "h": 0.02}, "azur-promilia") is True
    assert is_hud_noise("GPU 33% 57°C 2595 MHz", {"x": 0.30, "y": 0.01, "w": 0.3, "h": 0.02}, "generic") is True
    assert is_hud_noise("UID: 100482913", {"x": 0.01, "y": 0.96, "w": 0.15, "h": 0.03}, "generic") is True
    assert is_hud_noise("・・、16ⅲsUの:349185383540", {"x": 0.01, "y": 0.96, "w": 0.20, "h": 0.03}, "azur-promilia") is True
    assert is_hud_noise("本日の購入上限: 35", {"x": 0.20, "y": 0.78, "w": 0.15, "h": 0.03}, "azur-promilia") is False

    mgr = OverlayHUDManager()
    cov = OverlayCover(
        x=480, y=900, w=960, h=64,
        text="Hello world", source_jp="こんにちは",
        kind="dialogue", align="center",
        norm_x=0.25, norm_y=0.8333, norm_w=0.5, norm_h=0.0593,
    )
    assert mgr.update_covers([cov]) is True
    assert mgr.update_covers([cov]) is False
    # Reconfiguring resets diff gate so next update always repaints
    mgr.configure(opacity=0.8)
    assert mgr.update_covers([cov]) is True


def test_v140_bug_snapshot_redacts_uid_watermarks_and_player_name_and_48char_uuid_match(
    hud_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import json
    import zipfile
    from logger_utils import redact_sensitive_text
    from ocr_engine import SimpleRGBImage
    from translation_db import templatize

    # 1. 48-char UUID player name matches case-insensitively inside templatize()
    uid_name = "550e8400-e29b-41d4-a716-446655440000"
    res = hud_client.post(
        "/api/hud/overlay",
        json={
            "player_name": uid_name,
            "redact_uid_in_snapshots": True,
            "redact_player_in_snapshots": True,
        },
    )
    assert res.status_code == 200
    assert res.json()["player_name"] == uid_name
    tmpl = templatize(f"ようこそ {uid_name.upper()} さん", player_name=uid_name)
    assert "{player}" in tmpl.key

    # 2. Text redaction scrubs UID/UUID & player name
    scrubbed = redact_sensitive_text(
        f"UID: 100482913 | raw 349185383540 | user={uid_name.upper()}",
        player_name=uid_name,
        redact_uid=True,
        redact_player=True,
    )
    assert "100482913" not in scrubbed
    assert "349185383540" not in scrubbed
    assert uid_name.lower() not in scrubbed.lower()
    assert "[REDACTED]" in scrubbed and "[UID]" in scrubbed and "[PLAYER]" in scrubbed

    # 3. Annotated PNG & frame_debug.json mask bottom corners and scrub player name/UID
    img = SimpleRGBImage((200, 100), bytes([180, 180, 180] * (200 * 100)))
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {
            "language": "ja",
            "text": f"こんにちは {uid_name}",
            "regions": [
                {
                    "id": 0,
                    "text": f"こんにちは {uid_name}",
                    "box": [20, 40, 140, 20],
                    "norm_box": {"x": 0.1, "y": 0.4, "w": 0.7, "h": 0.2},
                }
            ],
            "region_count": 1,
            "engine": "mock",
            "processing_ms": 1.0,
            "warning": None,
        },
    )
    main.runtime.process_image_pipeline(image=img, source="manual")

    snap = hud_client.get("/api/logs/snapshot")
    assert snap.status_code == 200
    with zipfile.ZipFile(io.BytesIO(snap.content), "r") as zf:
        dbg_text = zf.read("frame_debug.json").decode("utf-8")
        dbg = json.loads(dbg_text)
        assert dbg["privacy"]["uid_redacted"] is True
        assert dbg["privacy"]["player_redacted"] is True
        assert uid_name not in dbg_text
        decoded_png = SimpleRGBImage.from_bytes(zf.read("snapshot_annotated.png"))
        w, h = decoded_png.size
        # Bottom-left corner pixel must be masked dark (8, 10, 14)
        off = ((h - 2) * w + 4) * 3
        assert tuple(decoded_png.rgb_bytes[off : off + 3]) == (8, 10, 14)


def test_v140_alt_b_snapshot_hotkey_saves_redacted_zip_and_zero_region_backoff(
    hud_client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import logger_utils
    from ocr_engine import SimpleRGBImage

    monkeypatch.setattr(logger_utils, "LOGS_DIR", tmp_path / "logs")
    star_client = TestClient(main._create_starlette_app())

    # Status advertises Alt + B hotkey
    assert main.runtime.capture_manager.get_status()["hotkey_snapshot"] == "Alt + B"

    # Zero-region streak tracks consecutive 0-region OCR frames and resets on non-zero
    cap = main.runtime.capture_manager
    cap.reset_change_state()
    for _ in range(4):
        cap.report_ocr_region_count(0)
    assert cap._consecutive_zero_regions == 4
    cap.report_ocr_region_count(2)
    assert cap._consecutive_zero_regions == 0

    # Prepare frame and test POST /api/logs/snapshot/save on both FastAPI and Starlette
    img = SimpleRGBImage((128, 72), bytes([60, 60, 60] * (128 * 72)))
    monkeypatch.setattr(
        main.runtime.ocr_engine,
        "extract_regions",
        lambda _img: {
            "language": "ja",
            "text": "こんにちは",
            "regions": [{"id": 0, "text": "こんにちは", "box": [20, 40, 60, 20], "norm_box": {"x": 0.15, "y": 0.55, "w": 0.45, "h": 0.25}}],
            "region_count": 1,
            "engine": "mock",
            "processing_ms": 1.0,
            "warning": None,
        },
    )
    main.runtime.process_image_pipeline(image=img, source="manual")

    for client in (hud_client, star_client):
        resp = client.post("/api/logs/snapshot/save")
        assert resp.status_code == 200
        body = resp.json()
        assert body["saved"] is True
        assert Path(body["path"]).exists()
        assert body["filename"].endswith(".zip")


def test_v140_m3_studio_ui_assets_theme_privacy_controls_and_legacy_ids_preserved(
    hud_client: TestClient,
) -> None:
    home = hud_client.get("/").text
    assert 'data-theme="dark"' in home
    assert "v1.4.7" in home
    for elem_id in (
        'id="themeToggleBtn"',
        'id="quickSnapshotBtn"',
        'id="recordSessionBtn"',
        'id="resourceMeterPill"',
        'id="quitAppBtn"',
        'id="perfModeSelect"',
        'id="autoQuitWindowCheck"',
        'id="createShortcutBtn"',
        'id="logTabLive"',
        'id="liveConsoleOutput"',
        'id="autoSavedPill"',
        'id="hudRedactUidCheck"',
        'id="hudRedactPlayerCheck"',
        'id="privacyRedactionPreview"',
        'id="tab-settings"',
        'id="hudPlayerNameInput"',
        'maxlength="48"',
    ):
        assert elem_id in home
    css = hud_client.get("/static/styles.css").text
    assert ':root[data-theme="light"]' in css
    assert ".m3-rail" in css
    assert ".ocr-box-marker" in css
    js = hud_client.get("/static/app.js").text
    assert "updatePrivacyRedactionPreview" in js
    assert "scheduleHudAutoSave" in js
    assert "snapshot_saved" in js
    assert "logs:subscribe" in js


def test_v141_icon_noise_quest_3line_merge_and_centered_narration_merge() -> None:
    from game_profiles import filter_and_group_regions, is_hud_noise

    # Bug #3: "第。" over bottom-right RB icon rejected; giant 2-char monster box rejected
    assert is_hud_noise("第。", {"x": 0.91, "y": 0.82, "w": 0.05, "h": 0.034}, preset_id="azur-promilia") is True
    assert is_hud_noise("彦不", {"x": 0.23, "y": 0.40, "w": 0.12, "h": 0.098}, preset_id="azur-promilia") is True

    # Bug #4: 3-line left-column wrapped quest warning merges into one line
    quest_regs = [
        {"id": 0, "text": "・このキャラクタ-はメインスト-", "box": [81, 367, 307, 18], "norm_box": {"x": 0.042, "y": 0.340, "w": 0.160, "h": 0.017}},
        {"id": 1, "text": "ーリのクエスト進行中です。クエ", "box": [90, 390, 298, 18], "norm_box": {"x": 0.047, "y": 0.361, "w": 0.155, "h": 0.017}},
        {"id": 2, "text": "ストを完了してください。", "box": [99, 413, 220, 18], "norm_box": {"x": 0.052, "y": 0.382, "w": 0.115, "h": 0.017}},
    ]
    grouped_q = filter_and_group_regions(quest_regs, preset_id="azur-promilia", scan_mode="all")
    assert len(grouped_q) == 1
    assert "ストを完了してください" in grouped_q[0]["text"]

    # Bug #5A: 2-line centered black-screen narration merges even when Line 1 ends with "。"
    nar_regs = [
        {"id": 0, "text": "シンフォーリアが獣人の狩人たちに見守られながら、弓を引き絞る。", "box": [614, 514, 681, 22], "norm_box": {"x": 0.320, "y": 0.476, "w": 0.355, "h": 0.020}},
        {"id": 1, "text": "矢がヒュンと飛んで、的の中心に命中した。", "box": [736, 544, 435, 22], "norm_box": {"x": 0.383, "y": 0.504, "w": 0.227, "h": 0.020}},
    ]
    grouped_n = filter_and_group_regions(nar_regs, preset_id="azur-promilia", scan_mode="all")
    assert len(grouped_n) == 1
    assert grouped_n[0]["kind"] == "dialogue"
    assert "矢がヒュンと飛んで" in grouped_n[0]["text"]


def test_v141_right_icon_trim_and_quest_bullet_digit_guard(tmp_path: Path) -> None:
    from overlay_hud import build_overlay_covers
    from translation_db import TranslationDBManager

    # Bug #6A: right-aligned edge prompt ending with trailing dot trims right edge to keep (A)/(X) clear
    covers = build_overlay_covers(
        blocks=[
            {
                "kind": "hud",
                "align": "right",
                "sentence": "高度アップ・",
                "display_translation": "Ascend",
                "box": [1743, 527, 124, 25],
                "norm_box": {"x": 0.9078, "y": 0.488, "w": 0.0646, "h": 0.0231},
            }
        ],
        capture_region={"left": 0, "top": 0, "width": 1920, "height": 1080},
        monitor={"left": 0, "top": 0, "width": 1920, "height": 1080},
    )
    assert len(covers) == 1
    assert covers[0].x + covers[0].w < 1850

    # Bug #6B: "9.シャルル村へ移動" / "ー9シャルル村へ移動" prefers plain quest match over {n}s countdown
    db_file = tmp_path / "quest_digit.sqlite"
    with sqlite3.connect(str(db_file)) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE lines (
                key TEXT PRIMARY KEY,
                source_text TEXT NOT NULL,
                speaker TEXT,
                screen_type TEXT,
                is_template INTEGER,
                translation TEXT,
                tier TEXT,
                source TEXT
            );
            CREATE TABLE names (
                source TEXT PRIMARY KEY,
                translation TEXT NOT NULL,
                type TEXT,
                notes TEXT
            );
            """
        )
        conn.execute("INSERT INTO meta VALUES ('game', 'azur-promilia')")
        conn.executemany(
            "INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("シャルル村へ移動", "シャルル村へ移動", None, "hud", 0, "Head to Charlulu Village", "human", "batch"),
                ("{n}シャルル村へ移動", "{n}シャルル村へ移動", None, "hud", 1, "Moving to Charlulu Village in {n}s", "human", "batch"),
            ],
        )
        conn.commit()
    mgr = TranslationDBManager(data_dir=tmp_path / "dbs", config_path=tmp_path / "cfg.json")
    mgr.load_active_db(db_file)
    for ocr_txt in ("9.シャルル村へ移動", "ー9シャルル村へ移動"):
        hit = mgr.lookup(ocr_txt)
        assert hit is not None
        assert hit["translation"] == "Head to Charlulu Village"


def test_v141_sticky_hud_ttl_column_dedupe_and_scene_learner_v3(tmp_path: Path) -> None:
    import json as _json
    from ocr_engine import SimpleRGBImage
    from overlay_hud import OverlayCover
    from overlay_stability import SceneLayoutLearner, StickyCoverTracker

    img = SimpleRGBImage(size=(64, 36), rgb_bytes=b"\x30\x30\x30" * (64 * 36))
    tracker = StickyCoverTracker(hud_max_age_sec=6.0, max_age_sec=15.0)
    old_cov = OverlayCover(x=1662, y=436, w=155, h=23, text="Quick Wheel", kind="hud", align="right", source_jp="クイックホイール", norm_x=0.8656, norm_y=0.4037, norm_w=0.0807, norm_h=0.0213)
    new_cov = OverlayCover(x=1677, y=575, w=155, h=23, text="Quick Wheel", kind="hud", align="right", source_jp="クイックホイール", norm_x=0.8734, norm_y=0.5324, norm_w=0.0807, norm_h=0.0213)
    merged, _ = tracker.merge_with_new(img, [old_cov], ["db"], now=10.0)
    assert len(merged) == 1
    # Vertically shifted duplicate in the same column collapses to fresher slot
    merged2, _ = tracker.merge_with_new(img, [new_cov], ["db"], now=11.0)
    assert len(merged2) == 1
    assert merged2[0].y == 575
    # HUD cover expires after 6s
    alive_after_7s = tracker.filter_alive(img, now=18.0)
    assert len(alive_after_7s) == 0

    # SceneLayoutLearner rejects v2 file and uses tight max_dist=0.012
    sc_path = tmp_path / "scene.json"
    sc_path.write_text(_json.dumps({"version": 2, "games": {"azur-promilia": {"hud_anchors": {"test@1:1": {"x": 0.1, "y": 0.1, "w": 0.1, "h": 0.02, "hits": 9}}}}}), encoding="utf-8")
    learner = SceneLayoutLearner(storage_path=sc_path)
    assert learner.get_summary("azur-promilia")["anchor_count"] == 0


def test_v141_menu_recall_no_unboundlocal_and_topdown_bmp_and_flight_recorder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io as _io
    import struct as _struct
    import zipfile as _zipfile
    import main as app_main
    from ocr_engine import SimpleRGBImage
    from overlay_hud import OverlayCover
    from logger_utils import LiveLogBufferHandler, ProcessResourceMonitor, SessionRecorder
    import logging as _logging

    # Top-down BMP header check (negative biHeight)
    rgb = SimpleRGBImage(size=(16, 10), rgb_bytes=b"\x10\x20\x30" * 160)
    bmp = rgb.to_bmp_bytes()
    assert bmp[:2] == b"BM"
    bi_h = _struct.unpack_from("<i", bmp, 22)[0]
    assert bi_h == -10

    # Menu Recall fast path (Bug #1): must NOT raise UnboundLocalError and must populate overlay_rect
    monkeypatch.setattr(
        app_main.runtime.menu_recall,
        "recall",
        lambda _img: {
            "covers": [OverlayCover(x=100, y=200, w=120, h=23, text="Quick Wheel", kind="hud", align="left", source_jp="クイックホイール", norm_x=0.05, norm_y=0.18, norm_w=0.06, norm_h=0.02)],
            "blocks": [{"sentence": "クイックホイール", "display_translation": "Quick Wheel", "translation_source": "db"}],
            "primary_block_index": 0,
            "primary_analysis": {"sentence": "クイックホイール", "display_translation": "Quick Wheel"},
            "diff_ratio": 0.0,
        },
    )
    res = app_main.runtime.process_image_pipeline(image=rgb, source="auto_watch")
    assert res["ocr"]["engine"] == "menu-recall"
    dbg = app_main.runtime.get_last_debug_frame()
    assert dbg is not None and isinstance(dbg.get("overlay_rect"), dict)

    # LiveLogBufferHandler ring buffer
    buf_h = LiveLogBufferHandler(maxlen=50)
    rec = _logging.LogRecord("lexilens.test", _logging.WARNING, __file__, 1, "hello warn", (), None)
    buf_h.emit(rec)
    entries = buf_h.get_entries(10)
    assert entries[-1]["level"] == "WARN"
    assert entries[-1]["message"] == "hello warn"

    # ProcessResourceMonitor sanity
    rm = ProcessResourceMonitor(min_interval_sec=0.0)
    sample = rm.sample(force=True)
    assert sample["cpu_percent"] >= 0.0
    assert sample["ram_mb"] >= 0.0

    # SessionRecorder start -> record -> stop redacted zip
    sr = SessionRecorder(max_keyframes=5, max_duration_sec=60.0, min_keyframe_interval_sec=0.0)
    sr.start()
    assert sr.is_recording() is True
    sr.record_event(
        image=rgb,
        source="auto_watch",
        raw_regions=[{"text": "Hello TestPlayer UID:1234567890", "box": [1, 1, 10, 5]}],
        overlay_covers=[{"x": 1, "y": 1, "w": 10, "h": 5, "kind": "hud", "text": "TestPlayer"}],
        overlay_rect={"left": 0, "top": 0, "width": 16, "height": 10},
        ocr_ms=12.5,
        resource_stats=sample,
    )
    saved = sr.stop_and_save(
        logs_dir=tmp_path,
        version="1.4.7",
        player_name="TestPlayer",
        redact_uid=True,
        redact_player=True,
    )
    assert Path(saved["path"]).exists()
    assert saved["keyframes"] == 1
    assert saved["events"] == 1
    with _zipfile.ZipFile(_io.BytesIO(Path(saved["path"]).read_bytes())) as zf:
        names = set(zf.namelist())
        assert "timeline.jsonl" in names
        assert "frames/frame_001.png" in names
        tl = zf.read("timeline.jsonl").decode("utf-8")
        assert "TestPlayer" not in tl
        assert "1234567890" not in tl
        assert "[PLAYER]" in tl


def test_v141_api_parity_and_option1_auto_quit_grace(
    hud_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import main as app_main

    star_client = TestClient(app_main._create_starlette_app())
    for client in (hud_client, star_client):
        assert client.get("/api/resources").status_code == 200
        live = client.get("/api/logs/live?lines=20")
        assert live.status_code == 200
        assert isinstance(live.json()["entries"], list)
        st = client.post("/api/recording/start")
        assert st.status_code == 200 and st.json()["recording"] is True
        sp = client.post("/api/recording/stop")
        assert sp.status_code == 200 and sp.json()["saved"] is True
        bad = client.get("/api/recording/download/../../secret.zip")
        assert bad.status_code in (400, 404)

    # Option 1 auto-quit grace check
    monkeypatch.setattr(app_main.runtime, "auto_quit_on_window_close", True)
    monkeypatch.setattr(app_main.runtime, "_restart_requested", False)
    monkeypatch.setattr(app_main.runtime, "_ever_had_ui_client", True)
    monkeypatch.setattr(app_main.runtime, "ws_clients", set())
    monkeypatch.setattr(app_main.runtime, "_last_ui_disconnect_ts", app_main.time.monotonic() - 10.0)
    assert app_main.runtime.has_active_ui_or_grace(grace_sec=3.5) is False
    monkeypatch.setattr(app_main.runtime, "_restart_requested", True)
    assert app_main.runtime.has_active_ui_or_grace(grace_sec=3.5) is True


def test_v142_api_status_cors_and_no_cache_headers(hud_client: TestClient) -> None:
    """file:// splash screen must be allowed to read /api/status on both FastAPI and Starlette."""
    import main as app_main

    star_client = TestClient(app_main._create_starlette_app())
    for client in (hud_client, star_client):
        resp = client.get("/api/status")
        assert resp.status_code == 200
        assert resp.headers.get("access-control-allow-origin") == "*"
        assert "no-store" in (resp.headers.get("cache-control") or "").lower()
        assert resp.json().get("version") == "1.4.7"


def test_v142_win32_pid_stats_never_raises_on_ctypes_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ctypes
    import logger_utils

    def _boom(*_args, **_kwargs):
        raise OSError("simulated WinDLL failure")

    monkeypatch.setattr(ctypes, "WinDLL", _boom, raising=False)
    assert logger_utils._read_win32_pid_stats(12345) == (0.0, 0)

    monkeypatch.setattr(logger_utils.sys, "platform", "win32")
    mon = logger_utils.ProcessResourceMonitor(min_interval_sec=0.0)
    snap = mon.sample(extra_pids=[99999], force=True)
    assert isinstance(snap["cpu_percent"], float)
    assert isinstance(snap["ram_mb"], float)


def test_v142_launcher_bat_parenthesized_crlf_and_splash_fallback() -> None:
    root = Path(__file__).resolve().parent.parent
    bat_bytes = (root / "Start-LexiLens.bat").read_bytes()
    assert b"\r\n" in bat_bytes
    assert b"\n" not in bat_bytes.replace(b"\r\n", b"")
    bat_text = bat_bytes.decode("utf-8")
    assert "v1.4.7" in bat_text
    assert "LEXILENS_SUPERVISED" not in bat_text
    assert ":launch_loop" not in bat_text
    assert "(\r\n    \"%PY_EXE%\" desktop_app.py --console" in bat_text
    assert "exit /b\r\n)" in bat_text

    splash_text = (root / "ui" / "splash.html").read_text(encoding="utf-8")
    assert '"1.4.7"' in splash_text
    assert 'mode: "no-cors"' in splash_text
    assert "redirectToApp" in splash_text




def test_v143_no_trailing_backslash_quote_in_bat_and_updater_sanitizes_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app_updater

    root = Path(__file__).resolve().parent.parent
    for name in ("Update-LexiLens.bat", "Start-LexiLens.bat"):
        raw = (root / name).read_bytes()
        assert b"\r\n" in raw
        assert b"\n" not in raw.replace(b"\r\n", b""), f"LF found in {name}"
        txt = raw.decode("utf-8")
        assert "--root \"%~dp0\"" not in txt
        assert "-AppRoot \"%~dp0\"" not in txt
        assert "/D \"%~dp0\"" not in txt
        assert "set \"APP_DIR=%~dp0\"" in txt
        assert "if \"%APP_DIR:~-1%\"==\"\\\" set \"APP_DIR=%APP_DIR:~0,-1%\"" in txt

    captured = {}

    def _fake_apply(app_root: Path):
        captured["root"] = app_root
        return {
            "previous_version": "1.4.1",
            "latest_version": "1.4.7",
            "updated_count": 3,
            "preserved": ["data/"],
        }

    monkeypatch.setattr(app_updater, "download_and_apply_update", _fake_apply)
    rc = app_updater._main(["--apply", "--root", str(tmp_path) + "\""])
    assert rc == 0
    assert captured["root"] == tmp_path


def test_v144_uuid_and_user_path_redaction_and_oss_docs_tally(
    hud_client: TestClient,
    tmp_path: Path,
) -> None:
    import io
    import zipfile
    import app_updater
    from logger_utils import SessionRecorder, draw_debug_boxes_png, redact_sensitive_text
    from ocr_engine import SimpleRGBImage

    bare_uuid = "550e8400-e29b-41d4-a716-446655440000"
    raw = (
        f"prefixed UUID: {bare_uuid} | bare={bare_uuid} | "
        r"win1=C:\Users\alice\Desktop\LexiLens | "
        r"win2=C:\\Users\\alice\\Desktop\LexiLens | "
        "uri=file:///C:/Users/alice/LexiLens | "
        "pub=C:\\Users\\Public\\Desktop\\LexiLens.lnk | "
        "posix=/home/alice/LexiLens | mac=/Users/alice/LexiLens"
    )
    scrubbed = redact_sensitive_text(raw, player_name="", redact_uid=True, redact_player=True)
    assert bare_uuid not in scrubbed
    assert "UID:[REDACTED]" in scrubbed
    assert "bare=[UUID]" in scrubbed
    assert "alice" not in scrubbed.lower()
    assert r"C:\Users\[USER]\Desktop\LexiLens" in scrubbed
    assert r"C:\\Users\\[USER]\\Desktop\LexiLens" in scrubbed
    assert "file:///C:/Users/[USER]/LexiLens" in scrubbed
    assert r"C:\Users\Public\Desktop\LexiLens.lnk" in scrubbed
    assert "/home/[USER]/LexiLens" in scrubbed
    assert "/Users/[USER]/LexiLens" in scrubbed

    # draw_debug_boxes_png blacks out bare RFC-4122 UUID OCR box even with empty player_name
    img = SimpleRGBImage((200, 100), bytes([180, 180, 180] * (200 * 100)))
    png_bytes = draw_debug_boxes_png(
        image=img,
        raw_regions=[{"text": bare_uuid, "box": [40, 20, 80, 20]}],
        redact_uid=True,
        redact_player=True,
        player_name="",
    )
    decoded = SimpleRGBImage.from_bytes(png_bytes)
    w, h = decoded.size
    center_off = (30 * w + 80) * 3
    assert tuple(decoded.rgb_bytes[center_off : center_off + 3]) == (8, 10, 14)

    # SessionRecorder scrubs bare UUIDs and user paths in timeline.jsonl and bundled logs
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True)
    (logs_dir / "runtime.log").write_text(
        f"path=C:\\Users\\alice\\Desktop\\LexiLens id={bare_uuid}\n", encoding="utf-8"
    )
    (logs_dir / "install.log").write_text(
        "install dir C:\\Users\\alice\\Desktop\\LexiLens\n", encoding="utf-8"
    )
    sr = SessionRecorder(max_keyframes=2, max_duration_sec=60.0, min_keyframe_interval_sec=0.0)
    sr.start()
    sr.record_event(
        image=img,
        source="auto_watch",
        raw_regions=[{"text": f"token {bare_uuid}", "box": [40, 20, 80, 20]}],
        overlay_covers=[{"x": 40, "y": 20, "w": 80, "h": 20, "kind": "hud", "text": bare_uuid}],
        overlay_rect={"left": 0, "top": 0, "width": 200, "height": 100},
    )
    saved = sr.stop_and_save(
        logs_dir=logs_dir,
        version=app_updater.APP_VERSION,
        player_name="",
        redact_uid=True,
        redact_player=True,
    )
    with zipfile.ZipFile(io.BytesIO(Path(saved["path"]).read_bytes())) as zf:
        tl = zf.read("timeline.jsonl").decode("utf-8")
        rt = zf.read("runtime.log").decode("utf-8")
        inst = zf.read("install.log").decode("utf-8")
        for blob in (tl, rt, inst):
            assert bare_uuid not in blob
            assert "alice" not in blob.lower()
        assert "[UUID]" in tl and "[UUID]" in rt
        assert "[USER]" in rt and "[USER]" in inst

    # Public OSS docs, neutral UI placeholder, glossary hygiene, CRLF & version tally
    root = Path(__file__).resolve().parent.parent
    index_html = (root / "ui" / "index.html").read_text(encoding="utf-8")
    assert "Akmal" not in index_html
    assert 'id="prevPathText"' in index_html
    assert sorted(p.name for p in (root / "glossaries").iterdir()) == ["general.json"]
    for rel in (
        "Start-LexiLens.bat",
        "Start-LexiLens-Console.bat",
        "Update-LexiLens.bat",
        "Build-Windows-Exe.bat",
        "ui/launcher_ui.ps1",
    ):
        raw_script = (root / rel).read_bytes()
        assert b"\r\n" in raw_script and b"\n" not in raw_script.replace(b"\r\n", b""), f"CRLF failed: {rel}"

    for doc in ("LICENSE", "CHANGELOG.md", "CONTRIBUTING.md", "PRIVACY.md", "SECURITY.md"):
        assert doc in app_updater.ALLOWED_TOP_FILES
        assert (root / doc).is_file()
    assert app_updater.APP_VERSION == "1.4.7"
    assert 'version = "1.4.7"' in (root / "pyproject.toml").read_text(encoding="utf-8")
    assert "v1.4.7" in (root / "README.md").read_text(encoding="utf-8")
    assert "## [1.4.7]" in (root / "CHANGELOG.md").read_text(encoding="utf-8")
    assert hud_client.get("/api/status").json()["version"] == "1.4.7"


def test_v145_compact_indexed_png_flight_recorder_and_shrink_endpoint_parity(
    hud_client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import struct
    import zipfile
    import logger_utils
    from ocr_engine import SimpleRGBImage

    # 1. Build a noisy gradient 320x180 RGB image (mimics real game frame)
    w, h = 320, 180
    px = bytearray(w * h * 3)
    for y in range(h):
        for x in range(w):
            off = (y * w + x) * 3
            px[off] = (x * 7 + y * 3) & 0xFF
            px[off + 1] = (x * 5 + y * 11 + ((x ^ y) * 13)) & 0xFF
            px[off + 2] = (y * 9 + ((x * 3) ^ (y * 7))) & 0xFF
    img = SimpleRGBImage((w, h), bytes(px))
    full_png = img.to_png_bytes()
    compact_png = img.to_compact_png_bytes()
    assert compact_png.startswith(b"\x89PNG\r\n\x1a\n")
    # IHDR color type at offset 8+4+4+9 = 25 must be 3 (PLTE indexed)
    assert compact_png[25] == 3
    assert len(compact_png) < len(full_png)

    # Round-trip decode works cleanly via SimpleRGBImage.from_bytes
    dec = SimpleRGBImage.from_bytes(compact_png)
    assert dec.size == (w, h)
    assert len(dec.rgb_bytes) == w * h * 3
    # Quantized 3-3-2 pixel error is bounded
    assert max(abs(dec.rgb_bytes[i] - px[i]) for i in range(0, len(px), 97)) <= 43

    # 2. SessionRecorder.stop_and_save writes compact color-type-3 keyframes by default
    rec_logs = tmp_path / "logs"
    rec_logs.mkdir(parents=True)
    sr = logger_utils.SessionRecorder(max_keyframes=2, max_duration_sec=60.0, min_keyframe_interval_sec=0.0)
    sr.start()
    sr.record_event(image=img, source="auto_watch", raw_regions=[], overlay_covers=[], overlay_rect={"left": 0, "top": 0, "width": w, "height": h})
    saved = sr.stop_and_save(logs_dir=rec_logs, version="1.4.7")
    with zipfile.ZipFile(io.BytesIO(Path(saved["path"]).read_bytes())) as zf:
        kf_png = zf.read("frames/frame_001.png")
        assert kf_png[25] == 3

    # 3. POST /api/recording/shrink works identically on FastAPI & Starlette + scrubs UUIDs/paths
    bare_uuid = "123e4567-e89b-12d3-a456-426614174000"
    big_zip = rec_logs / "lexilens-session-v1.4.1-20261230-120000.zip"
    with zipfile.ZipFile(big_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("frames/frame_001.png", full_png, compress_type=zipfile.ZIP_STORED)
        zf.writestr("timeline.jsonl", f'{{"id":"{bare_uuid}","path":"C:\\\\Users\\\\alice\\\\LexiLens"}}\n')
        zf.writestr("runtime.log", f"C:\\Users\\alice\\Desktop\\LexiLens {bare_uuid}\n")

    monkeypatch.setattr(main, "LOGS_DIR", rec_logs)
    monkeypatch.setattr(logger_utils, "LOGS_DIR", rec_logs)
    star_client = TestClient(main._create_starlette_app())
    for client in (hud_client, star_client):
        resp = client.post("/api/recording/shrink", json={"filename": big_zip.name})
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["filename"] == "lexilens-session-v1.4.1-20261230-120000-slim.zip"
        assert body["size_bytes"] < body["original_bytes"]
        assert body["frames_shrunk"] == 1
        dl = client.get(body["download_url"])
        assert dl.status_code == 200
        with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
            assert zf.read("frames/frame_001.png")[25] == 3
            tl = zf.read("timeline.jsonl").decode("utf-8")
            rt = zf.read("runtime.log").decode("utf-8")
            assert bare_uuid not in tl and bare_uuid not in rt
            assert "alice" not in tl.lower() and "alice" not in rt.lower()
            assert "[UUID]" in tl and "[USER]" in rt

    # 4. Shrink-Recording.bat follows APP_DIR quoting rule and pure CRLF
    root = Path(__file__).resolve().parent.parent
    raw_bat = (root / "Shrink-Recording.bat").read_bytes()
    assert b"\r\n" in raw_bat and b"\n" not in raw_bat.replace(b"\r\n", b"")
    bat_txt = raw_bat.decode("utf-8")
    assert 'set "APP_DIR=%~dp0"' in bat_txt
    assert "--shrink" in bat_txt
    assert 'id="shrinkRecordingBtn"' in hud_client.get("/").text


def test_v146_flight_recorder_findings_and_console_ui_fixes(
    hud_client: TestClient,
    tmp_path: Path,
) -> None:
    import io
    import json
    import sqlite3
    import zipfile
    import logger_utils
    from game_profiles import filter_and_group_regions, is_hud_noise
    from ocr_engine import SimpleRGBImage
    from overlay_hud import build_overlay_covers
    from translation_db import TranslationDBManager

    # 1. Console & Logs modal UI layout + dark scrollbars
    home = hud_client.get("/").text
    assert "logs-modal-card" in home
    assert "logs-actions-bar" in home
    assert "logs-close-btn" in home
    css = hud_client.get("/static/styles.css").text
    assert ".logs-actions-bar" in css
    assert "::-webkit-scrollbar" in css

    # 2. shrink_session_zip preserves valid JSON floats, repairs legacy [UID].99 & scrubs chat/browser titles
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True)
    src_zip = logs_dir / "lexilens-session-v1.4.4-20261230-184120.zip"
    img = SimpleRGBImage((64, 36), bytes([120, 140, 160] * (64 * 36)))
    with zipfile.ZipFile(src_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("frames/frame_001.png", img.to_png_bytes())
        zf.writestr(
            "timeline.jsonl",
            '{"t": 1.4, "wall": 1798713400.99, "raw": ["UID: 1234567890"]}\n'
            '{"t": 2.2, "wall": [UID].55, "raw": ["ok"]}\n',
        )
        zf.writestr(
            "runtime.log",
            "Detected 15 window(s): Discord.exe('Private Server | Chat',1078x959), "
            "msedge.exe('My Secret Tab',1920x1032), AzurPromiliaJP.exe('AzurPromiliaJP',1920x1080)\n",
        )
    res = logger_utils.shrink_session_zip(src_zip, logs_dir=logs_dir, redact_uid=True, redact_player=True)
    with zipfile.ZipFile(io.BytesIO(Path(res["path"]).read_bytes())) as zf:
        tl_lines = zf.read("timeline.jsonl").decode("utf-8").splitlines()
        assert len(tl_lines) == 2
        ev1 = json.loads(tl_lines[0])
        ev2 = json.loads(tl_lines[1])
        assert ev1["wall"] == 1798713400.99
        assert ev2["wall"] == 0.55
        assert "1234567890" not in tl_lines[0]
        rt = zf.read("runtime.log").decode("utf-8")
        assert "Private Server" not in rt
        assert "My Secret Tab" not in rt
        assert "Discord.exe('[REDACTED]'" in rt
        assert "AzurPromiliaJP.exe('AzurPromiliaJP'" in rt

    # 3. Quest sub-objective separation (never glue 9シャルル村へ移動 or 。シャルル村へ移動 onto ・ティティとノノと話す)
    for second_line in ("9シャルル村へ移動", "。シャルル村へ移動", "シャルル村へ移動"):
        grouped_q = filter_and_group_regions(
            [
                {"id": 0, "text": "・ティティとノノと話す", "box": [81, 360, 210, 20], "norm_box": {"x": 0.042, "y": 0.333, "w": 0.109, "h": 0.019}},
                {"id": 1, "text": second_line, "box": [81, 388, 210, 20], "norm_box": {"x": 0.042, "y": 0.359, "w": 0.109, "h": 0.019}},
            ],
            preset_id="azur-promilia",
            scan_mode="all",
        )
        assert len(grouped_q) == 2, f"Should keep separate for {second_line}: {grouped_q}"

    # 4. build_overlay_covers never crushes left quest title into a 64px vertical pillar
    mon = {"left": 0, "top": 0, "width": 1920, "height": 1080}
    covs = build_overlay_covers(
        [
            {"sentence": "本貝殻怪談", "display_translation": "The Shells' Ghost Story", "kind": "hud", "align": "left", "box": [23, 394, 150, 24], "norm_box": {"x": 23 / 1920, "y": 394 / 1080, "w": 150 / 1920, "h": 24 / 1080}},
            {"sentence": "fragment", "display_translation": "Sub", "kind": "hud", "align": "left", "box": [87, 394, 40, 24], "norm_box": {"x": 87 / 1920, "y": 394 / 1080, "w": 40 / 1920, "h": 24 / 1080}},
        ],
        None,
        mon,
    )
    shell_cov = next(c for c in covs if c.source_jp == "本貝殻怪談")
    assert shell_cov.w >= 110
    assert shell_cov.h <= 48

    # 5. DB rejects unfilled {n} templates, short pure-kana fuzzy mutations, and out-of-ratio trigram hits
    db_file = tmp_path / "v146.sqlite"
    with sqlite3.connect(str(db_file)) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE lines (
                key TEXT PRIMARY KEY,
                source_text TEXT NOT NULL,
                speaker TEXT,
                screen_type TEXT,
                is_template INTEGER,
                translation TEXT,
                tier TEXT,
                source TEXT
            );
            CREATE TABLE names (
                source TEXT PRIMARY KEY,
                translation TEXT NOT NULL,
                type TEXT,
                notes TEXT
            );
            INSERT INTO lines VALUES ('{n}秒後シャルル村へ移動', '{n}秒後シャルル村へ移動', '', '', 1, 'Moving to Charlulu Village in {n}s', 'official', 'db');
            INSERT INTO lines VALUES ('ポール', 'ポール', '', '', 0, 'Paul', 'official', 'db');
            INSERT INTO lines VALUES ('神技スパイトホーン', '神技スパイトホーン', '', '', 0, 'Divine Skill: Spitehorn', 'official', 'db');
            """
        )
    mgr = TranslationDBManager(tmp_path / "db_data")
    mgr.load_active_db(db_file)
    assert mgr.lookup("0シ帋ルル村へ移動") is None or "{n}" not in str(mgr.lookup("0シ帋ルル村へ移動"))
    wh_hit = mgr.lookup("ホイール")
    assert wh_hit is None or wh_hit.get("translation") != "Paul"
    sp_hit = mgr.lookup("スハイ・トホ-ンと決着をつけるつもり?")
    assert sp_hit is None or sp_hit.get("translation") != "Divine Skill: Spitehorn"

    # 6. Typing-in short line below speaker promotes to dialogue; top FPS overlay & noisy 2-kana dropped
    grouped_typing = filter_and_group_regions(
        [
            {"id": 0, "text": "、セレネ", "box": [890, 825, 140, 28], "norm_box": {"x": 0.464, "y": 0.764, "w": 0.073, "h": 0.026}},
            {"id": 1, "text": "スパイトホー)一", "box": [736, 942, 261, 23], "norm_box": {"x": 0.383, "y": 0.872, "w": 0.136, "h": 0.021}},
        ],
        preset_id="azur-promilia",
        scan_mode="all",
    )
    assert any(g.get("kind") == "dialogue" and "スパイトホー" in g.get("text", "") for g in grouped_typing)

    assert is_hud_noise(".町W当・イ第MOIMHを、|CPLI30%60℃4241", {"x": 0.25, "y": 0.01, "w": 0.3, "h": 0.02}, preset_id="azur-promilia") is True
    assert is_hud_noise("たた", {"x": 0.4, "y": 0.85, "w": 0.03, "h": 0.02}, preset_id="azur-promilia") is True


def test_v147_session_forensics_recall_prefix_bottombar_and_recorder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import io
    import json
    import logging
    import sqlite3
    import zipfile
    import main as app_main
    from game_profiles import filter_and_group_regions
    from logger_utils import SessionRecorder
    from ocr_engine import SimpleRGBImage
    from overlay_hud import OverlayCover
    from overlay_stability import MenuRecallCache, is_fade_or_blank_grid
    from translation_db import TranslationDBManager, is_valid_hud_db_query

    # 1. MenuRecallCache rejects fade-to-black / whiteout and purges poisoned disk entries on reload
    assert is_fade_or_blank_grid([5] * (32 * 18)) is True
    assert is_fade_or_blank_grid([250] * (32 * 18)) is True
    assert is_fade_or_blank_grid([40] * (32 * 18)) is False

    w, h = 64, 36
    img_black = SimpleRGBImage((w, h), bytes([6, 6, 6] * (w * h)))
    img_white = SimpleRGBImage((w, h), bytes([248, 248, 248] * (w * h)))
    img_menu = SimpleRGBImage((w, h), bytes([60, 60, 60] * (w * h)))
    covers = [
        OverlayCover(x=100, y=100, w=120, h=24, text="Map", source_jp="マップ", norm_x=0.05, norm_y=0.09, norm_w=0.06, norm_h=0.02),
        OverlayCover(x=100, y=140, w=120, h=24, text="Back", source_jp="戻る", norm_x=0.05, norm_y=0.13, norm_w=0.06, norm_h=0.02),
        OverlayCover(x=100, y=180, w=120, h=24, text="Filter", source_jp="フィルター", norm_x=0.05, norm_y=0.17, norm_w=0.06, norm_h=0.02),
    ]
    blocks = [
        {"sentence": "マップ", "display_translation": "Map", "translation_source": "db"},
        {"sentence": "戻る", "display_translation": "Back", "translation_source": "db"},
        {"sentence": "フィルター", "display_translation": "Filter", "translation_source": "db"},
    ]
    cache_path = tmp_path / "menu_recall_cache.json"
    mrc = MenuRecallCache(storage_path=cache_path)
    assert mrc.remember(img_black, covers, blocks, 0, {}) is False
    assert mrc.remember(img_white, covers, blocks, 0, {}) is False
    assert mrc.remember(img_menu, covers, blocks, 0, {}) is True
    assert mrc.recall(img_black) is None
    assert mrc.recall(img_white) is None
    assert mrc.recall(img_menu) is not None

    # Inject a poisoned fade-to-black entry into the JSON file and verify reload purges it
    raw_cache = json.loads(cache_path.read_text(encoding="utf-8"))
    raw_cache["entries"].append(
        {
            "grid": [4] * (32 * 18),
            "covers": [c.to_dict() for c in covers],
            "blocks": blocks,
            "primary_block_index": 0,
            "primary_analysis": {},
        }
    )
    cache_path.write_text(json.dumps(raw_cache), encoding="utf-8")
    mrc_reloaded = MenuRecallCache(storage_path=cache_path)
    assert mrc_reloaded.count() == 1
    assert len(json.loads(cache_path.read_text(encoding="utf-8"))["entries"]) == 1

    # 2. learned_memory.sqlite PRAGMA user_version v2 migration clears stale ocr_fixes, keeps user_overrides
    db_data = tmp_path / "db_v147"
    db_data.mkdir(parents=True)
    lm_path = db_data / "learned_memory.sqlite"
    with sqlite3.connect(str(lm_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE user_overrides (
                key TEXT PRIMARY KEY, bare_key TEXT NOT NULL, source_text TEXT NOT NULL,
                translation TEXT NOT NULL, updated_at REAL NOT NULL
            );
            CREATE TABLE ocr_fixes (
                raw_key TEXT PRIMARY KEY, raw_text TEXT NOT NULL, matched_key TEXT NOT NULL,
                translation TEXT NOT NULL, hit_count INTEGER NOT NULL DEFAULT 1, updated_at REAL NOT NULL
            );
            INSERT INTO user_overrides VALUES ('キボ', 'キホ', 'キボ', 'MyCustomKibo', 1.0);
            INSERT INTO ocr_fixes VALUES ('キホとスターリク', 'キホとスターリク', 'trigram', 'Proof used to Star Link with a Kibo.', 5, 1.0);
            PRAGMA user_version = 1;
            """
        )
    mgr = TranslationDBManager(db_data)
    with sqlite3.connect(str(lm_path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM ocr_fixes").fetchone()[0] == 0
        assert conn.execute("SELECT translation FROM user_overrides WHERE key='キボ'").fetchone()[0] == "MyCustomKibo"

    # 3. Lookup precision, percentage suffix stripping, misread trailing '!', trivial single kanji
    sample_db = tmp_path / "v147.sqlite"
    with sqlite3.connect(str(sample_db)) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE lines (
                key TEXT PRIMARY KEY, source_text TEXT NOT NULL, speaker TEXT, screen_type TEXT,
                is_template INTEGER, translation TEXT, tier TEXT, source TEXT
            );
            CREATE TABLE names (source TEXT PRIMARY KEY, translation TEXT NOT NULL, type TEXT, notes TEXT);
            INSERT INTO lines VALUES ('インストールパッケージのバージョン情報が見つかりませんでした。', 'インストールパッケージのバージョン情報が見つかりませんでした。', '', '', 0, 'The installation-package version information was not found.', 'official', 'db');
            INSERT INTO lines VALUES ('えへへ、そうですね。最近村に引きこもりがちだったので、ちょうどいい気分転換になりそうです！', 'えへへ、そうですね。最近村に引きこもりがちだったので、ちょうどいい気分転換になりそうです！', '', '', 0, 'Heh heh, you know, you are right. I have been cooped up in the village lately and needed a change of pace!', 'official', 'db');
            INSERT INTO lines VALUES ('ガー！', 'ガー！', '', '', 0, 'Gaah!', 'official', 'db');
            INSERT INTO lines VALUES ('この…！', 'この…！', '', '', 0, 'Why, you...!', 'official', 'db');
            INSERT INTO lines VALUES ('第', '第', '', '', 0, 'Wave', 'official', 'db');
            INSERT INTO lines VALUES ('現在地に戻る', '現在地に戻る', '', '', 0, 'Return to Current Location', 'official', 'db');
            INSERT INTO lines VALUES ('このキャラクターはメインストーリーのクエスト進行中です。クエストを完了してください。', 'このキャラクターはメインストーリーのクエスト進行中です。クエストを完了してください。', '', '', 0, 'This character is in the middle of a Main Story quest. Please complete the quest.', 'official', 'db');
            INSERT INTO lines VALUES ('ボス', 'ボス', '', '', 0, 'Boss', 'official', 'db');
            INSERT INTO lines VALUES ('ぶるる！', 'ぶるる！', '', '', 0, 'Bruru!', 'official', 'db');
            INSERT INTO lines VALUES ('探索度', '探索度', '', '', 0, 'Exploration', 'official', 'db');
            """
        )
    mgr.load_active_db(sample_db)
    assert is_valid_hud_db_query("第") is False
    assert mgr.lookup("インストー") is None
    assert mgr.lookup("えへへ、そうですね。") is None
    assert mgr.lookup("カ一") is None
    assert mgr.lookup("ー・・この") is None
    assert mgr.lookup("現在地に")["translation"] == "Return to Current Location"
    assert "Main Story quest" in mgr.lookup("・このキャラクターはメイン")["translation"]
    assert mgr.lookup("ガー！")["translation"] == "Gaah!"
    assert mgr.lookup("ホス、")["translation"] == "Boss"
    assert mgr.lookup("ぶるるL")["translation"] == "Bruru!"
    assert mgr.lookup("ぶるる一")["translation"] == "Bruru!"
    assert mgr.lookup("探索度53%")["translation"] == "Exploration 53%"

    # 4. Bottom-bar horizontal shortcut splitting & mid-line dialogue gap merging
    split_bar = filter_and_group_regions(
        [
            {
                "id": 0,
                "text": "現在地に戻る0マカーを作成ー",
                "box": [760, 1020, 440, 28],
                "norm_box": {"x": 0.396, "y": 0.944, "w": 0.229, "h": 0.026},
            }
        ],
        preset_id="azur-promilia",
        scan_mode="all",
    )
    assert len(split_bar) == 2
    assert split_bar[0]["text"] == "現在地に戻る"
    assert split_bar[1]["text"] == "マカーを作成"
    assert split_bar[0]["box"][0] < split_bar[1]["box"][0]

    # Counter like "10層" must NOT be split
    no_split_counter = filter_and_group_regions(
        [
            {
                "id": 0,
                "text": "潮汐の円環0層0戻る",
                "box": [760, 1020, 440, 28],
                "norm_box": {"x": 0.396, "y": 0.944, "w": 0.229, "h": 0.026},
            }
        ],
        preset_id="azur-promilia",
        scan_mode="all",
    )
    assert len(no_split_counter) == 1

    merged_dlg = filter_and_group_regions(
        [
            {"id": 0, "text": "、わかりました!", "box": [660, 898, 160, 28], "norm_box": {"x": 0.344, "y": 0.831, "w": 0.083, "h": 0.026}},
            {"id": 1, "text": "ーち", "box": [845, 898, 35, 28], "norm_box": {"x": 0.440, "y": 0.831, "w": 0.018, "h": 0.026}},
            {"id": 2, "text": "プルル、散歩の時間たよ~!", "box": [920, 898, 320, 28], "norm_box": {"x": 0.479, "y": 0.831, "w": 0.167, "h": 0.026}},
        ],
        preset_id="azur-promilia",
        scan_mode="all",
    )
    dlg_items = [g for g in merged_dlg if g.get("kind") == "dialogue"]
    assert len(dlg_items) == 1
    assert "わかりました!" in dlg_items[0]["text"]
    assert "プルル、散歩の時間" in dlg_items[0]["text"]

    # 5. SessionRecorder adaptive full-session thinning keeps <= max_keyframes & links "keyframe" in timeline.jsonl
    import logger_utils as _lu

    fake_now = [100.0]
    monkeypatch.setattr(_lu.time, "monotonic", lambda: fake_now[0])
    rec_logs = tmp_path / "rec_logs"
    rec_logs.mkdir()
    sr = SessionRecorder(max_keyframes=6, max_duration_sec=300.0, min_keyframe_interval_sec=1.0)
    sr.start()
    for i in range(20):
        fake_now[0] = 100.0 + i * 15.0
        sr.record_event(
            image=img_menu,
            source="auto_watch",
            raw_regions=[{"text": f"行{i}", "box": [10, 10, 40, 20]}],
            overlay_covers=[{"x": 10, "y": 10, "w": 40, "h": 20, "kind": "hud", "text": f"Line {i}"}],
            overlay_rect={"left": 0, "top": 0, "width": w, "height": h},
            ocr_ms=10.0,
        )
    saved = sr.stop_and_save(logs_dir=rec_logs)
    assert 3 <= saved["keyframes"] <= 6
    with zipfile.ZipFile(io.BytesIO(Path(saved["path"]).read_bytes())) as zf:
        tl_events = [json.loads(line) for line in zf.read("timeline.jsonl").decode("utf-8").splitlines() if line.strip()]
        linked = [e for e in tl_events if "keyframe" in e]
        assert len(linked) == saved["keyframes"]
        assert linked[0]["keyframe"] == "frames/frame_001.png"
        assert "frames/frame_001.png" in zf.namelist()
        # Early + late event spanned
        assert tl_events.index(linked[-1]) > tl_events.index(linked[0])
        assert linked[-1]["t"] >= 200.0

    # 6. auto_watch 0-region frame emits no WARNING log spam (manual upload still logs WARNING)
    monkeypatch.setattr(
        app_main.runtime.ocr_engine,
        "extract_regions",
        lambda _img, allow_deep_retry=False: {
            "language": "ja",
            "text": "",
            "regions": [],
            "region_count": 0,
            "engine": "mock-ocr",
            "processing_ms": 5.0,
            "warning": "No Japanese text detected automatically.",
        },
    )
    monkeypatch.setattr(app_main.runtime.menu_recall, "recall", lambda _img: None)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="lexilens.server"):
        app_main.runtime.process_image_pipeline(image=img_menu, source="auto_watch")
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING and "No Japanese text" in r.getMessage()]
        app_main.runtime.process_image_pipeline(image=img_menu, source="upload")
        assert [r for r in caplog.records if r.levelno >= logging.WARNING and "No Japanese text" in r.getMessage()]




