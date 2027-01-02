# Changelog

All notable changes to **LexiLens** are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [1.4.7] — 2026-12-31

### Fixed
- **Self-Healing `MenuRecallCache` Fade/Blank Rejection (`overlay_stability.py`, `main.py`):** Added `is_fade_or_blank_grid()` to reject near-black fade-to-black and whiteout flash frames during `remember()`, `recall()`, and disk reload (automatically purging poisoned fade entries from `data/menu_recall_cache.json`). Also restricted `menu_recall.remember()` to genuine multi-label HUD/menu frames (`len(pre_nudge_covers) >= 3` and no dialogue covers).
- **Self-Healing `learned_memory.sqlite` Migration & Lookup Precision (`translation_db.py`):** Added one-time `PRAGMA user_version` v2 migration clearing stale pre-`v1.4.6` `ocr_fixes` while preserving `user_overrides` untouched; blocked short punctuation-padded bare keys (`len(bare_key) < 3` without kanji) and trivial single-kanji HUD fragments (`第`, `祠`, `祚`); bounded prefix lookup lengths so short fragments like `インストー` or finished lines like `えへへ、そうですね。` cannot expand into unrelated long strings; and added `NN%` percentage suffix stripping (`探索度53%` → `Exploration 53%`) plus misread trailing exclamation mark rescue (`ぶるるL` / `ぶるる一` → `Bruru!`).
- **Dialogue Gap Merging, Particle Grace & Horizontal Expansion (`game_profiles.py`, `main.py`, `overlay_stability.py`):** Promoted same-row dialogue fragments and widened horizontal gap tolerance (`0.06` → `0.22`) so mid-line OCR dropouts stay merged as one dialogue block; tightened the `1.8s` particle-garble restore guard to `bottom_jp_chars <= 5` (excluding centered speaker nameplates); and added horizontal width expansion (`cov.w > sc.cover.w + 24`) in `StickyCoverTracker`.
- **Bottom-Bar Controller Shortcut Splitting (`game_profiles.py`):** Split glued horizontal bottom-bar shortcut bars separated by misread round button icons (`0`/`O`/`◎`) into proportional sub-regions (`現在地に戻る0マカーを作成ー` → separate lookups) while avoiding false splits before counter units (`層`, `回`, `%`, etc.).
- **Full-Session Adaptive Flight Recorder & Log Hygiene (`logger_utils.py`, `main.py`):** Spread `SessionRecorder` keyframes across the entire session by thinning older frames and doubling the interval when `max_keyframes` is reached (strictly keeping `<= 30` compact PNGs), linked surviving frames via `"keyframe": "frames/frame_NNN.png"` in `timeline.jsonl`, and quieted `auto_watch` 0-region OCR warnings to debug level (eliminating log spam).

## [1.4.6] — 2026-12-30

### Fixed
- **Console & Logs Modal UI (`ui/index.html`, `ui/styles.css`):** Fixed the wrapped `×` close button by separating the header title/CPU badge + pinned close button from a clean two-group actions bar (**Copy Quick Report / Bug Snapshot / Shrink Recording / Export .zip** + **Open Folder / Refresh / Copy Raw**), widened the modal (`780px`), and added sleek dark custom scrollbars across logs, terms, and the live feed.
- **Flight Recorder JSONL & Window-Title Privacy (`logger_utils.py`, `main.py`):** Fixed `shrink_session_zip()` corrupting numeric floats (`"wall": 1798713400.99` → `[UID].99`) by introducing structured JSON/JSONL redaction that also repairs previously affected files, scrubbed Discord/WhatsApp/browser titles in legacy logs, and changed `handle_list_windows()` to log only the matched game process & resolution on state change (removing background app title leakage and log spam).
- **Quest Line Separation & 64px Pillar Fix (`game_profiles.py`, `overlay_hud.py`):** Stopped `_merge_wrapped_quest_lines()` from gluing separate quest objectives (`・ティティとノノと話す` + `9シャルル村へ移動` / `。シャルル村へ移動`), and fixed Pass 2 horizontal clamping in `build_overlay_covers()` so split quest fragments can never crush labels like `The Shells' Ghost Story` into `64px`-wide vertical pillars.
- **Unfilled `{n}` Placeholders & False Matches (`translation_db.py`):** Rejected template matches lacking extracted numbers (`Moving to Charlulu Village in {n}s`), blocked `<5`-char pure-kana fuzzy mutations (`ホイール` → `Paul`), stopped `lookup()` from resurrecting out-of-ratio trigram hits (`Divine Skill: Spitehorn`), and prevented `{n}`/`{s}` templates from being saved to learned OCR memory.
- **Cutscene Stability & Noise Filtering (`game_profiles.py`, `main.py`):** Promoted short typing-in lines beneath speaker nameplates into `dialogue_rows` so settle-wait holds them cleanly, added dialogue box micro-jitter locking and 1.8s particle-garble grace, filtered top-edge FPS/GPU telemetry (`℃`/`MHz`/`CPLI`/`GPLJ`/`RPM`), and dropped noisy 2-kana scraps (`たた`, etc.).

