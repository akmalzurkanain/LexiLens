"""Pure-Python stdlib in-place updater for LexiLens.

Downloads the latest GitHub release zipball for ``akmalzurkanain/LexiLens`` and
updates ONLY application code files (``*.py``, ``*.bat``, ``ui/``, ``tests/``,
and top-level docs/config files). User data in ``data/``, ``glossaries/``,
``logs/``, ``.tools/``, and ``.venv/`` is strictly preserved.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

APP_VERSION = "1.4.6"
GITHUB_REPO = "akmalzurkanain/LexiLens"
USER_AGENT = f"LexiLens/{APP_VERSION}"
MAX_UPDATE_ZIP_BYTES = 25 * 1024 * 1024  # 25 MB safety cap

PROTECTED_TOP_DIRS = frozenset(
    {"data", "glossaries", "logs", ".tools", ".venv", ".git", "__pycache__"}
)
ALLOWED_TOP_FILES = frozenset(
    {
        "README.md",
        "BRD.md",
        "LICENSE",
        "CHANGELOG.md",
        "CONTRIBUTING.md",
        "PRIVACY.md",
        "SECURITY.md",
        "requirements.txt",
        "pyproject.toml",
    }
)
ALLOWED_TOP_EXTS = frozenset({".py", ".bat", ".ps1"})
ALLOWED_SUBDIRS = frozenset({"ui", "tests"})
EXCLUDED_SEGMENTS = frozenset({"__pycache__", ".DS_Store", "Thumbs.db"})

_SEMVER_RE = re.compile(r"\d+")


def parse_semver(tag: str) -> Tuple[int, ...]:
    """Parse a release tag like ``'v1.2.6'`` or ``'1.2.6'`` into an integer tuple."""
    raw = str(tag or "").strip().lstrip("vV")
    nums = _SEMVER_RE.findall(raw)
    if not nums:
        return (0, 0, 0)
    parts = [int(n) for n in nums[:4]]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def is_newer_version(latest_tag: str, current_version: str = APP_VERSION) -> bool:
    """Return True if ``latest_tag`` is strictly newer than ``current_version``."""
    return parse_semver(latest_tag) > parse_semver(current_version)


def check_for_update(
    current_version: str = APP_VERSION,
    repo: str = GITHUB_REPO,
    timeout: float = 10.0,
) -> Dict[str, Any]:
    """Query GitHub Releases API for the latest release of ``repo``."""
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        tag_name = str(data.get("tag_name") or "").strip()
        latest_ver = tag_name.lstrip("vV") or "0.0.0"
        body = str(data.get("body") or "").strip()
        return {
            "current_version": current_version,
            "latest_version": latest_ver,
            "tag_name": tag_name,
            "update_available": is_newer_version(tag_name, current_version),
            "release_url": str(data.get("html_url") or ""),
            "zipball_url": str(data.get("zipball_url") or ""),
            "release_name": str(data.get("name") or tag_name),
            "published_at": str(data.get("published_at") or ""),
            "notes_preview": body[:600],
        }
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return {
            "current_version": current_version,
            "latest_version": current_version,
            "tag_name": "",
            "update_available": False,
            "error": str(exc),
        }


def _is_allowed_update_path(rel_parts: Tuple[str, ...]) -> bool:
    """Allowlist ONLY app code files, strictly protecting user data directories."""
    if not rel_parts:
        return False
    for part in rel_parts:
        if not part or part in (".", "..") or part in EXCLUDED_SEGMENTS:
            return False
        if ":" in part or "\\" in part or "\x00" in part:
            return False
    top = rel_parts[0]
    if top.lower() in PROTECTED_TOP_DIRS:
        return False
    if len(rel_parts) == 1:
        if top in ALLOWED_TOP_FILES:
            return True
        return Path(top).suffix.lower() in ALLOWED_TOP_EXTS
    return top in ALLOWED_SUBDIRS


def _normalize_bat_crlf(data: bytes) -> bytes:
    """Ensure Windows batch scripts always use CRLF line endings."""
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n").replace(b"\n", b"\r\n")


def apply_update_from_zip_bytes(zip_bytes: bytes, app_root: Path) -> Dict[str, Any]:
    """Extract allowlisted app code files from release zip bytes into ``app_root``.

    Preserves ``data/``, ``glossaries/``, ``logs/``, ``.tools/``, and ``.venv/``.
    """
    if not zip_bytes:
        raise ValueError("Update archive is empty.")

    root_resolved = Path(app_root).resolve()
    root_resolved.mkdir(parents=True, exist_ok=True)
    updated: List[str] = []
    skipped = 0

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        file_infos = [info for info in zf.infolist() if not info.is_dir()]
        parsed_entries: List[Tuple[zipfile.ZipInfo, Tuple[str, ...]]] = []
        for info in file_infos:
            raw_name = info.filename.replace("\\", "/").lstrip("/")
            parts = tuple(p for p in raw_name.split("/") if p)
            if not parts:
                continue
            parsed_entries.append((info, parts))

        # Auto-detect GitHub zipball single top-level wrapper folder containing main.py
        strip_prefix: Optional[str] = None
        if parsed_entries:
            first_segments = {parts[0] for _, parts in parsed_entries}
            if len(first_segments) == 1:
                candidate = next(iter(first_segments))
                has_main_inside = any(
                    len(parts) == 2 and parts[0] == candidate and parts[1] == "main.py"
                    for _, parts in parsed_entries
                )
                if has_main_inside:
                    strip_prefix = candidate

        for info, parts in parsed_entries:
            rel_parts = parts[1:] if (strip_prefix and parts[0] == strip_prefix) else parts
            if not _is_allowed_update_path(rel_parts):
                skipped += 1
                continue

            dest = (root_resolved / Path(*rel_parts)).resolve()
            try:
                dest.relative_to(root_resolved)
            except ValueError:
                skipped += 1
                continue

            content = zf.read(info)
            if dest.suffix.lower() in (".bat", ".ps1"):
                content = _normalize_bat_crlf(content)
                if dest.exists() and dest.read_bytes() == content:
                    skipped += 1
                    continue

            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = dest.with_name(f".{dest.name}.upd_tmp")
            tmp_path.write_bytes(content)
            os.replace(tmp_path, dest)
            updated.append("/".join(rel_parts))

    return {
        "ok": True,
        "updated_count": len(updated),
        "updated_files": sorted(updated),
        "skipped_count": skipped,
        "preserved": ["data/", "glossaries/", "logs/", ".tools/", ".venv/"],
    }


def download_and_apply_update(
    app_root: Path,
    current_version: str = APP_VERSION,
    repo: str = GITHUB_REPO,
    timeout: float = 30.0,
) -> Dict[str, Any]:
    """Check GitHub Releases, download the latest zipball, and update app code in place."""
    info = check_for_update(current_version=current_version, repo=repo, timeout=min(timeout, 15.0))
    if info.get("error"):
        raise ValueError(f"Could not check GitHub releases: {info['error']}")
    tag_name = str(info.get("tag_name") or "").strip()
    zip_url = str(info.get("zipball_url") or "").strip()
    candidates: List[Tuple[str, Dict[str, str]]] = []
    if tag_name:
        candidates.append(
            (
                f"https://github.com/{repo}/archive/refs/tags/{tag_name}.zip",
                {"User-Agent": USER_AGENT, "Accept": "*/*"},
            )
        )
    if zip_url:
        candidates.append(
            (
                zip_url,
                {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
            )
        )
    if not candidates:
        raise ValueError("Latest GitHub release did not include a downloadable archive URL.")

    chunks: List[bytes] = []
    total = 0
    last_exc: Optional[Exception] = None
    for cand_url, cand_headers in candidates:
        req = urllib.request.Request(cand_url, headers=cand_headers)
        cur_chunks: List[bytes] = []
        cur_total = 0
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    cur_total += len(chunk)
                    if cur_total > MAX_UPDATE_ZIP_BYTES:
                        raise ValueError("Downloaded release archive exceeds 25 MB limit.")
                    cur_chunks.append(chunk)
            chunks = cur_chunks
            total = cur_total
            last_exc = None
            break
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            continue

    if last_exc is not None or not chunks:
        raise ValueError(f"Failed to download update archive: {last_exc}") from last_exc

    applied = apply_update_from_zip_bytes(b"".join(chunks), app_root=app_root)
    return {
        **applied,
        "previous_version": current_version,
        "latest_version": info.get("latest_version", current_version),
        "tag_name": tag_name,
        "release_url": info.get("release_url", ""),
        "downloaded_bytes": total,
        "restart_required": True,
    }


def _main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="LexiLens in-place code updater")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="Check for newer release on GitHub")
    group.add_argument("--apply", action="store_true", help="Download and apply latest release")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent), help="LexiLens folder")
    args = parser.parse_args(argv)

    if args.check:
        res = check_for_update()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if not res.get("error") else 1

    if args.apply:
        try:
            root_clean = str(args.root or "").strip().strip('"').strip("'")
            res = download_and_apply_update(Path(root_clean) if root_clean else Path(__file__).resolve().parent)
            print(
                f"Updated LexiLens from v{res['previous_version']} to v{res['latest_version']} "
                f"({res['updated_count']} files updated)."
            )
            print("Preserved user folders: " + ", ".join(res["preserved"]))
            return 0
        except Exception as exc:
            print(f"[ERROR] Update failed: {exc}", file=sys.stderr)
            return 1

    res = check_for_update()
    if res.get("error"):
        print(f"[ERROR] {res['error']}", file=sys.stderr)
        return 1
    if res.get("update_available"):
        print(f"Update available: v{res['current_version']} -> v{res['latest_version']} ({res['release_url']})")
    else:
        print(f"LexiLens v{res['current_version']} is up to date.")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
