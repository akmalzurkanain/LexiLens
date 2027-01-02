# Business Requirements Document: LexiLens (`v1.4.7`)

## 1. Executive Summary & Objectives

LexiLens is a **local-first, offline-capable, anti-cheat-safe Japanese Game & Media Active-Recall Learning Companion** for Windows 11. Unlike standard translators that encourage passive reading by displaying full English sentences without context, LexiLens pairs a lightweight, click-through **Monitor 1 HUD overlay** with a **Monitor 2 Material 3 Studio companion** that breaks Japanese lines into tokens with furigana/romaji, supports masked-by-default active recall, tracks custom per-game terminology, and preserves strict user privacy.

- **Active Learning:** Let players attempt Japanese reading with furigana, Hepburn romaji, and grammar hints before revealing English definitions, and automatically fade furigana on mastered words.
- **Anti-Cheat & ToS Safety:** Operate strictly as an external optical/display tool (`mss` / `Windows.Graphics.Capture` pixels + separate click-through Win32 overlay). Never attach to game processes, read memory, inject DirectX/Vulkan overlays, or modify game files.
- **Universal Reusability:** Support any Japanese game, visual novel, manga reader, or video stream via switchable JSON glossary profiles and game layout presets.
- **Smart App Control & Privacy First:** Run cleanly on Windows 11 with Smart App Control ON, `0% AI / 0% GPU` in the core runtime, zero telemetry, and default export redaction.

## 2. Scope

- **In-Scope:** Multi-monitor full-screen capture & custom region snipping; clipboard paste (`Ctrl + V`) & image upload; offline Japanese OCR (`Windows.Media.Ocr` primary on Windows 11, `RapidOCR` / `manga-ocr` fallbacks); Japanese tokenization with furigana/hiragana, Hepburn romaji, and POS tags (`pykakasi`, `jamdict`, optional `fugashi`/`unidic-lite`); masked-by-default English meanings; particle & katakana loanword hints; switchable per-game JSON glossaries (`glossaries/general.json` default); Monitor 1 click-through Win32 HUD overlay with Smart Auto-Detect window tracking; translation DB sync & self-learning OCR/override/menu/layout caches; Japanese TTS audio; persistent vocabulary bank; SM-2 spaced-repetition quiz & Anki CSV export; Smart Launcher, resource monitor & Auto-Quit lifecycle; privacy-redacted Bug Snapshots, Session Flight Recorder & opt-in Live Console.
- **Out-of-Scope:** Game process hooking/memory reading, modifying game files, cloud user accounts/telemetry/billing, and native iOS/Android mobile apps.

## 3. Functional Requirements

1. **FR-01 — Dual Image Input & Full-Screen Capture:**
   - Support full Monitor 1 / target-window capture, custom region snipping (`Alt + Q`), re-capture last region (`Alt + R`), clipboard image paste (`Ctrl + V`), drag-and-drop/file upload, and luminance-grid `Auto-Watch`.
2. **FR-02 — Japanese OCR & Manual Correction:**
   - Extract Japanese text offline via persistent PowerShell WinRT `Windows.Media.Ocr` worker on Windows 11 (with `FAST|` Auto-Watch mode, 1.5× missed-scene retry, and optional `RapidOCR`/`manga-ocr` fallback).
   - Provide an editable sentence box for manual correction and immediate re-analysis.
3. **FR-03 — Tokenization & Reading Aids:**
   - Segment sentences and generate hiragana readings, furigana, Hepburn romaji, and POS metadata (`pykakasi` + `jamdict`, with optional `fugashi`/`unidic-lite` when installed).
   - Render token cards with surface form, base form, reading, romaji, and color-coded part of speech.
4. **FR-04 — Active-Recall Masking & Adaptive Furigana:**
   - Keep English definitions blurred/hidden by default in **Companion Learn**, with per-card click reveal, global `Reveal All / Hide All`, and `✓ I Know This` tracking (`learning_progress.json`) that fades furigana on mastered words.
5. **FR-05 — Grammar & Katakana Hints:**
   - Provide concise grammar explanations for common particles (`は`, `が`, `を`, `に`, `で`, `も`, `へ`, `から`, `まで`, `の`, `と`) and flag katakana loanwords alongside dictionary results.
6. **FR-06 — Multi-Game Glossary Profiles (`glossaries/`):**
   - Ship cleanly with only `glossaries/general.json` (`Default (General)`). Support creating per-game profiles, longest-match pre-tokenization, inline `+ Add to Glossary`, and on-demand starter glossary import.
7. **FR-07 — Audio Pronunciation (TTS):**
   - Play pronunciation for full sentences or individual words (`edge-tts` cached or local `pyttsx3` fallback).
8. **FR-08 — Vocabulary Bank:**
   - One-click save of words (surface, base form, reading, romaji, meaning, source sentence, and profile tag) into persistent `data/saved_vocab.csv`.
