"""Scalable Japanese OCR engine and full-screen multi-region scene text detector for LexiLens.

Scoped strictly to Japanese (``ja``) for v1 behind ``BaseOCREngine`` and
``OCREngineRegistry`` so additional languages can be registered cleanly later.

Supports both:
- Cropped dialogue box recognition (``manga-ocr`` primary + ``pytesseract`` Japanese fallback)
- Full-screen multi-region HUD/quest/dialogue detection via ``RapidOCR`` DBNet +
  per-region Japanese OCR so an entire Monitor 1 game screen can be captured and
  translated at once.
"""

from __future__ import annotations

import io
import json
import os
import re
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps, PngImagePlugin

DEFAULT_LANGUAGE = "ja"
SUPPORTED_LANGUAGES: Tuple[str, ...] = ("ja",)

_JP_CHAR_RE = re.compile(r"[\u3040-\u309F\u30A0-\u30FF\u4E00-\u9FFF]")


def compute_dhash(image: Image.Image, hash_size: int = 8) -> int:
    """Compute a 64-bit perceptual difference hash for Auto-Watch frame diffing."""
    gray = image.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    pixels = list(gray.get_flattened_data() if hasattr(gray, "get_flattened_data") else gray.getdata())
    diff_bits = 0
    bit_index = 0
    stride = hash_size + 1
    for row in range(hash_size):
        row_offset = row * stride
        for col in range(hash_size):
            if pixels[row_offset + col] > pixels[row_offset + col + 1]:
                diff_bits |= 1 << bit_index
            bit_index += 1
    return diff_bits


def hamming_distance(hash_a: int, hash_b: int) -> int:
    """Return bit difference count between two perceptual dhashes."""
    return (hash_a ^ hash_b).bit_count()


def _find_japanese_font(size: int = 24) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    candidate_paths = [
        "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf",
        "C:/Windows/Fonts/meiryo.ttc",
        "C:/Windows/Fonts/msgothic.ttc",
        "C:/Windows/Fonts/YuGothR.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidate_paths:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def generate_sample_dialogue_image(
    text: str,
    style: str = "jrpg",
    speaker: str = "",
) -> Tuple[Image.Image, bytes]:
    """Render a realistic Japanese game dialogue crop with embedded OCR metadata."""
    width, height = 920, 230
    palettes = {
        "jrpg": ((15, 19, 32), (56, 189, 248), (244, 63, 94)),
        "visual_novel": ((20, 16, 30), (192, 132, 252), (248, 250, 252)),
        "action_rpg": ((18, 16, 14), (251, 191, 36), (226, 232, 240)),
    }
    bg_color, accent_color, text_color = palettes.get(style, palettes["jrpg"])

    img = Image.new("RGB", (width, height), color=bg_color)
    draw = ImageDraw.Draw(img)

    draw.rectangle([10, 10, width - 10, height - 10], outline=accent_color, width=3)
    draw.rectangle([18, 18, width - 18, height - 18], outline=(51, 65, 85), width=1)

    badge_font = _find_japanese_font(size=18)
    main_font = _find_japanese_font(size=28)

    header_label = speaker or f"MONITOR 1 CAPTURE // {style.upper()}"
    draw.rectangle([30, 24, 340, 56], fill=accent_color)
    draw.text((42, 29), header_label, fill=(10, 15, 25), font=badge_font)

    max_chars_per_line = 26
    lines = [text[i : i + max_chars_per_line] for i in range(0, len(text), max_chars_per_line)] or [text]
    y_cursor = 82
    for line in lines[:3]:
        draw.text((40, y_cursor), line, fill=text_color, font=main_font)
        y_cursor += 44

    png_info = PngImagePlugin.PngInfo()
    png_info.add_text("lexilens_text", text)
    png_info.add_text("lexilens_lang", DEFAULT_LANGUAGE)
    buf = io.BytesIO()
    img.save(buf, format="PNG", pnginfo=png_info)
    png_bytes = buf.getvalue()
    loaded = Image.open(io.BytesIO(png_bytes))
    return loaded, png_bytes


