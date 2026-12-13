# Business Requirements Document: LexiLens (Universal Japanese Game & Media Learning Companion)

## 1. Executive Summary & Objectives
Build an offline-capable, non-intrusive Japanese Game & Media Learning Companion for Windows/PC. Unlike standard translators that encourage passive reading by outputting full English sentences immediately, LexiLens enforces active recall: it captures Japanese text externally from screen regions or clipboard images, breaks sentences down into readable tokens with kana/romaji, hides English definitions until clicked, and tracks custom terminology across switchable per-game glossaries.

- **Active Learning:** Require the user to attempt reading Japanese kana/romaji and grammar structure before revealing English definitions.
- **Anti-Cheat & ToS Safety:** Operate strictly as an external optical/image tool. Never attach to game processes, read memory, inject DirectX/Vulkan overlays, or modify game files.
- **Universal Reusability:** Support any Japanese game, visual novel, manga reader, or video stream via switchable JSON glossary profiles.

## 2. Scope
- **In-Scope:** Multi-monitor screen region snipping + "re-capture last region" hotkey; clipboard image paste (`Ctrl + V`) and image upload (for cloud/browser workflows); offline Japanese OCR (horizontal & vertical text); morphological tokenization with furigana/hiragana, Hepburn romaji, and POS tags; masked-by-default English meanings; particle grammar & katakana loanword hints; switchable per-game JSON glossary profiles with longest-match pre-tokenization and inline term creation; Japanese TTS audio playback; persistent vocabulary bank; spaced-repetition quiz tab and Anki CSV export.
- **Out-of-Scope:** Game process hooking/memory reading, modifying game files, multi-user authentication/billing, and native iOS/Android mobile apps.

## 3. Functional Requirements
1. **FR-01 — Dual Image Input:**
   - Support desktop multi-monitor region snipping via a customizable global hotkey (default `Alt + Q`) plus a "Re-capture Last Region" hotkey (`Alt + R`) for advancing dialogue boxes without redrawing the selection box.
   - Support clipboard image paste (`Ctrl + V`) and drag-and-drop/file upload so the app also works cleanly if hosted/tested in a cloud or browser environment.
2. **FR-02 — Japanese OCR & Manual Correction:**
   - Extract Japanese text from captured images using `manga-ocr` (supporting stylized game fonts as well as horizontal and vertical text layouts).
   - Display the captured sentence in an editable text box so the user can manually fix any misread kanji/kana and re-run analysis immediately.
3. **FR-03 — Tokenization & Reading Aids:**
   - Segment sentences using `fugashi` (`unidic-lite`) and generate hiragana readings + Hepburn romaji via `pykakasi`.
   - Render each token as a clean card displaying surface form, dictionary base form, hiragana reading, romaji, and color-coded part of speech (noun, verb, adjective, particle).
4. **FR-04 — Active-Recall Masking:**
   - Keep English definitions (looked up via `jamdict`) blurred or hidden by default on every new capture.
   - Allow single-click reveal per word card as well as a global "Reveal All / Hide All" toggle.
5. **FR-05 — Grammar & Katakana Hints:**
   - Provide concise hover/click grammar explanations for common particles (`は`, `が`, `を`, `に`, `で`, `も`, `へ`, `から`, `まで`, `の`, `と`).
   - Flag katakana loanwords and show their likely English origin alongside dictionary results.
6. **FR-06 — Multi-Game Glossary Profiles (`glossaries/`):**
   - Manage multiple JSON glossary files (e.g., `general.json` plus user-created game profiles) via a top-bar profile dropdown and `+ New Profile` button.
   - Perform longest-match pre-tokenization against the active profile + `general.json` so multi-kanji character names, skills, and lore terms stay grouped as single tokens instead of splitting.
   - Provide an inline `+ Add to Glossary` action on any token or highlighted text span to save custom readings and meanings to the active profile on the fly.
7. **FR-07 — Audio Pronunciation (TTS):**
   - Include audio playback buttons (using local Windows TTS `pyttsx3` or `edge-tts`) to pronounce either the full captured sentence or individual words.
8. **FR-08 — Vocabulary Bank:**
   - Allow one-click saving of any word (surface form, base form, reading, romaji, meaning, full source sentence, and active game profile tag) into persistent local storage (`saved_vocab.csv`).
9. **FR-09 — Spaced-Repetition Quiz & Anki Export:**
   - Include a dedicated "Study / Quick Quiz" tab that tests saved words using spaced-repetition flashcards (filterable by game profile or all profiles) and provides a one-click Anki-compatible CSV export.

## 4. Non-Functional Requirements
- **NFR-01 — Multi-Monitor & High-DPI Awareness:** Screen capture coordinates must handle Windows multi-monitor virtual desktop offsets and mixed DPI scaling accurately.
- **NFR-02 — Ergonomic Dark-Mode UI:** Use a modern dark-mode interface (CustomTkinter or PySide6, or a clean local web UI if better suited for dual desktop/cloud operation) designed for comfortable reading on a secondary monitor alongside games.
- **NFR-03 — Modular Codebase:** Organize the project into clean, maintainable modules (e.g., `main.py`, `ocr_engine.py`, `nlp_analyzer.py`, `glossary_manager.py`, `quiz_manager.py`, `ui/`) along with `requirements.txt` and `README.md`.
