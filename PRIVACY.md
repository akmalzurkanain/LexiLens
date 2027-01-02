# Privacy Policy

**LexiLens (`v1.4.7`)** is built to be **100% local-first, offline-capable, and privacy-respecting**.

## Summary

- **Zero telemetry:** LexiLens includes no analytics, crash reporters, tracking pixels, advertising SDKs, or external CDN scripts.
- **Local-only server:** The companion UI binds strictly to loopback (`127.0.0.1`), so other devices on your network cannot access it.
- **Offline capture & OCR:** On Windows 11, screen capture (`Windows.Graphics.Capture` / `mss`) and OCR (`Windows.Media.Ocr` via PowerShell WinRT) run entirely on your PC. Screenshots are never uploaded anywhere.
- **Manual-only recordings & snapshots:** Bug Snapshots (`Alt + B`) and Flight Recordings (`Alt + Shift + B`) never run automatically in the background and are only saved locally under `logs/` when you trigger them.

## Where Your Local Data Lives

All personal state stays inside your LexiLens folder and is **preserved during in-place updates**:

| Path | Contents |
| --- | --- |
| `data/` | Settings (`hud_settings.json`), saved vocabulary (`saved_vocab.csv`), adaptive reading progress (`learning_progress.json`), menu recall & scene layout caches, translation DBs (`translation_dbs/`), learned OCR memory, TTS cache, and optional local translator config (`translator_config.json`). |
| `glossaries/` | Ships with only `general.json` by default; any custom game glossaries you create stay local. |
| `logs/` | Rotating `runtime.log`, `install.log`, and any `Alt + B` snapshot / `Alt + Shift + B` recording (and `*-slim.zip`) files you generate. |

Delete any file in `logs/` or `data/` at any time to clear it.

## Automatic Export Redaction (Enabled by Default)

Whenever you export a **Bug Snapshot (`Alt + B`)**, **Flight Recording (`Alt + Shift + B`)**, **Shrink Recording (`Shrink-Recording.bat`)**, **Diagnostics `.zip`**, **Quick Report**, or click **Copy Raw** in the Live Console, LexiLens scrubs identifying data automatically using the two privacy toggles in **Settings & Privacy**:

1. **Keyframe & Snapshot PNGs (`frames/frame_*.png`, `snapshot_annotated.png`)**
   - Blacks out the **bottom-left and bottom-right corner UID watermark zones** (bottom `5.5%` height × `24%` width on each side).
   - Blacks out any OCR bounding box whose detected text contains a `UID:` / `UUID:` label, a **bare RFC-4122 UUID**, a 9–14 digit game UID, or your configured **Player Name**.
2. **Exported Text, JSON & Logs (`timeline.jsonl`, `frame_debug.json`, `summary.txt`, `runtime.log`, `install.log`, Clipboard)**
   - Configured `player_name` → `[PLAYER]`
   - Prefixed `UID:...` / `UUID:...` strings → `UID:[REDACTED]`
   - Bare RFC-4122 UUIDs (`xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx`) → `[UUID]`
   - Bare 9–14 digit numeric game UIDs → `[UID]`
   - Local OS home-directory usernames (`C:\Users\<name>\...`, `C:/Users/<name>/...`, `file:///C:/Users/<name>/...`, `/home/<name>/...`, `/Users/<name>/...`) → `[USER]` (shared folders like `Public` / `Default` are preserved).

During a Flight Recording, raw frames are held in memory only (capped at **30 keyframes** / **5 minutes**), saved as compact 8-bit indexed PNGs (`~2.5 MB` typical total), and discarded immediately once the redacted `.zip` is written to `logs/`.

## Before Sharing a Snapshot or Recording Publicly

Redaction significantly lowers accidental leakage, **but please double-check screenshots before posting them on GitHub or Discord**:
- **Fill in Player Name / UUID** in **Settings & Privacy** if your character name or ID appears outside the bottom corners (pause menus, chat, top-right HUD).
- **Non-corner text relies on OCR detection:** stylized fonts or icons that WinRT OCR misses will not automatically be blacked out in PNGs.
- **Keep `Hide on Alt+Tab` enabled** so switching away from your game does not capture unrelated desktop windows.
- **Leave both privacy redaction checkboxes enabled** when sharing logs or bundles.

## Opt-In Network Requests Only

LexiLens makes outbound network connections **only** when you explicitly use one of these features:

1. **First-run setup (`Start-LexiLens.bat` / `ui/launcher_ui.ps1`):** Downloads official PSF-signed Python 3.12.8 (`python.org`), `get-pip.py` (`bootstrap.pypa.io`), pure-Python packages (PyPI), and offline dictionary data (`jamdict-data`).
2. **Updates (`Update` button / `Update-LexiLens.bat`):** Queries `api.github.com` and downloads the selected release archive from GitHub.
3. **Translation Database Sync:** Downloads a community `.sqlite` database from a Google Drive or direct URL that you trigger.
4. **Optional Live Translator Fallback (Off by default):** Only sends text to your configured endpoint (e.g., local Ollama on `127.0.0.1:11434` or DeepL) if you explicitly select a provider. API keys are masked in status responses and never written to logs or exported snapshots.
