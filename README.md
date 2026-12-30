# LexiLens

**Local-first, anti-cheat-safe Japanese game & media active-recall learning companion — with a click-through Monitor 1 HUD overlay and a Material 3 Studio companion on Monitor 2.**

![Release](https://img.shields.io/badge/release-v1.4.5-blue)
![Platform](https://img.shields.io/badge/platform-Windows%2011-0078D4)
![Smart App Control](https://img.shields.io/badge/Smart%20App%20Control-Compatible-success)
![Runtime](https://img.shields.io/badge/core%20runtime-0%25%20AI%20%2F%200%25%20GPU-8A2BE2)
![Privacy](https://img.shields.io/badge/privacy-100%25%20Local--First-0f766e)
![License](https://img.shields.io/badge/license-MIT-informational)

LexiLens runs strictly as an external optical/display tool: it reads game text from screen pixels on **Monitor 1**, draws unobtrusive English labels in a separate click-through Win32 overlay (excluded from screen capture so it never reads itself), and syncs every captured line to **Monitor 2** with **furigana, Hepburn romaji, masked-by-default active-recall meanings, particle hints, custom glossaries, TTS audio, and SM-2 flashcards**.

- **Zero telemetry & 100% local-first** — no analytics, ads, cloud uploads, or external CDN scripts (see [`PRIVACY.md`](PRIVACY.md)).
- **Anti-cheat & ToS safe** — never hooks processes, reads game memory, injects DirectX/Vulkan DLLs, or modifies game files (see [`SECURITY.md`](SECURITY.md)).
- **Windows 11 Smart App Control safe** — uses official PSF-signed Python 3.12.8, pure-Python dependencies, and Microsoft-signed OS APIs (`Windows.Media.Ocr`, Win32 GDI, WPF, Edge `--app`).
- **Scoped to Japanese (`ja-JP`) in v1, extensible by design** — behind abstract `BaseLanguageAnalyzer`, `BaseOCREngine`, and `BaseTTSEngine` registries.

---

## Quick Start on Windows 11

### Option 1 — Zero-Install Desktop App (`Start-LexiLens.bat`) *(Recommended)*

1. Download the latest release ZIP from [**GitHub Releases**](https://github.com/akmalzurkanain/LexiLens/releases/latest) (e.g. `v1.4.5`) and extract it to a folder such as `C:\Apps\LexiLens`.
2. Double-click **`Start-LexiLens.bat`** — **no Python installation required**.
   - **First run:** Opens a Microsoft-signed WPF visual setup card (`ui/launcher_ui.ps1`) that downloads **official PSF-signed Python 3.12.8** into `.tools\psf-python\`, installs pure-Python dependencies + offline Japanese dictionary (`jamdict-data`), removes any unsigned `.pyd`/`.dll` files, and creates a `LexiLens.lnk` desktop shortcut.
   - **Daily launches:** Starts silently via windowless PSF-signed `pythonw.exe` (no terminal window), displays an instant offline Material 3 splash (`ui/splash.html`), and opens the companion app on **Monitor 2**.
   - **Console debugging:** Use **`Start-LexiLens-Console.bat`** if you ever want a raw startup console window.
3. Put your game in **Borderless Windowed** mode on **Monitor 1**, drag LexiLens onto **Monitor 2**, and press **`Start Live Overlay`** (or **`Alt + O`**).

### Keeping Up to Date (`Update-LexiLens.bat` / In-App Update)

Click the **Update** icon in the Navigation Rail — or run **`Update-LexiLens.bat`** — to pull the latest release in place from GitHub.

- Updates **only** allowlisted app code, UI assets, tests, and root documentation.
- **Strictly preserves** `data/`, `glossaries/`, `logs/`, `.tools/`, and `.venv/`.
- Offers **Restart Now** (cleanly relaunches and reloads your Monitor 2 window), **Close App Now**, or **Later**.

### Option 2 — Standalone Executable (`Build-Windows-Exe.bat`)

1. Run `Start-LexiLens.bat` once so `.tools\psf-python` is ready.
2. Double-click **`Build-Windows-Exe.bat`** to build `dist\LexiLens\LexiLens.exe` with PyInstaller.
3. *Note:* Unsigned PyInstaller executables may be blocked if Windows 11 Smart App Control is enforced unless locally code-signed.

---

## Feature Tour (`v1.4.5`)

### 1. Google Material 3 Studio UI
- **Dark & Light themes** with a slim Top App Bar and left Navigation Rail: **Live Overlay**, **Companion Learn**, **Saved**, **Quiz**, and **Settings & Privacy**.
- Auto-saving settings with live `Saved` status feedback and zero external CDN assets.

### 2. Monitor 1 Click-Through HUD Overlay & Smart Window Picker
- **Double-buffered Win32 GDI overlay (`Alt + O`):** Transparent, click-through, always-on-top, flicker-free rendering protected with `WDA_EXCLUDEFROMCAPTURE`.
- **Smart Window Picker:** Defaults to **Smart (Auto-Detect Game)** (skips browsers and game launchers), shows `[Auto-Detected]` or lets you pick any open window manually (`Entire Monitor 1` fallback), and auto-hides when you **Alt+Tab** away.
- **Readable, Icon-Safe Placement:** `Cover Text (Tight)` vs `Above Text (Keep Icons Clear)`, adjustable **Opacity (`55%–100%`)**, strict `Show speaker name` toggle, `DB / Live matches only` cleaner mode, Win32 `DrawTextW` auto-fit sizing, collision-free stacking, and right-edge keycap trimming.
- **Anti-Ghosting & Anti-Flicker Stability:** Dialogue fade-in settle wait, sticky pixel-watched covers with brightness checks, persistent **Menu Recall Cache** (`menu_recall_cache.json`), and **Scene Layout Learner** (`scene_layout_cache.json` `v3`).
- **Game Presets:** `Generic (Full Screen)` and `Azur Promilia (JP)` (16:9 dialogue band, quest merging, HUD noise filters, speaker split), with `Dialogue Only` or `All Screen Text` scan modes.

### 3. Monitor 2 Active-Recall Companion & Self-Learning Memory
- **Live Feed (`On Screen Now` + `History`):** Every covered Monitor 1 line syncs in real time with **English + Japanese + Furigana + Hepburn Romaji**, hover-to-pause/freeze, clickable word chips, `🔊` pronunciation, **`+ Save Word`**, and **`📖 Study →`**.
- **Active-Recall Masking:** In **Companion Learn**, English meanings stay hidden until clicked (with a hands-free **`Reveal All`** toggle and particle/katakana loanword hints).
- **Adaptive Reading & Overrides (0% GPU):**
  - **`✓ I Know This` (`learning_progress.json`):** Automatically fades furigana on mastered words while keeping readings visible on words you are still learning.
  - **`✎ Fix` Personal Overrides & Auto-Learned OCR Memory (`learned_memory.sqlite`):** Correct any line once to give it `#1` priority on both monitors and remember recurring OCR quirks locally.
- **Custom Glossaries:** Ships cleanly with only **`glossaries/general.json`** (`Default (General)`). Create per-game profiles anytime via `+ New` (longest-match pre-tokenization) or import the curated MIT-licensed Azur Promilia starter glossary on demand.
- **Translation DB Sync & Optional Fallback Translator:** 1-click download from a public Google Drive folder or local `.sqlite` upload (read-only validated & sanitized) with `{n}`/`{player}`/`{s}` templates, `×N` counts, and trigram/fuzzy recovery. Optional fallback translator defaults to **Off** (supports local Ollama / OpenAI-compatible endpoints or DeepL).
- **Vocab Bank & Spaced Repetition:** One-click save to `data/saved_vocab.csv`, SM-2 flashcard **Quiz** filterable by profile, and **Anki CSV export**.

### 4. Lightweight Performance & Smart Lifecycle
- **0% AI / 0% GPU core runtime:** Persistent PowerShell WinRT `Windows.Media.Ocr` worker with `FAST|` Auto-Watch mode, top-down BMP transfer, zero-region backoff, and `BELOW_NORMAL_PRIORITY_CLASS`.
- **Live CPU / RAM Pill:** Task-Manager-style `CPU % · RAM MB` (Python + WinRT worker via signed `kernel32.dll` / `psapi.dll`) in the Top App Bar, Live Console, Settings, and exported snapshots.
- **Performance Modes:** **Eco** (`1.2s` poll), **Balanced** (`0.8s` default), and **Fast** (`0.55s` story/VN).
- **Auto-Quit on Window Close:** Closing the desktop window cleanly stops the overlay, hotkeys, and local server after a `3.5s` reload grace period (toggleable in Settings, plus a **Quit** button in the rail).

### 5. Privacy-Redacted Diagnostics, Bug Snapshot & Flight Recorder
- **In-App Live Console (`` Ctrl + ` ``):** **Live Console**, **Runtime Log**, and **Install Log** tabs with `ALL / INFO / WARN / ERROR` filter chips, search, Pause/Resume, and Clear. Real-time streaming runs **only** while open (zero gameplay overhead).
- **Shrink Recording (`Shrink-Recording.bat` / Live Console):** Compresses older Flight Recorder `.zip` files into `*-slim.zip` (~12× smaller) and scrubs bare UUIDs / OS user paths.
- **Bug Snapshot (`Alt + B`):** Saves a local redacted `.zip` (`snapshot_annotated.png`, `frame_debug.json`, `summary.txt`, logs) to `logs/`.
- **Session Flight Recorder (`Alt + Shift + B`):** Records a lightweight redacted session `.zip` (`timeline.jsonl` + up to **30** compact 8-bit indexed PNG keyframes (`~2.5 MB` typical), auto-stops at **5 minutes**).
- **Automatic Redaction (On by Default):** Blacks out bottom-left/bottom-right corner UID zones and matching OCR boxes on PNGs, and scrubs configured `player_name` → `[PLAYER]`, `UID:`/`UUID:` → `UID:[REDACTED]`, bare RFC-4122 UUIDs → `[UUID]`, 9–14 digit IDs → `[UID]`, and OS usernames in paths (`C:\Users\[USER]\...`, `/home/[USER]/...`) across exported JSON, logs, Quick Reports, and **Copy Raw** clipboard text. See [`PRIVACY.md`](PRIVACY.md) for full details and tips before sharing bundles publicly.

---

## Keyboard Shortcuts

| Shortcut | Action |
| --- | --- |
| `Alt + O` | Toggle Monitor 1 HUD Overlay |
| `Alt + Q` | Snip a custom screen region on Monitor 1 |
| `Alt + R` | Re-capture the last screen or region |
| `Alt + B` | Save a privacy-redacted Bug Snapshot `.zip` to `logs/` |
| `Alt + Shift + B` | Start / stop the Session Flight Recorder (`.zip` saved to `logs/`) |
| `` Ctrl + ` `` | Open / close the in-app Live Console & Logs |
| `Ctrl + V` | Paste a screenshot image directly into Companion Learn |
| `Esc` | Dismiss the active modal dialog |

---

## Architecture & Module Map

```text
├── Start-LexiLens.bat           # One-click Windows launcher (fast pythonw.exe / WPF setup / --console)
├── Start-LexiLens-Console.bat   # Convenience shortcut for console diagnostic startup
├── Update-LexiLens.bat          # One-click in-place code & docs updater (preserves user data/)
├── Shrink-Recording.bat         # Double-click or drag-and-drop Flight Recording ZIP shrinker
├── Build-Windows-Exe.bat        # Optional standalone PyInstaller LexiLens.exe builder
├── app_updater.py               # Pure-stdlib GitHub Releases checker & safe allowlisted updater
├── desktop_app.py               # Standalone chromeless window wrapper (127.0.0.1 loopback)
├── main.py                      # FastAPI + pure-Python Starlette server & WebSocket live sync
├── window_tracker.py            # Win32 window picker, Smart Auto-Detect & Alt+Tab focus gating
├── overlay_hud.py               # Double-buffered Win32 click-through HUD overlay
├── overlay_stability.py         # Sticky pixel-watched covers & 32×18 persistent menu recall cache
├── translation_db.py            # Text normalization, templates, Drive sync & safe SQLite reader
├── game_profiles.py             # Layout presets, HUD clutter filters, speaker split & glossary import
├── screen_capture.py            # Per-Monitor DPI V2 awareness & full-monitor / region capture
├── ocr_engine.py                # BaseOCREngine + WinRT OCR / RapidOCR / manga-ocr & change filters
├── glossary_manager.py          # Per-game JSON profile CRUD & longest-match pre-tokenization
├── nlp_analyzer.py              # BaseLanguageAnalyzer + JapaneseNLPAnalyzer (pykakasi, jamdict)
├── tts_engine.py                # BaseTTSEngine + JapaneseTTSEngine (edge-tts cached + pyttsx3)
├── quiz_manager.py              # saved_vocab.csv persistence, SM-2 flashcards & Anki CSV export
├── logger_utils.py              # Rotating logs, redaction, CPU/RAM monitor, Snapshot & Flight Recorder
├── glossaries/general.json      # Sole default shared gaming & media glossary
├── ui/
│   ├── index.html               # Monitor 2 Material 3 Studio companion UI
│   ├── app.js                   # Frontend state, WebSocket sync, privacy preview & clipboard scrubber
│   ├── styles.css               # Dark & Light Material 3 theme styles
│   ├── overlay.html             # Optional transparent /overlay browser source (?obs=1 for OBS)
│   ├── splash.html              # Offline startup splash screen with CORS/no-cors redirect
│   └── launcher_ui.ps1          # Microsoft-signed PowerShell WPF first-run setup card
├── tests/                       # Automated pytest suite (FastAPI + Starlette parity, tmp_path isolated)
├── .github/ISSUE_TEMPLATE/      # Bug report & feature request forms
├── pyproject.toml               # Project metadata (v1.4.4) & pytest configuration
├── requirements.txt             # Optional full Python dependencies for CLI / dev installs
├── BRD.md                       # Business Requirements Document (aligned with v1.4.4)
├── CHANGELOG.md                 # Release history (v1.0.0 – v1.4.4)
├── CONTRIBUTING.md              # Contribution guidelines & architecture guardrails
├── PRIVACY.md                   # Local-first privacy & redaction documentation
├── SECURITY.md                  # Smart App Control, anti-cheat boundary & security reporting
└── LICENSE                      # MIT License
```

---

## Development & Testing

```bash
pip install -r requirements.txt
python desktop_app.py
```

Run checks:

```bash
pytest -v
node --check ui/app.js
```

See [`CONTRIBUTING.md`](CONTRIBUTING.md) before submitting a pull request.

---

## Documentation

- [`PRIVACY.md`](PRIVACY.md) — Data handling, opt-in network calls, and automatic snapshot/recording redaction.
- [`SECURITY.md`](SECURITY.md) — Smart App Control architecture, anti-cheat boundaries, and vulnerability reporting.
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — Rules and workflows for contributors.
- [`CHANGELOG.md`](CHANGELOG.md) — Version-by-version release notes.
- [`BRD.md`](BRD.md) — Functional and non-functional requirements aligned with `v1.4.5`.

---

## License & Attribution

- Licensed under the [**MIT License**](LICENSE).
- Text normalization rules, template key conventions, Google Drive folder indexing format, Azur Promilia (JP) 16:9 layout coordinates, and curated starter glossary entries were adapted from [`ph1-st/game-translation-hud`](https://github.com/ph1-st/game-translation-hud) (MIT License).
