"""Vocabulary Bank persistence, SM-2 Spaced Repetition Quiz, and Anki CSV Exporter.

Stores saved Japanese words and contextual sentences in ``data/saved_vocab.csv``
with per-game profile tags, SM-2 scheduling metadata, and one-click Anki CSV export.
"""

from __future__ import annotations

import csv
import io
import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

VOCAB_FIELDS = [
    "id",
    "surface",
    "base_form",
    "reading",
    "romaji",
    "meaning",
    "pos",
    "source_sentence",
    "game_profile",
    "language",
    "added_at",
    "repetitions",
    "interval",
    "ease_factor",
    "next_review",
    "last_reviewed",
]

DEFAULT_LANGUAGE = "ja"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _parse_iso(value: str) -> datetime:
    if not value:
        return _utc_now()
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except ValueError:
        return _utc_now()


def compute_sm2(
    repetitions: int,
    interval: int,
    ease_factor: float,
    quality: int,
) -> Tuple[int, int, float]:
    """Compute next SM-2 (repetitions, interval_days, ease_factor) for rating 0..5."""
    if quality < 0 or quality > 5:
        raise ValueError("SM-2 quality rating must be between 0 and 5.")

    new_ef = ease_factor + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02))
    new_ef = max(1.3, round(new_ef, 2))

    if quality < 3:
        new_reps = 0
        new_interval = 0 if quality == 0 else 1
    else:
        if repetitions == 0:
            new_interval = 4 if quality == 5 else 1
        elif repetitions == 1:
            new_interval = 6
        else:
            new_interval = max(1, round(interval * new_ef))
        new_reps = repetitions + 1

    return new_reps, new_interval, new_ef


