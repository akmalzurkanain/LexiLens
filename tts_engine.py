"""Scalable Japanese TTS audio pronunciation engine for LexiLens.

Scoped strictly to Japanese (``ja``) for v1 behind ``BaseTTSEngine`` and
``TTSEngineRegistry``. Synthesizes audio via ``edge-tts`` (cached locally
for offline replay) with offline ``pyttsx3`` and silent WAV fallbacks.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import math
import struct
import threading
import wave
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

DEFAULT_LANGUAGE = "ja"
SUPPORTED_LANGUAGES: Tuple[str, ...] = ("ja",)
DEFAULT_JP_VOICE = "ja-JP-NanamiNeural"


class BaseTTSEngine(ABC):
    """Abstract interface for language-specific TTS synthesis."""

    @abstractmethod
    def get_language_code(self) -> str:
        """Return ISO language code handled by this TTS engine."""

    @abstractmethod
    def synthesize(self, text: str) -> Tuple[bytes, str, str]:
        """Return ``(audio_bytes, media_type, engine_used)`` for ``text``."""


class JapaneseTTSEngine(BaseTTSEngine):
    """Japanese TTS engine using edge-tts primary + pyttsx3 offline fallback."""

    def __init__(
        self,
        cache_dir: Path | str = "data/tts_cache",
        voice: str = DEFAULT_JP_VOICE,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.voice = voice
        self._lock = threading.Lock()

    def get_language_code(self) -> str:
        return DEFAULT_LANGUAGE

    def cache_key(self, text: str) -> str:
        digest = hashlib.sha256(f"{DEFAULT_LANGUAGE}:{self.voice}:{text}".encode("utf-8")).hexdigest()
        return digest[:24]

    async def _synthesize_edge_tts(self, text: str, target_path: Path) -> bool:
        try:
            import edge_tts  # type: ignore

            communicate = edge_tts.Communicate(text=text, voice=self.voice)
            await communicate.save(str(target_path))
            return target_path.exists() and target_path.stat().st_size > 0
        except Exception:
            if target_path.exists():
                target_path.unlink(missing_ok=True)
            return False

    def _synthesize_pyttsx3(self, text: str, target_path: Path) -> bool:
        try:
            import pyttsx3  # type: ignore

            with self._lock:
                engine = pyttsx3.init()
                for v in engine.getProperty("voices") or []:
                    v_id = str(getattr(v, "id", "")).lower()
                    v_name = str(getattr(v, "name", "")).lower()
                    if "ja" in v_id or "japan" in v_name or "haruka" in v_name or "ayumi" in v_name:
                        engine.setProperty("voice", v.id)
                        break
                engine.save_to_file(text, str(target_path))
                engine.runAndWait()
                engine.stop()
            return target_path.exists() and target_path.stat().st_size > 100
        except Exception:
            if target_path.exists():
                target_path.unlink(missing_ok=True)
            return False

    @staticmethod
    def _fallback_chime_wav() -> bytes:
        """Generate a subtle soft chime WAV when neither network nor OS TTS is available."""
        sample_rate = 16000
        duration_sec = 0.18
        num_samples = int(sample_rate * duration_sec)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            frames = bytearray()
            for i in range(num_samples):
                envelope = math.sin(math.pi * (i / num_samples))
                sample = int(2800 * envelope * math.sin(2 * math.pi * 523.25 * (i / sample_rate)))
                frames.extend(struct.pack("<h", sample))
            wav_file.writeframes(bytes(frames))
        return buf.getvalue()

    def synthesize(self, text: str) -> Tuple[bytes, str, str]:
        """Synthesize Japanese speech with persistent SHA-256 disk caching."""
        cleaned = (text or "").strip()
        if not cleaned:
            raise ValueError("Cannot synthesize TTS for empty text.")

        key = self.cache_key(cleaned)
        mp3_path = self.cache_dir / f"{key}.mp3"
        wav_path = self.cache_dir / f"{key}.wav"

        if mp3_path.exists() and mp3_path.stat().st_size > 0:
            return mp3_path.read_bytes(), "audio/mpeg", "edge-tts-cache"
        if wav_path.exists() and wav_path.stat().st_size > 100:
            return wav_path.read_bytes(), "audio/wav", "pyttsx3-cache"

        # 1. Try edge-tts (works in background/async thread cleanly)
        try:
            loop = asyncio.new_event_loop()
            try:
                ok = loop.run_until_complete(
                    asyncio.wait_for(self._synthesize_edge_tts(cleaned, mp3_path), timeout=6.0)
                )
            finally:
                loop.close()
            if ok:
                return mp3_path.read_bytes(), "audio/mpeg", "edge-tts"
        except Exception:
            pass

        # 2. Offline local OS TTS fallback via pyttsx3
        if self._synthesize_pyttsx3(cleaned, wav_path):
            return wav_path.read_bytes(), "audio/wav", "pyttsx3"

        # 3. Deterministic audio fallback for headless driverless environments
        return self._fallback_chime_wav(), "audio/wav", "offline-fallback"


class TTSEngineRegistry:
    """Factory registry for TTS engines (scoped to 'ja' in v1)."""

    _factories: Dict[str, Callable[..., BaseTTSEngine]] = {
        "ja": JapaneseTTSEngine,
    }

    @classmethod
    def get_engine(cls, lang_code: str = DEFAULT_LANGUAGE, **kwargs: Any) -> BaseTTSEngine:
        normalized = (lang_code or DEFAULT_LANGUAGE).strip().lower()
        if normalized not in SUPPORTED_LANGUAGES or normalized not in cls._factories:
            raise ValueError(
                f"TTS language '{lang_code}' is not enabled in LexiLens v1 (only 'ja' supported)."
            )
        return cls._factories[normalized](**kwargs)