def generate_sample_fullscreen_hud_image() -> Tuple[Image.Image, bytes]:
    """Render a crisp 1280x720 open-world RPG HUD screenshot for real OCR verification."""
    img = Image.new("RGB", (1280, 720), (32, 42, 54))
    draw = ImageDraw.Draw(img)
    font = _find_japanese_font(size=22)

    draw.rectangle([24, 150, 440, 265], fill=(16, 20, 28), outline=(56, 189, 248), width=2)
    draw.text((40, 165), "はじめての芽吹の谷", fill=(255, 220, 120), font=font)
    draw.text((40, 208), "ピーチィ1体とスターリンクする", fill=(245, 245, 245), font=font)

    draw.rectangle([1040, 108, 1240, 156], fill=(16, 20, 28), outline=(148, 163, 184), width=1)
    draw.text((1065, 119), "編成", fill=(245, 245, 245), font=font)

    draw.rectangle([975, 515, 1245, 625], fill=(16, 20, 28), outline=(148, 163, 184), width=1)
    draw.text((996, 532), "キボに乗る", fill=(245, 245, 245), font=font)
    draw.text((996, 575), "キボを呼び戻す", fill=(245, 245, 245), font=font)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png_bytes = buf.getvalue()
    loaded = Image.open(io.BytesIO(png_bytes))
    return loaded, png_bytes


def _classify_screen_zone(cx: float, cy: float) -> str:
    if cy < 0.45 and cx < 0.42:
        return "Top-Left HUD / Quest"
    if cy < 0.45 and cx > 0.58:
        return "Top-Right HUD"
    if cy > 0.65 and cx > 0.58:
        return "Bottom-Right Prompt"
    if cy > 0.65 and cx < 0.42:
        return "Bottom-Left HUD"
    if cy > 0.62:
        return "Bottom Dialogue"
    return "Screen Overlay"


class BaseOCREngine(ABC):
    """Abstract OCR interface enabling future language expansion."""

    @abstractmethod
    def get_language_code(self) -> str:
        """Return ISO language code handled by this OCR engine."""

    @abstractmethod
    def extract_text(self, image: Image.Image) -> Dict[str, Any]:
        """Extract text and diagnostic metadata from a PIL image."""

    @abstractmethod
    def extract_regions(self, image: Image.Image, include_ascii: bool = False) -> Dict[str, Any]:
        """Detect all text boxes on a full screen and extract per-region text."""

    @abstractmethod
    def get_engine_status(self) -> Dict[str, Any]:
        """Return availability and configuration status for diagnostics."""


