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
- **`Auto-Watch`:** Silently polls Monitor 1 using perceptual frame hashing (`dhash`) and pushes new translations to Monitor 2 automatically.
- **`Always reveal on new capture (hands-free)`:** Unmasks English translations automatically for controller play.

---

## Architecture & Module Map

```text
├── Start-LexiLens.bat          # One-click Windows launcher (auto-setup + desktop window)
├── Build-Windows-Exe.bat       # One-click standalone LexiLens.exe PyInstaller builder
├── desktop_app.py              # Native desktop window wrapper (pywebview / Edge --app mode)
├── main.py                     # FastAPI server, REST/WebSocket live sync routes, PyInstaller bundle support
├── screen_capture.py           # Windows Per-Monitor DPI V2 awareness, full-monitor & region mss capture
├── ocr_engine.py               # BaseOCREngine + RapidOCR scene detector + manga-ocr/Tesseract recognition
├── glossary_manager.py         # Per-game JSON profile CRUD + greedy longest-match pre-tokenization
├── nlp_analyzer.py             # BaseLanguageAnalyzer + JapaneseNLPAnalyzer (fugashi, pykakasi, jamdict)
├── tts_engine.py               # BaseTTSEngine + JapaneseTTSEngine (edge-tts cached + pyttsx3 fallback)
├── quiz_manager.py             # saved_vocab.csv persistence, SM-2 spaced repetition, Anki CSV export
├── glossaries/general.json     # Default shared gaming & media glossary
├── ui/                         # Monitor 2 dark-mode companion UI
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
