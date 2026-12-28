# LexiLens — Universal Game & Media Learning Companion

**LexiLens** is an offline-capable, anti-cheat-safe active-recall learning companion built for playing games and reading media on a primary monitor (**Monitor 1**) while reading, analyzing, and translating live on a secondary monitor (**Monitor 2**).

- **Scoped to Japanese (`ja-JP`) for v1, Built to Scale:** All NLP, OCR, grammar hints, loanword detection, and TTS pipelines are scoped to Japanese (`ja`) in v1 and implemented behind abstract registries (`BaseLanguageAnalyzer`, `BaseOCREngine`, `BaseTTSEngine`) so new languages can plug in cleanly later.
- **Full-Screen Multi-Region Capture + Region Snipping:** Capture an **entire Monitor 1 game screen** (automatically detecting quest trackers, HUD labels, action prompts, and dialogue boxes) or snip a single custom region.
- **Anti-Cheat & ToS Safe:** Operates strictly as an external optical/image tool (`mss` pixel grabs, clipboard paste, and image uploads). Never attaches to game processes, reads memory, injects DirectX/Vulkan overlays, or modifies game files.
- **Default (`general`) Profile Out of the Box:** Ships cleanly with only the `Default (General)` glossary (`glossaries/general.json`). Create game-specific profiles anytime via `+ New`.

---

## Easiest Ways to Run on Your Windows PC

