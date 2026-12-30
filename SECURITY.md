# Security Policy

## Anti-Cheat & Game ToS Boundary

LexiLens is strictly an **external optical & display tool**:
- Reads pixels from the screen / target window via standard OS capture APIs (`mss` / `Windows.Graphics.Capture`).
- Draws translated labels in a separate, transparent, click-through, always-on-top Win32 window (`WDA_EXCLUDEFROMCAPTURE`).
- **Never** attaches a debugger to game processes, reads or writes game memory, injects DirectX/Vulkan DLLs, hooks game APIs, or modifies game files.

## Windows 11 Smart App Control Design

LexiLens `v1.4.5` is engineered to run cleanly with **Windows 11 Smart App Control enabled**:
- Downloads and runs only the **official PSF-signed Python 3.12.8 embeddable runtime**.
- Uses **pure-Python dependencies** (strips unsigned `.pyd` / `.dll` files from `site-packages` during setup) and **Microsoft-signed OS components** (`Windows.Media.Ocr`, `user32.dll`, `gdi32.dll`, `kernel32.dll`, `psapi.dll`, PowerShell WPF, Microsoft Edge `--app` window).
- Runs its web server on **loopback only (`127.0.0.1`)**.
- Note: The optional `Build-Windows-Exe.bat` PyInstaller build creates an unsigned executable, which may be blocked unless code-signed locally if Smart App Control is enforced.

## In-Place Updater & Database Sync Safety

- **`app_updater.py`:** Enforces a strict allowlist (`*.py`, `*.bat`, `*.ps1`, `ui/`, `tests/`, and top-level docs/config files), rejects path traversal (`..`, drive letters, backslashes, null bytes), enforces a **25 MB** archive cap, and never overwrites `data/`, `glossaries/`, `logs/`, `.tools/`, or `.venv/`.
- **`translation_db.py`:** Rejects non-HTTP(S) URLs, validates downloaded files, reads untrusted SQLite files in read-only mode, and extracts only sanitized tables/rows into a clean local database.

## Supported Versions

Only the latest release receives security and privacy fixes:

| Version | Supported |
| --- | --- |
| `1.4.x` (latest: `1.4.5`) | Yes |
| `< 1.4.0` | No — please upgrade via `Update-LexiLens.bat` |

## Reporting a Vulnerability or Privacy Leak

If you discover a security bug or a case where exported snapshots/recordings leak sensitive identifiers (such as UIDs, UUIDs, player names, API keys, or local paths):

1. **Please do not post unredacted logs, screenshots, or personal identifiers in a public issue.**
2. Use GitHub's private **Security Advisories** tab on [`akmalzurkanain/LexiLens`](https://github.com/akmalzurkanain/LexiLens/security/advisories) (or open a minimal text-only issue asking for a private way to share reproduction details if advisories are unavailable).
3. Include your LexiLens version, Windows version, and a synthetic example string (not your real UID/UUID or username) showing what slipped through.