## [1.4.5] — 2026-12-30

### Added
- **Compact 8-bit indexed (`PLTE`) PNG keyframes:** Added pure-Python `SimpleRGBImage.to_compact_png_bytes()` and extended `_from_png_bytes()` to decode color-type `3` PNGs and fast-path filter-0 rows (`ocr_engine.py`). Flight Recorder `.zip` files now drop ~12× (from **~31.3 MB** down to **~2.5 MB** for 30 keyframes) while keeping lossless 24-bit RGB for single-frame `Alt + B` Bug Snapshots.
- **1-Click Shrink Recording:** Added `shrink_session_zip()` + CLI `--shrink` (`logger_utils.py`), `POST /api/recording/shrink` (FastAPI + Starlette parity), a **Shrink Recording** button in the Live Console modal, and **`Shrink-Recording.bat`** (double-click to shrink latest recording or drag-and-drop any `lexilens-session-*.zip`) to compress older bloated recordings into `*-slim.zip` while also scrubbing bare UUIDs and OS user paths.

## [1.4.4] — 2026-12-30

### Security & Privacy
- Hardened `redact_sensitive_text()` and `draw_debug_boxes_png()` in `logger_utils.py` to scrub **bare RFC-4122 UUIDs** (`[UUID]`) and **OS home-directory usernames** (`C:\Users\[USER]`, `C:/Users/[USER]`, `/home/[USER]`, `/Users/[USER]`) across Bug Snapshots, Flight Recordings, Diagnostics ZIPs, Quick Reports, and keyframe OCR bounding boxes — while keeping prefixed `UID:`/`UUID:` strings as `UID:[REDACTED]` and leaving `Public`/`Default` folders intact.
- Scrubbed clipboard output on **Copy Raw** inside the Live Console (`redactTextForClipboard()` in `ui/app.js`).
- Added a local path anonymization preview line in **Settings & Privacy** and replaced the personal placeholder example with a neutral default (`Traveler`).
- Expanded `.gitignore` to exclude personal runtime state (`data/learning_progress.json`, `data/menu_recall_cache.json`, `data/scene_layout_cache.json`, `data/*.sqlite`).

### Documentation & Open-Source Polish
- Added `LICENSE` (MIT), `PRIVACY.md`, `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, and `.github/ISSUE_TEMPLATE/` issue forms.
- Rewrote `README.md`, updated `BRD.md`, and added PEP 621 metadata to `pyproject.toml` so every doc matches `v1.4.4`.
- Expanded `app_updater.ALLOWED_TOP_FILES` so in-place updates keep public root docs in sync alongside app code.

## [1.4.3] — 2026-12-30

### Fixed
- Fixed `[WinError 123]` when running `Update-LexiLens.bat` caused by `%~dp0`'s trailing backslash escaping the closing quote in `"%~dp0"`.
- Stripped trailing `\` into `APP_DIR` across `Update-LexiLens.bat` and `Start-LexiLens.bat`, wrapped post-launch execution in a parenthesized block ending with `exit /b`, and hardened `--root` / `-AppRoot` parsing in `app_updater.py` and `ui/launcher_ui.ps1`.

## [1.4.2] — 2026-12-30

### Fixed
- Added CORS (`Access-Control-Allow-Origin: *`) and no-cache headers on `/api/status` (FastAPI + Starlette) and added a `no-cors` fallback redirect in `ui/splash.html` so `file://` splash launches redirect reliably.
- Hardened Win32 `ctypes` process stats (`_read_win32_pid_stats`) for 64-bit Windows 11 safety and attached `uvicorn.error` to `logs/runtime.log`.
- Switched `Start-LexiLens.bat` console launch to a single parenthesized block with `exit /b` to prevent batch byte-offset corruption during self-updates.

## [1.4.1] — 2026-12-30