9. **FR-09 — Spaced-Repetition Quiz & Anki Export:**
   - Dedicated **Quiz** tab using SM-2 flashcards (filterable by profile or all profiles) with one-click Anki-compatible CSV export.
10. **FR-10 — Monitor 1 Click-Through HUD Overlay & Smart Window Picker:**
    - Render a double-buffered Win32 GDI click-through always-on-top overlay (`Alt + O`) excluded from capture (`WDA_EXCLUDEFROMCAPTURE`).
    - Support `Cover` vs `Above` label placement, adjustable opacity (`55%–100%`), strict speaker toggle, `DB / Live matches only` mode, auto-fit non-overlapping boxes, right-edge icon trimming, Smart Auto-Detect window tracking (skipping browsers/launchers), manual window override, and `Hide on Alt+Tab`.
11. **FR-11 — Translation Database Sync & Self-Learning Memory:**
    - Sync read-only validated/sanitized `.sqlite` translation DBs from public Google Drive folders or local upload, with text normalization, `{n}`/`{player}`/`{s}` templates, trigram/fuzzy recovery, `✎ Fix` personal overrides, auto-learned OCR fixes (`learned_memory.sqlite`), persistent 32×18 Menu Recall (`menu_recall_cache.json`), and `SceneLayoutLearner` (`v3`).
    - Support an optional, off-by-default fallback translator (Ollama/OpenAI-compatible or DeepL) with masked API keys.
12. **FR-12 — Smart Launcher, Resource Monitoring & Lifecycle:**
    - First-run Microsoft-signed WPF setup card (`ui/launcher_ui.ps1`), windowless daily launch via PSF-signed `pythonw.exe` + offline splash (`ui/splash.html`), `LexiLens.lnk` desktop shortcut, `Start-LexiLens-Console.bat`, and in-place allowlisted GitHub updater (`Update-LexiLens.bat` / exit code `42` restart) preserving `data/`, `glossaries/`, `logs/`, `.tools/`, and `.venv/`.
    - Live Task-Manager-style CPU% & RAM MB monitor (`kernel32.dll`/`psapi.dll`), **Eco / Balanced / Fast** performance modes, `BELOW_NORMAL_PRIORITY_CLASS`, and Option 1 **Auto-Quit on Window Close** (`3.5s` reload grace) + Navigation Rail Quit button.
13. **FR-13 — Privacy-Redacted Diagnostics, Bug Snapshot & Flight Recorder:**
    - Opt-in in-app **Live Console** (`` Ctrl + ` ``) with `ALL/INFO/WARN/ERROR` filtering, search, Pause/Resume, and Clear (zero gameplay overhead when closed).
    - Manual-only **Bug Snapshot (`Alt + B`)** and **Session Flight Recorder (`Alt + Shift + B`)** saving redacted `.zip` bundles (`timeline.jsonl` + up to 30 compact 8-bit indexed PNG keyframes (`~2.5 MB` typical), 5-minute cap) locally under `logs/`, plus 1-click **Shrink Recording** (`Shrink-Recording.bat` / `POST /api/recording/shrink`) to compress older `.zip` bundles into `*-slim.zip`.

## 4. Non-Functional Requirements

- **NFR-01 — Multi-Monitor & High-DPI Awareness:** Screen capture and overlay coordinates handle Windows multi-monitor virtual desktop offsets and Per-Monitor DPI V2 scaling accurately.
- **NFR-02 — Dual-Theme Material 3 Studio UI:** Provide a responsive local web UI (`ui/`, Dark & Light themes, zero external CDNs) served on `127.0.0.1` via FastAPI with full **Starlette fallback parity**, rendered in a chromeless `--app` desktop window (Edge/Chrome/`pywebview`).
- **NFR-03 — Modular, Tested Codebase:** Keep concerns separated across clean Python modules with automated pytest coverage isolated via `tmp_path`, and CRLF line endings on all `.bat` and `.ps1` scripts.
- **NFR-04 — Windows 11 Smart App Control Compliance:** Require zero unsigned binaries (`.exe`/`.pyd`/`.dll`/`.vbs`) on the default launch path; keep core runtime at `0% AI / 0% GPU`.
- **NFR-05 — Local-First Privacy & Default Export Redaction:** Zero telemetry or auto-uploads. Default-enable bottom-corner UID masking, OCR bounding-box masking (UID/UUID/Player Name), and text scrubbing for `player_name` (`[PLAYER]`), `UID:`/`UUID:` (`UID:[REDACTED]`), bare RFC-4122 UUIDs (`[UUID]`), 9–14 digit IDs (`[UID]`), and OS user home paths (`C:\Users\[USER]`, `/home/[USER]`) across snapshots, recordings, diagnostics ZIPs, Quick Reports, and clipboard log copies.