class QuizManager:
    """Thread-safe manager for ``saved_vocab.csv``, SM-2 quizzes, and Anki CSV exports."""

    def __init__(self, csv_path: Path | str = "data/saved_vocab.csv") -> None:
        self.csv_path = Path(csv_path)
        self.csv_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._ensure_csv()

    def _ensure_csv(self) -> None:
        if not self.csv_path.exists():
            tmp = self.csv_path.with_suffix(".csv.tmp")
            with tmp.open("w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=VOCAB_FIELDS)
                writer.writeheader()
            tmp.replace(self.csv_path)

    def _read_rows(self) -> List[Dict[str, str]]:
        self._ensure_csv()
        with self.csv_path.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            rows: List[Dict[str, str]] = []
            for raw in reader:
                row = {field: raw.get(field, "") for field in VOCAB_FIELDS}
                if row["id"]:
                    rows.append(row)
            return rows

    def _write_rows(self, rows: List[Dict[str, str]]) -> None:
        tmp = self.csv_path.with_suffix(".csv.tmp")
        with tmp.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=VOCAB_FIELDS)
            writer.writeheader()
            for row in rows:
                writer.writerow({field: row.get(field, "") for field in VOCAB_FIELDS})
        tmp.replace(self.csv_path)

    @staticmethod
    def _serialize_row(row: Dict[str, str], now: Optional[datetime] = None) -> Dict[str, Any]:
        current = now or _utc_now()
        reps = int(row.get("repetitions") or 0)
        interval = int(row.get("interval") or 0)
        ef = float(row.get("ease_factor") or 2.5)
        next_rev = _parse_iso(row.get("next_review") or "")
        is_due = next_rev <= current

        previews = {}
        for label, q in (("again", 0), ("hard", 2), ("good", 4), ("easy", 5)):
            _, next_int, _ = compute_sm2(reps, interval, ef, q)
            previews[label] = "Now" if next_int == 0 else f"{next_int}d"

        return {
            "id": row["id"],
            "surface": row["surface"],
            "base_form": row["base_form"],
            "reading": row["reading"],
            "romaji": row["romaji"],
            "meaning": row["meaning"],
            "pos": row["pos"],
            "source_sentence": row["source_sentence"],
            "game_profile": row["game_profile"] or "general",
            "language": row.get("language") or DEFAULT_LANGUAGE,
            "added_at": row["added_at"],
            "repetitions": reps,
            "interval": interval,
            "ease_factor": ef,
            "next_review": row["next_review"],
            "last_reviewed": row["last_reviewed"],
            "is_due": is_due,
            "preview_intervals": previews,
        }

    def save_word(
        self,
        surface: str,
        base_form: str,
        reading: str,
        romaji: str,
        meaning: str,
        source_sentence: str,
        game_profile: str = "general",
        pos: str = "noun",
    ) -> Dict[str, Any]:
        """Save or update a word in ``saved_vocab.csv`` with source sentence and profile."""
        surface_clean = surface.strip()
        if not surface_clean:
            raise ValueError("Word surface form cannot be empty.")

        base_clean = (base_form or surface_clean).strip()
        profile_clean = (game_profile or "general").strip() or "general"
        now_iso = _format_iso(_utc_now())

        with self._lock:
            rows = self._read_rows()
            existing_idx: Optional[int] = None
            for idx, row in enumerate(rows):
                if (
                    row["base_form"] == base_clean
                    and row["surface"] == surface_clean
                    and row["game_profile"] == profile_clean
                ):
                    existing_idx = idx
                    break

            if existing_idx is not None:
                row = rows[existing_idx]
                row["reading"] = reading.strip() or row["reading"]
                row["romaji"] = romaji.strip() or row["romaji"]
                row["meaning"] = meaning.strip() or row["meaning"]
                row["pos"] = pos.strip() or row["pos"]
                if source_sentence.strip():
                    row["source_sentence"] = source_sentence.strip()
                self._write_rows(rows)
                return self._serialize_row(row)

            new_row = {
                "id": uuid.uuid4().hex[:12],
                "surface": surface_clean,
                "base_form": base_clean,
                "reading": reading.strip() or surface_clean,
                "romaji": romaji.strip(),
                "meaning": meaning.strip() or "Definition pending",
                "pos": pos.strip() or "noun",
                "source_sentence": source_sentence.strip(),
                "game_profile": profile_clean,
                "language": DEFAULT_LANGUAGE,
                "added_at": now_iso,
                "repetitions": "0",
                "interval": "0",
                "ease_factor": "2.5",
                "next_review": now_iso,
                "last_reviewed": "",
            }
            rows.append(new_row)
            self._write_rows(rows)
            return self._serialize_row(new_row)

    def get_vocab(
        self,
        profile: Optional[str] = None,
        search: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Return saved vocabulary entries filtered by game profile and search term."""
        with self._lock:
            rows = self._read_rows()
            now = _utc_now()
            results: List[Dict[str, Any]] = []
            search_lower = (search or "").strip().lower()
            profile_filter = (profile or "").strip()

            for row in rows:
                if profile_filter and profile_filter.lower() != "all":
                    if row["game_profile"] != profile_filter:
                        continue
                if search_lower:
                    haystack = " ".join(
                        [
                            row["surface"],
                            row["base_form"],
                            row["reading"],
                            row["romaji"],
                            row["meaning"],
                            row["source_sentence"],
                        ]
                    ).lower()
                    if search_lower not in haystack:
                        continue
                results.append(self._serialize_row(row, now=now))

            results.sort(key=lambda item: item["added_at"], reverse=True)
            return results

    def delete_word(self, vocab_id: str) -> bool:
        """Delete a word from ``saved_vocab.csv`` by ID."""
        with self._lock:
            rows = self._read_rows()
            filtered = [r for r in rows if r["id"] != vocab_id]
            if len(filtered) == len(rows):
                return False
            self._write_rows(filtered)
            return True

    def get_quiz_queue(
        self,
        profile: Optional[str] = None,
        due_only: bool = False,
    ) -> List[Dict[str, Any]]:
        """Return flashcards for SRS study, prioritizing due cards and lowest ease."""
        cards = self.get_vocab(profile=profile)
        if due_only:
            cards = [c for c in cards if c["is_due"]]
        cards.sort(
            key=lambda c: (
                0 if c["is_due"] else 1,
                c["next_review"],
                c["ease_factor"],
            )
        )
        return cards

    def record_review(self, vocab_id: str, quality: int) -> Dict[str, Any]:
        """Apply SM-2 scheduling update for a flashcard review rating (0..5)."""
        with self._lock:
            rows = self._read_rows()
            now = _utc_now()
            for row in rows:
                if row["id"] == vocab_id:
                    reps = int(row.get("repetitions") or 0)
                    interval = int(row.get("interval") or 0)
                    ef = float(row.get("ease_factor") or 2.5)

                    new_reps, new_interval, new_ef = compute_sm2(reps, interval, ef, int(quality))
                    next_dt = now + timedelta(days=new_interval)

                    row["repetitions"] = str(new_reps)
                    row["interval"] = str(new_interval)
                    row["ease_factor"] = f"{new_ef:.2f}"
                    row["next_review"] = _format_iso(next_dt)
                    row["last_reviewed"] = _format_iso(now)

                    self._write_rows(rows)
                    return self._serialize_row(row, now=now)

            raise KeyError(f"Vocabulary item '{vocab_id}' not found.")

    def export_anki_csv(self, profile: Optional[str] = None) -> str:
        """Export vocabulary bank as an Anki-ready UTF-8 CSV string."""
        items = self.get_vocab(profile=profile)
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            ["Front", "Back", "Reading", "Romaji", "Meaning", "SourceSentence", "Tags"]
        )
        for item in items:
            front = item["surface"]
            if item["base_form"] and item["base_form"] != item["surface"]:
                front = f"{item['surface']} ({item['base_form']})"
            back = (
                f"<ruby>{item['surface']}<rt>{item['reading']}</rt></ruby>"
                f"<br><b>{item['meaning']}</b>"
                f"<br><i>{item['romaji']}</i>"
            )
            tags = f"lexilens lexilens::{item['game_profile']} jp"
            writer.writerow(
                [
                    front,
                    back,
                    item["reading"],
                    item["romaji"],
                    item["meaning"],
                    item["source_sentence"],
                    tags,
                ]
            )
        return output.getvalue()


_TRACKED_SKIP_POS = {"punctuation", "symbol", "other", "particle"}
MAX_TRACKED_WORDS = 5000


class WordProgressTracker:
    """Persists mastered ('Known') Japanese words and in-game word encounter counts."""

    def __init__(self, progress_path: Path | str = "data/learning_progress.json") -> None:
        self.progress_path = Path(progress_path)
        self._lock = threading.RLock()
        self._known_words: Set[str] = set()
        self._seen_counts: Dict[str, int] = {}
        self._load()

    def _load(self) -> None:
        if not self.progress_path.exists():
            return
        try:
            raw = json.loads(self.progress_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            known = raw.get("known_words") or []
            seen = raw.get("seen_counts") or {}
            with self._lock:
                self._known_words = {str(w).strip() for w in known if str(w).strip()}
                self._seen_counts = {
                    str(k).strip(): max(1, int(v))
                    for k, v in seen.items()
                    if str(k).strip()
                }
        except Exception:
            pass

    def _save_locked(self) -> None:
        try:
            self.progress_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "known_words": sorted(self._known_words),
                "seen_counts": self._seen_counts,
            }
            tmp = self.progress_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.progress_path)
        except Exception:
            pass

    @staticmethod
    def _token_key(tok: Dict[str, Any]) -> str:
        pos = str(tok.get("pos") or "").lower()
        if pos in _TRACKED_SKIP_POS:
            return ""
        base = str(tok.get("base_form") or "").strip()
        surf = str(tok.get("surface") or "").strip()
        key = base or surf
        if not key or len(key) > 32:
            return ""
        if not any("\u3040" <= ch <= "\u9fff" for ch in key):
            return ""
        return key

    def record_seen_tokens(self, tokens: List[Dict[str, Any]]) -> int:
        """Increment seen counts for unique content tokens in one line; returns count updated."""
        if not tokens:
            return 0
        keys: Set[str] = set()
        for tok in tokens:
            if not isinstance(tok, dict):
                continue
            key = self._token_key(tok)
            if key:
                keys.add(key)
        if not keys:
            return 0
        with self._lock:
            for key in keys:
                self._seen_counts[key] = self._seen_counts.get(key, 0) + 1
            if len(self._seen_counts) > MAX_TRACKED_WORDS:
                # Retain the most frequently seen words (plus any marked known)
                ordered = sorted(
                    self._seen_counts.items(),
                    key=lambda kv: (kv[0] in self._known_words, kv[1]),
                    reverse=True,
                )[:MAX_TRACKED_WORDS]
                self._seen_counts = dict(ordered)
            self._save_locked()
        return len(keys)

    def set_known(self, word: str, known: bool = True) -> Dict[str, Any]:
        clean = str(word or "").strip()
        if not clean:
            raise ValueError("Word cannot be empty.")
        with self._lock:
            if known:
                self._known_words.add(clean)
            else:
                self._known_words.discard(clean)
            self._save_locked()
        return self.get_summary()

    def get_summary(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "known_words": sorted(self._known_words),
                "known_count": len(self._known_words),
                "seen_unique_count": len(self._seen_counts),
                "seen_counts": dict(self._seen_counts),
            }
