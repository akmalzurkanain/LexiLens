"""Glossary profile management and longest-match pre-tokenization for LexiLens.

Supports switchable per-game JSON glossary profiles merged with ``general.json``,
inline term creation, and greedy longest-match span locking prior to morphological
segmentation so multi-kanji names, skills, and lore compounds stay unified.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_LANGUAGE = "ja"
_PROFILE_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


@dataclass(frozen=True)
class GlossaryEntry:
    """Single custom terminology entry in a LexiLens glossary profile."""

    surface: str
    reading: str
    romaji: str
    meaning: str
    pos: str = "glossary"
    notes: str = ""
    source_profile: str = "general"
    lang: str = DEFAULT_LANGUAGE

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PreTokenSegment:
    """Segment emitted by greedy longest-match pre-tokenization."""

    text: str
    is_glossary: bool
    entry: Optional[GlossaryEntry] = None


class GlossaryManager:
    """Manages per-game JSON glossary files and longest-match pre-tokenization."""

    def __init__(
        self,
        glossaries_dir: Path | str = "glossaries",
        default_language: str = DEFAULT_LANGUAGE,
    ) -> None:
        self.glossaries_dir = Path(glossaries_dir)
        self.default_language = default_language
        self._lock = threading.RLock()
        self._version: int = 0
        self.glossaries_dir.mkdir(parents=True, exist_ok=True)
        self._ensure_general_profile()

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    def _ensure_general_profile(self) -> None:
        general_path = self.glossaries_dir / "general.json"
        if not general_path.exists():
            default_payload = {
                "profile_name": "general",
                "display_name": "General Gaming (Default)",
                "language": self.default_language,
                "description": "Default shared Japanese gaming and media terminology.",
                "terms": {},
            }
            self._write_json(general_path, default_payload)

    @staticmethod
    def sanitize_profile_name(profile_name: str) -> str:
        """Validate and normalize a profile slug for safe JSON filename storage."""
        cleaned = profile_name.strip().lower().replace(" ", "_")
        cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", cleaned)
        if not cleaned or not _PROFILE_NAME_RE.match(cleaned):
            raise ValueError(
                "Profile name must contain 1-64 alphanumeric, underscore, or hyphen characters."
            )
        return cleaned

    def _profile_path(self, profile_name: str) -> Path:
        safe_name = self.sanitize_profile_name(profile_name)
        return self.glossaries_dir / f"{safe_name}.json"

    @staticmethod
    def _read_json(path: Path) -> Dict[str, Any]:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    @staticmethod
    def _write_json(path: Path, data: Dict[str, Any]) -> None:
        tmp_path = path.with_suffix(".json.tmp")
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        tmp_path.replace(path)

    def list_profiles(self) -> List[Dict[str, Any]]:
        """List all available glossary profiles, keeping ``general`` first."""
        with self._lock:
            self._ensure_general_profile()
            profiles: List[Dict[str, Any]] = []
            for json_path in sorted(self.glossaries_dir.glob("*.json")):
                try:
                    data = self._read_json(json_path)
                except (OSError, json.JSONDecodeError):
                    continue
                name = data.get("profile_name") or json_path.stem
                terms = data.get("terms") or {}
                profiles.append(
                    {
                        "profile_name": name,
                        "display_name": data.get("display_name") or name,
                        "language": data.get("language") or self.default_language,
                        "description": data.get("description") or "",
                        "term_count": len(terms),
                    }
                )
            profiles.sort(key=lambda item: (0 if item["profile_name"] == "general" else 1, item["profile_name"]))
            return profiles

    def get_profile(self, profile_name: str) -> Dict[str, Any]:
        """Return full JSON metadata and terms for a single glossary profile."""
        with self._lock:
            path = self._profile_path(profile_name)
            if not path.exists():
                raise FileNotFoundError(f"Glossary profile '{profile_name}' does not exist.")
            data = self._read_json(path)
            data.setdefault("profile_name", path.stem)
            data.setdefault("display_name", data["profile_name"])
            data.setdefault("language", self.default_language)
            data.setdefault("description", "")
            data.setdefault("terms", {})
            return data

    def create_profile(
        self,
        profile_name: str,
        display_name: str = "",
        description: str = "",
        language: str = DEFAULT_LANGUAGE,
    ) -> Dict[str, Any]:
        """Create a new per-game glossary JSON profile."""
        if language != self.default_language:
            raise ValueError(
                f"LexiLens v1 is scoped to Japanese ('{self.default_language}'); got '{language}'."
            )
        with self._lock:
            safe_name = self.sanitize_profile_name(profile_name)
            path = self._profile_path(safe_name)
            if path.exists():
                raise FileExistsError(f"Glossary profile '{safe_name}' already exists.")
            payload = {
                "profile_name": safe_name,
                "display_name": display_name.strip() or safe_name.replace("_", " ").title(),
                "language": self.default_language,
                "description": description.strip(),
                "terms": {},
            }
            self._write_json(path, payload)
            self._version += 1
            return payload

    def get_merged_terms(self, profile_name: str = "general") -> Dict[str, GlossaryEntry]:
        """Load ``general.json`` merged with ``profile_name`` (active overrides general)."""
        with self._lock:
            self._ensure_general_profile()
            merged: Dict[str, GlossaryEntry] = {}

            def _load_into_merged(name: str) -> None:
                data = self.get_profile(name)
                lang = data.get("language", self.default_language)
                for surface, meta in (data.get("terms") or {}).items():
                    if not surface:
                        continue
                    merged[surface] = GlossaryEntry(
                        surface=surface,
                        reading=str(meta.get("reading", "")),
                        romaji=str(meta.get("romaji", "")),
                        meaning=str(meta.get("meaning", "")),
                        pos=str(meta.get("pos", "glossary")) or "glossary",
                        notes=str(meta.get("notes", "")),
                        source_profile=data.get("profile_name", name),
                        lang=lang,
                    )

            _load_into_merged("general")
            safe_active = self.sanitize_profile_name(profile_name or "general")
            if safe_active != "general":
                _load_into_merged(safe_active)
            return merged

    def add_term(
        self,
        profile_name: str,
        surface: str,
        reading: str,
        meaning: str,
        romaji: str = "",
        pos: str = "glossary",
        notes: str = "",
    ) -> GlossaryEntry:
        """Create or update a glossary term inside the specified profile."""
        surface_clean = surface.strip()
        if not surface_clean:
            raise ValueError("Surface form cannot be empty.")
        meaning_clean = meaning.strip()
        if not meaning_clean:
            raise ValueError("Meaning cannot be empty.")

        with self._lock:
            safe_name = self.sanitize_profile_name(profile_name or "general")
            path = self._profile_path(safe_name)
            if not path.exists():
                self.create_profile(safe_name)
            data = self._read_json(path)
            terms = data.setdefault("terms", {})
            terms[surface_clean] = {
                "reading": reading.strip() or surface_clean,
                "romaji": romaji.strip(),
                "meaning": meaning_clean,
                "pos": pos.strip() or "glossary",
                "notes": notes.strip(),
            }
            self._write_json(path, data)
            self._version += 1
            return GlossaryEntry(
                surface=surface_clean,
                reading=terms[surface_clean]["reading"],
                romaji=terms[surface_clean]["romaji"],
                meaning=terms[surface_clean]["meaning"],
                pos=terms[surface_clean]["pos"],
                notes=terms[surface_clean]["notes"],
                source_profile=safe_name,
                lang=data.get("language", self.default_language),
            )

    def delete_term(self, profile_name: str, surface: str) -> bool:
        """Delete a glossary term from the specified profile. Returns True if removed."""
        with self._lock:
            path = self._profile_path(profile_name)
            if not path.exists():
                return False
            data = self._read_json(path)
            terms = data.get("terms") or {}
            if surface not in terms:
                return False
            del terms[surface]
            data["terms"] = terms
            self._write_json(path, data)
            self._version += 1
            return True

    def pre_tokenize(self, text: str, profile_name: str = "general") -> List[PreTokenSegment]:
        """Split ``text`` via greedy longest-match against active profile + general.json."""
        if not text:
            return []

        merged = self.get_merged_terms(profile_name)
        if not merged:
            return [PreTokenSegment(text=text, is_glossary=False, entry=None)]

        # Index terms by first character and sort each bucket longest-first.
        by_first_char: Dict[str, List[str]] = {}
        for key in sorted(merged.keys(), key=lambda s: (-len(s), s)):
            by_first_char.setdefault(key[0], []).append(key)

        segments: List[PreTokenSegment] = []
        plain_buffer: List[str] = []
        idx = 0
        text_len = len(text)

        while idx < text_len:
            candidates = by_first_char.get(text[idx])
            matched_term: Optional[str] = None
            if candidates:
                for term in candidates:
                    if text.startswith(term, idx):
                        matched_term = term
                        break

            if matched_term is not None:
                if plain_buffer:
                    segments.append(
                        PreTokenSegment(text="".join(plain_buffer), is_glossary=False, entry=None)
                    )
                    plain_buffer.clear()
                segments.append(
                    PreTokenSegment(
                        text=matched_term,
                        is_glossary=True,
                        entry=merged[matched_term],
                    )
                )
                idx += len(matched_term)
            else:
                plain_buffer.append(text[idx])
                idx += 1

        if plain_buffer:
            segments.append(
                PreTokenSegment(text="".join(plain_buffer), is_glossary=False, entry=None)
            )

        return segments