### Option 1: One-Click Desktop App (`Start-LexiLens.bat`) — Zero-Install & Smart App Control Safe
1. Download and extract the release ZIP (`v1.0.2.zip` or `LexiLens-Windows.zip`) to a folder on your PC (e.g., `C:\Apps\LexiLens`).
2. Double-click **`Start-LexiLens.bat`** — **no Python installation needed**.
   - Automatically downloads the **official PSF-signed Python 3.12.8** into `.tools\psf-python\` and installs pure-Python dependencies + offline Japanese dictionary (`jamdict`) with zero unsigned `.pyd` extensions, avoiding Windows 11 Smart App Control (`0xc0e90002`) blocks.
   - Uses Windows 11's built-in **Windows OCR (`Windows.Media.Ocr`)**, Windows SAPI speech, and Microsoft Edge `--app` window (all Microsoft-signed).
3. Drag the LexiLens window onto **Monitor 2** while playing your game on **Monitor 1**.

### Option 2: Build a Standalone `LexiLens.exe` (`Build-Windows-Exe.bat`)
1. Run `Start-LexiLens.bat` once so `.venv` is ready.
2. Double-click **`Build-Windows-Exe.bat`** to compile a self-contained **`dist\LexiLens\LexiLens.exe`** using PyInstaller (compiled natively on Windows so ONNX Runtime, OpenCV, and Win32 DPI hooks match your OS).
3. Pin `dist\LexiLens\LexiLens.exe` to your Start Menu or Taskbar.

---

## Dual-Monitor Gaming Controls

- **`🖥 Capture Full Screen`:** Captures all visible text across Monitor 1 (top-left quests, top-right HUD, bottom-right prompts, dialogue) and displays clickable boxes + per-region English translations.
- **`✂ Snip (Alt + Q)` & `⟳ Re-Capture (Alt + R)`:** Draw a region box once on Monitor 1 and press `Alt + R` as dialogue advances without stealing game focus.
- **`🎮 Live Overlay` (Default Tab) → `📖 Companion Learn`:** Opens directly into the Monitor 1 Live Overlay hub with a one-click **`▶ Start Live Overlay`** button. Every covered item on Monitor 1 syncs into **`On Screen Now`** (and deduplicated **`History`**) on Monitor 2 with inline **English + Japanese + Furigana + Romaji**, hover-to-pause, clickable word chips, `🔊` audio, **`+ Save Word`**, and **`📖 Study →`**.
- **Smart Window Picker (`[Auto-Detected]` + Manual Override):** Defaults to **Smart (Auto-Detect)** — automatically locks onto Azur Promilia (`AzurPromiliaJP.exe`) and shows it in the picker with `[Auto-Detected]`. Also lists every open desktop window (plus `Entire Monitor 1` fallback) so you can override manually anytime, and **auto-hides the overlay when you Alt+Tab** so it never reads your browser.
- **Self-Learning & Adaptive Study (0% GPU / No AI Required):**
  - **Auto-Learned OCR Fix Memory (`learned_memory.sqlite`):** Recurring trigram/fuzzy/trimmed OCR quirks are saved locally so future frames match instantly as `LEARNED` hits.
  - **1-Click Personal Translation Override (`✎ Fix`):** Edit any awkward or missing translation directly on Tab 1 — saved permanently with #1 priority across Monitor 1 and Monitor 2.
  - **Persistent Menu Recall Cache (`menu_recall_cache.json`):** Remembers menus with 3+ verified covers (32×18 fingerprint) across restarts and restores them without re-running OCR.
  - **Adaptive Known-Words & Seen-Count Tracking (`learning_progress.json`):** Mark mastered words as **`✓ I Know This`** to automatically fade/hide their furigana while keeping readings visible on words you're still learning.
- **Pure-Python Speed & Stability Engine:**
  - **Persistent WinRT OCR Worker + Fast BMP Transfer + 1.5× Missed-Scene Retry:** Keeps one background PowerShell `Windows.Media.Ocr` worker loaded in memory (~105 ms median), transfers raw 24-bit BMP, and automatically retries a 1.5× upscaled bottom dialogue band (then full frame) when a bright/stylized scene returns 0 text regions.
  - **Flicker-Free Double-Buffered Win32 GDI + Fast `0.8s` Sync:** Renders offscreen with `BitBlt` + immediate `UpdateWindow` (0.5s / 0.8s default / 1.5s / 2.5s / 3.5s scan speeds), and cleanly resets Auto-Watch signatures after empty cutscenes so returning overworld text redraws immediately.
  - **Strict `Show speaker name` Toggle:** Suppresses both dialogue speaker tags and standalone centered character nameplates (plus `type='character'` DB entries) when unchecked while keeping UI buttons (`Close`) and place/item names visible.
  - **Icon-Safe Overlay, Placement & Opacity:** Snugly clamps HUD label width (36px min, inward-anchored padding) and height so adjacent icons/keycaps stay unblocked. Includes **Label Placement** (`Cover Text (Tight)` vs `Above Text (Keep Icons Clear)`) and **Overlay Opacity** (`55%–100%`).
  - **Sticky Pixel-Watched Covers (Anti-Ghosting):** Contrast-normalized patch signatures + mean-brightness dimming checks keep verified `OVERRIDE`/`DB`/`LIVE` covers locked while clearing cleanly on popups, menus, and cutscenes (`grid >= 45%` / empty scene `>= 35%`).
  - **Character-Trigram DB Recovery, Noise Filtering & Tight Quest Merging:** Drops icon-digit/single-kana noise (`0の`, `0つ`, `◎の`), rescues icon-corrupted titles, merges wrapped 2-line quest objectives without merging adjacent quests, and blocks stray 1-char HUD hits.
  - **1-Click In-Place Updater + Auto-Restart (`Update-LexiLens.bat` / `🔄 Update`):** Updates only app code (`*.py`, `*.bat`, `ui/`, `tests/`, docs) from GitHub Releases while strictly preserving `data/`, `glossaries/`, `logs/`, `.tools/`, and `.venv/`. Shows an in-app prompt after updating so you can choose **Restart Now** (restarts in the same console via exit code `42` and auto-reloads your Monitor 2 window), **Close App Now**, or **Later** (keeps a top-bar reminder pill).
  - **Overlay: DB / Live Matches Only (Cleaner):** Hides rough word-by-word `GLOSS` boxes on Monitor 1 when a DB is loaded while keeping full breakdowns inside **Companion Learn**.
- **Auto-Fit & Non-Overlapping Overlay Text:** Uses Win32 `DrawTextW(..., DT_CALCRECT)` to fit English cover boxes cleanly, step font size down gracefully for dense lines, and separate colliding HUD boxes vertically.
- **`HUD Overlay (Alt + O)`:** Transparent, click-through, always-on-top English overlay rendered directly over **Monitor 1** using pure-Python Win32 APIs (`ctypes` + `user32.dll`/`gdi32.dll`, zero unsigned binaries). Excluded from screen capture (`WDA_EXCLUDEFROMCAPTURE`) so LexiLens never reads its own English. Works best with the game in **Borderless Windowed** mode.
- **Game Layout Presets & Translation Database Sync:**
  - **Game Layout Preset:** `Generic (Full Screen)` or `Azur Promilia (JP)` (16:9 dialogue band, speaker-name separation, HUD noise filtering).
  - **Scan Mode:** `Dialogue Only (Recommended)` or `All Screen Text`.
  - **Translation Database Sync:** 1-click download from a public Google Drive folder (validated & sanitized into a clean SQLite DB) or local `.sqlite` upload, with normalization, `{n}`/`{player}` templates, `×N` counts, key-prompt labels, and pure-Python fuzzy matching.
  - **1-Click Starter Glossary:** Import the curated MIT-licensed Azur Promilia character/term glossary on demand (`glossaries/general.json` stays the sole default).
  - **Optional Live Translator Fallback:** Off by default; optionally configure local Ollama / OpenAI-compatible endpoints or DeepL for lines missing from the DB (cached locally).
- **`/overlay` Browser Source (Streaming Only):** Transparent web overlay page (add `?obs=1` for OBS Browser Source streaming).
- **`Auto-Watch`:** Silently polls the targeted window/region using speckle-filtered luminance-grid change detection (`compute_luma_grid`) and perceptual hashing, pushing updates to Monitor 2 and the HUD overlay automatically.
- **`Always reveal on new capture (hands-free)`:** Unmasks English translations automatically for controller play.

---

## Architecture & Module Map

```text
├── Start-LexiLens.bat          # One-click Windows launcher (auto-setup + desktop window)
├── Update-LexiLens.bat         # One-click in-place code updater (preserves data/ & glossaries/)
├── Build-Windows-Exe.bat       # One-click standalone LexiLens.exe PyInstaller builder
├── app_updater.py              # Pure-stdlib GitHub release checker & safe allowlisted updater
├── desktop_app.py              # Native desktop window wrapper (pywebview / Edge --app mode)
├── main.py                     # FastAPI server + pure-Python Starlette fallback & WebSocket sync
├── window_tracker.py           # Pure-Python Win32 window picker, Smart Auto-Detect & Alt+Tab gating
├── overlay_hud.py              # Double-buffered Win32 click-through HUD overlay (cover/above, opacity)
├── overlay_stability.py        # Sticky pixel-watched covers & 32x18 menu recall cache (pure Python)
├── translation_db.py           # Text normalization, templates, Drive sync, safe SQLite sanitizer & names lookup
├── game_profiles.py            # Per-game layout presets, HUD clutter filter, speaker split & glossary import
├── screen_capture.py           # Windows Per-Monitor DPI V2 awareness, full-monitor & region mss capture
├── ocr_engine.py               # BaseOCREngine + WinRT OCR / RapidOCR + Japanese ratio & luma-grid filters
├── glossary_manager.py         # Per-game JSON profile CRUD + greedy longest-match pre-tokenization
├── nlp_analyzer.py             # BaseLanguageAnalyzer + JapaneseNLPAnalyzer (pykakasi, jamdict)
├── tts_engine.py               # BaseTTSEngine + JapaneseTTSEngine (edge-tts cached + pyttsx3 fallback)
├── quiz_manager.py             # saved_vocab.csv persistence, SM-2 spaced repetition, Anki CSV export
├── glossaries/general.json     # Default shared gaming & media glossary
├── ui/                         # Monitor 2 companion UI + transparent /overlay browser source
└── tests/                      # Automated pytest suite
```

---

## Manual CLI Run & Tests
```bash
pip install -r requirements.txt
python desktop_app.py
```
Run tests:
```bash
pytest -v
```

---

## Attribution
- Text normalization rules, template key conventions, Google Drive folder indexing format, Azur Promilia (JP) 16:9 layout coordinates, and curated starter glossary entries were adapted from [`ph1-st/game-translation-hud`](https://github.com/ph1-st/game-translation-hud) (MIT License).