class JapaneseMangaOCREngine(BaseOCREngine):
    """Japanese OCR engine combining RapidOCR scene detection with manga-ocr / Tesseract."""

    def __init__(self, lazy_load: bool = True) -> None:
        self._lock = threading.Lock()
        self._model: Any = None
        self._load_error: Optional[str] = None
        self._load_attempted = False
        self._rapid_detector: Any = None
        self._rapid_attempted = False
        if not lazy_load:
            self._ensure_model()
            self._ensure_rapid_detector()

    def get_language_code(self) -> str:
        return DEFAULT_LANGUAGE

    def _ensure_model(self) -> Optional[Any]:
        if self._load_attempted:
            return self._model
        with self._lock:
            if self._load_attempted:
                return self._model
            self._load_attempted = True
            try:
                disabled = (
                    os.environ.get("LEXILENS_DISABLE_MANGA_OCR")
                    or os.environ.get("YOMILENS_DISABLE_MANGA_OCR")
                    or ""
                ).lower() in {"1", "true", "yes"}
                if disabled:
                    self._load_error = "manga-ocr disabled via environment flag"
                    return None
                from manga_ocr import MangaOcr  # type: ignore

                self._model = MangaOcr()
            except Exception as exc:
                self._load_error = str(exc)
                self._model = None
            return self._model

    def _ensure_rapid_detector(self) -> Optional[Any]:
        if self._rapid_attempted:
            return self._rapid_detector
        with self._lock:
            if self._rapid_attempted:
                return self._rapid_detector
            self._rapid_attempted = True
            try:
                from rapidocr_onnxruntime import RapidOCR  # type: ignore

                self._rapid_detector = RapidOCR(
                    det_db_thresh=0.18,
                    det_db_box_thresh=0.22,
                    det_db_unclip_ratio=1.9,
                )
            except Exception:
                self._rapid_detector = None
            return self._rapid_detector

    @staticmethod
    def preprocess_image(image: Image.Image) -> Tuple[Image.Image, Dict[str, Any]]:
        """Normalize alpha channels, pad tight crops, and inspect orientation."""
        embedded_text = ""
        embedded_regions_raw = ""
        if hasattr(image, "info") and isinstance(image.info, dict):
            embedded_text = str(
                image.info.get("lexilens_text") or image.info.get("yomilens_text") or ""
            ).strip()
            embedded_regions_raw = str(image.info.get("lexilens_regions_json") or "").strip()

        orig_width, orig_height = image.size
        orientation = "vertical" if orig_height > orig_width * 1.4 else "horizontal"

        if image.mode in ("RGBA", "LA", "P"):
            rgba = image.convert("RGBA")
            background = Image.new("RGB", rgba.size, (18, 22, 32))
            background.paste(rgba, mask=rgba.split()[3])
            rgb = background
        else:
            rgb = image.convert("RGB")

        padded = ImageOps.expand(rgb, border=12, fill=(18, 22, 32))
        meta = {
            "original_size": [orig_width, orig_height],
            "padded_size": list(padded.size),
            "orientation": orientation,
            "embedded_text": embedded_text,
            "embedded_regions_raw": embedded_regions_raw,
        }
        return padded, meta

    @staticmethod
    def _recognize_crop_tesseract(crop_bgr: np.ndarray) -> str:
        try:
            import pytesseract  # type: ignore

            big = cv2.resize(crop_bgr, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
            gray = cv2.cvtColor(big, cv2.COLOR_BGR2GRAY)
            inv = 255 - gray
            txt_inv = pytesseract.image_to_string(inv, lang="jpn", config="--psm 7").strip()
            txt_inv = re.sub(r"\s+", "", txt_inv)
            if _JP_CHAR_RE.search(txt_inv):
                return txt_inv

            txt_norm = pytesseract.image_to_string(gray, lang="jpn", config="--psm 7").strip()
            txt_norm = re.sub(r"\s+", "", txt_norm)
            return txt_norm or txt_inv
        except Exception:
            return ""

    def _recognize_crop(self, crop_bgr: np.ndarray, rapid_fallback: str = "") -> Tuple[str, str]:
        model = self._ensure_model()
        if model is not None:
            try:
                pil_crop = Image.fromarray(cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB))
                txt = str(model(pil_crop)).strip()
                if txt:
                    return txt, "manga-ocr"
            except Exception:
                pass

        tess_txt = self._recognize_crop_tesseract(crop_bgr)
        if tess_txt and _JP_CHAR_RE.search(tess_txt):
            return tess_txt, "rapidocr+tesseract"
        if rapid_fallback and _JP_CHAR_RE.search(rapid_fallback):
            return rapid_fallback, "rapidocr"
        return tess_txt or rapid_fallback, "rapidocr+tesseract"

    def extract_regions(
        self,
        image: Image.Image,
        include_ascii: bool = False,
    ) -> Dict[str, Any]:
        """Detect all Japanese text boxes across a full screen or image."""
        start = time.perf_counter()
        preprocessed, meta = self.preprocess_image(image)
        orig_w, orig_h = meta["original_size"]
        dhash = compute_dhash(preprocessed)

        if meta["embedded_regions_raw"]:
            try:
                regions = json.loads(meta["embedded_regions_raw"])
                combined = "\n".join(r["text"] for r in regions if r.get("text"))
                elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
                return {
                    "language": DEFAULT_LANGUAGE,
                    "text": combined,
                    "regions": regions,
                    "region_count": len(regions),
                    "orientation": meta["orientation"],
                    "engine": "simulator-metadata",
                    "processing_ms": elapsed_ms,
                    "dhash": hex(dhash),
                    "warning": None,
                }
            except json.JSONDecodeError:
                pass

        if meta["embedded_text"]:
            elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
            regions = [
                {
                    "id": 0,
                    "text": meta["embedded_text"],
                    "zone": "Dialogue Box",
                    "box": [0, 0, orig_w, orig_h],
                    "norm_box": {"x": 0.04, "y": 0.1, "w": 0.92, "h": 0.8},
                }
            ]
            return {
                "language": DEFAULT_LANGUAGE,
                "text": meta["embedded_text"],
                "regions": regions,
                "region_count": 1,
                "orientation": meta["orientation"],
                "engine": "simulator-metadata",
                "processing_ms": elapsed_ms,
                "dhash": hex(dhash),
                "warning": None,
            }

        rgb = image.convert("RGB")
        bgr = cv2.cvtColor(np.array(rgb), cv2.COLOR_RGB2BGR)
        scale = 2.0 if orig_w < 1200 else 1.0
        detect_img = (
            cv2.resize(bgr, (int(orig_w * scale), int(orig_h * scale)), interpolation=cv2.INTER_CUBIC)
            if scale > 1.0
            else bgr
        )

        detector = self._ensure_rapid_detector()
        regions: List[Dict[str, Any]] = []
        engine_used = "rapidocr+tesseract"

        if detector is not None:
            raw_results, _ = detector(detect_img)
            for box, raw_text, _score in raw_results or []:
                xs = [float(p[0]) / scale for p in box]
                ys = [float(p[1]) / scale for p in box]
                x1 = max(0, int(min(xs)))
                y1 = max(0, int(min(ys)))
                x2 = min(orig_w, int(max(xs)))
                y2 = min(orig_h, int(max(ys)))
                bw = max(1, x2 - x1)
                bh = max(1, y2 - y1)

                cx1 = max(0, int((min(xs) - 8) * scale))
                cy1 = max(0, int((min(ys) - 6) * scale))
                cx2 = min(detect_img.shape[1], int((max(xs) + 8) * scale))
                cy2 = min(detect_img.shape[0], int((max(ys) + 6) * scale))
                crop = detect_img[cy1:cy2, cx1:cx2]
                if crop.size == 0:
                    continue

                recognized, crop_engine = self._recognize_crop(crop, rapid_fallback=str(raw_text))
                engine_used = crop_engine
                recognized = recognized.strip()
                if not recognized:
                    continue
                if not include_ascii and not _JP_CHAR_RE.search(recognized):
                    continue

                cx = (x1 + bw / 2.0) / max(1, orig_w)
                cy = (y1 + bh / 2.0) / max(1, orig_h)
                regions.append(
                    {
                        "id": len(regions),
                        "text": recognized,
                        "zone": _classify_screen_zone(cx, cy),
                        "box": [x1, y1, bw, bh],
                        "norm_box": {
                            "x": round(x1 / max(1, orig_w), 4),
                            "y": round(y1 / max(1, orig_h), 4),
                            "w": round(bw / max(1, orig_w), 4),
                            "h": round(bh / max(1, orig_h), 4),
                        },
                    }
                )

        # Fallback to single whole-image pass if detector found no boxes
        if not regions:
            fallback_text, fallback_engine = self._recognize_crop(detect_img)
            if fallback_text and (include_ascii or _JP_CHAR_RE.search(fallback_text)):
                engine_used = fallback_engine
                regions.append(
                    {
                        "id": 0,
                        "text": fallback_text,
                        "zone": "Screen Text",
                        "box": [0, 0, orig_w, orig_h],
                        "norm_box": {"x": 0.05, "y": 0.05, "w": 0.9, "h": 0.9},
                    }
                )

        regions.sort(key=lambda r: (r["box"][1] // 24, r["box"][0]))
        for idx, r in enumerate(regions):
            r["id"] = idx

        combined_text = "\n".join(r["text"] for r in regions)
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
        warning = None
        if not regions:
            warning = (
                "No Japanese text detected automatically. "
                "You can type or edit Japanese text directly above."
            )

        return {
            "language": DEFAULT_LANGUAGE,
            "text": combined_text,
            "regions": regions,
            "region_count": len(regions),
            "orientation": meta["orientation"],
            "engine": engine_used,
            "processing_ms": elapsed_ms,
            "dhash": hex(dhash),
            "warning": warning,
        }

    def extract_text(self, image: Image.Image) -> Dict[str, Any]:
        """Extract Japanese text (single box or multi-region screen)."""
        return self.extract_regions(image, include_ascii=False)

    def get_engine_status(self) -> Dict[str, Any]:
        return {
            "language": DEFAULT_LANGUAGE,
            "engine": "rapidocr+manga-ocr/tesseract",
            "model_loaded": self._model is not None,
            "load_attempted": self._load_attempted,
            "load_error": self._load_error,
            "scene_detector_ready": self._rapid_detector is not None or not self._rapid_attempted,
        }


class OCREngineRegistry:
    """Factory registry for OCR engines (scoped to 'ja' in v1)."""

    _factories: Dict[str, Callable[..., BaseOCREngine]] = {
        "ja": JapaneseMangaOCREngine,
    }

    @classmethod
    def get_engine(cls, lang_code: str = DEFAULT_LANGUAGE, **kwargs: Any) -> BaseOCREngine:
        normalized = (lang_code or DEFAULT_LANGUAGE).strip().lower()
        if normalized not in SUPPORTED_LANGUAGES or normalized not in cls._factories:
            raise ValueError(
                f"OCR language '{lang_code}' is not enabled in LexiLens v1 (only 'ja' supported)."
            )
        return cls._factories[normalized](**kwargs)