### Added
- Microsoft-signed WPF visual first-run setup card (`ui/launcher_ui.ps1`), windowless daily launch via PSF-signed `pythonw.exe`, offline splash screen (`ui/splash.html`), `LexiLens.lnk` shortcut creator, and `Start-LexiLens-Console.bat`.
- Option 1 **Auto-Quit on Window Close** (`3.5s` grace timer for reloads/restarts) and a Quit button in the Navigation Rail.
- Opt-in in-app **Live Console** (`` Ctrl + ` ``) with `ALL / INFO / WARN / ERROR` filtering, search, Pause/Resume, and Clear.
- Task-Manager-style live **CPU % & RAM MB** resource monitor (`kernel32.dll` / `psapi.dll`), **Performance Mode** selector (`Eco` / `Balanced` / `Fast`), `FAST|` WinRT OCR mode, and `BELOW_NORMAL_PRIORITY_CLASS`.
- **Session Flight Recorder (`Alt + Shift + B`)** saving `timeline.jsonl` + up to 30 `2×` downscaled redacted keyframes into `logs/lexilens-session-*.zip`.

### Fixed
- Fixed Menu Recall `UnboundLocalError` (`overlay_rect` → `recall_rect`).
- Shortened HUD sticky TTL (`45s` → `6s`), tightened anchor snap (`0.035` → `0.012`), added column-wide eviction, and bumped `SceneLayoutLearner` to `v3`.
- Filtered icon-dot hallucinations, merged 3-line left-column quest warnings and 2-line centered black-screen narration, trimmed right-edge `(A)/(X)` prompts, and preferred plain quest matches over `{n}` countdown templates.

## [1.4.0] — 2026-12-30

### Added
- **Google Material 3 Studio UI** with Dark & Light themes, Navigation Rail, auto-save status pill, and streamlined Settings & Privacy layout.
- **Privacy Auto-Redaction & `Alt + B` Bug Snapshot:** Automatic bottom-corner UID masking and OCR box/text scrubbing for UID/UUIDs and Player Name.
- 48-character UUID-compatible `player_name` template matching and zero-region OCR backoff.

## [1.3.x] — 2026-12-29

### Highlights
- **v1.3.8:** Fixed stray dialogue fragments, black-screen narration, shop grid clamping, and overlay flicker.
- **v1.3.7:** Added annotated Bug Snapshot export, overlay stability improvements, right-side choice handling, and DB guards.
- **v1.3.6:** Faster Auto-Watch, settings save fixes, tutorial OCR rescue, and `SceneLayoutLearner`.
- **v1.3.5:** Anti-blink dialogue settle, translucent grace window, center lock, and Quick Report DB metrics fix.
- **v1.3.4:** Dialogue fade-in wait, pure-Python furigana, `{s}` placeholders, and 1-click log diagnostics.
- **v1.3.1–v1.3.3:** Skip browsers & game launchers in Smart Auto-Detect, `WinError 32` OCR fix, Esc/backdrop modal dismiss.
- **v1.3.0:** In-app update modal with safe auto-restart (exit code `42`) and auto-close.

## [1.2.x] — 2026-12-28

### Highlights
- **v1.2.6–v1.2.9:** 1-click in-place GitHub updater (`app_updater.py` / `Update-LexiLens.bat`), update badge, HTTP 415 fix, cache-busting headers, strict speaker toggle, and missed-scene OCR retry.
- **v1.2.2–v1.2.5:** Persistent WinRT OCR worker, trigram DB matching, sticky pixel-watched covers, `menu_recall_cache.json`, `learned_memory.sqlite`, `learning_progress.json`, DB-only overlay mode, and Monitor 2 live feed upgrade.
- **v1.2.0–v1.2.1:** Smart Window Picker (`[Auto-Detected]` + manual override + Alt+Tab gating), Live Overlay landing tab, and auto-fit non-overlapping HUD boxes.

## [1.1.0] — 2026-12-27

### Added
- Transparent, click-through Win32 HUD overlay on Monitor 1 (`WDA_EXCLUDEFROMCAPTURE`).
- Translation database sync (Google Drive / `.sqlite`), normalization, `{n}`/`{player}` templates, and Azur Promilia (JP) 16:9 layout preset.

## [1.0.x] — 2026-12-13

### Added
- Initial public release: dual-monitor Japanese active-recall learning companion, Smart App Control-safe PSF Python 3.12.8 setup, `glossaries/general.json`, `pykakasi`/`jamdict` NLP analysis, TTS audio, saved vocabulary bank, SM-2 spaced-repetition quiz, and Anki CSV export.
