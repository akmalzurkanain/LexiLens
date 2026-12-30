# Contributing to LexiLens

Thank you for helping improve LexiLens! Contributions — bug reports, privacy hardening, OCR/overlay fixes, game presets, docs, and tests — are all welcome.

## Ground Rules

Every pull request must keep these core guarantees intact:

1. **Smart App Control Compatible (Windows 11):** Keep the default runtime pure-Python stdlib + PSF-signed Python 3.12.8 + Microsoft-signed OS APIs. Do not require unsigned `.exe`, `.pyd`, `.dll`, or `.vbs` files, and do not load external CDN assets in `ui/`.
2. **0% AI / 0% GPU Core Runtime:** Keep the default capture, OCR, matching, and overlay pipeline lightweight and CPU-friendly without mandatory local LLM or GPU dependencies.
3. **FastAPI + Starlette Parity:** `main.py` supports both FastAPI and a pure-Python Starlette fallback (used on Windows Smart App Control installs). Every API route, response field, and header change must be updated in **both** apps.
4. **Default Glossary Hygiene:** `glossaries/` must ship with **only** `glossaries/general.json`. Game-specific glossaries belong as on-demand imports or user-created profiles.
5. **Windows Script Line Endings:** All `.bat` and `.ps1` files must use **CRLF (`\r\n`)** line endings. Always strip the trailing backslash from `%~dp0` before passing it inside quoted CLI arguments (`APP_DIR` pattern).
6. **Privacy First:** Never commit personal `data/`, `logs/`, `*.sqlite` caches, or release ZIP archives. Test any changes to logging or export formats against `redact_sensitive_text` and `draw_debug_boxes_png`.
7. **Isolated Tests:** Use pytest's `tmp_path` fixture so tests never mutate local user data or logs.

## Local Development Setup

```bash
pip install -r requirements.txt
python desktop_app.py
```

## Running Checks Before Opening a PR

```bash
pytest -v
node --check ui/app.js
```

Also confirm:
- `glossaries/` contains only `general.json`.
- Any edited `.bat` / `.ps1` files preserve pure CRLF (`\r\n`) line endings.
- Documentation (`README.md`, `CHANGELOG.md`, `PRIVACY.md`) stays aligned if you change user-visible behavior, shortcuts, or export formats.

## Reporting Bugs with Snapshots or Recordings

1. Press **`Alt + B`** (Bug Snapshot) or **`Alt + Shift + B`** (Session Flight Recorder) while reproducing the issue, or copy the **Quick Report** from Live Console (`` Ctrl + ` ``).
2. Confirm both privacy checkboxes in **Settings & Privacy** are checked.
3. Quickly open the generated PNGs inside `logs/` to make sure nothing outside the corner UID zones (such as chat or a menu name) is visible before attaching to a GitHub issue.

## Pull Request Style

- Keep PRs focused on one logical change.
- Include targeted pytest coverage in `tests/` (testing both FastAPI and Starlette when touching routes).
- Note whether you tested on Windows 11 desktop, Linux/macOS, or via pytest mocks.
