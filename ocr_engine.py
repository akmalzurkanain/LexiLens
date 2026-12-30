"""Scalable Japanese OCR engine and full-screen multi-region scene text detector for LexiLens.

Scoped strictly to Japanese (``ja``) for v1 behind ``BaseOCREngine`` and
``OCREngineRegistry``. Designed to work both:
- With full ML OCR stacks (``RapidOCR`` + ``manga-ocr`` / ``pytesseract``)
- In zero-unsigned-binary Smart App Control Windows environments via pure-Python
  PNG handling (``SimpleRGBImage``) + Microsoft's built-in ``Windows.Media.Ocr``
  WinRT OCR engine.
"""

from __future__ import annotations

import atexit
import base64
import io
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    import cv2  # type: ignore
    import numpy as np  # type: ignore
except (ImportError, OSError):
    cv2 = None  # type: ignore
    np = None  # type: ignore

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps, PngImagePlugin  # type: ignore
except (ImportError, OSError):
    Image = None  # type: ignore
    ImageDraw = None  # type: ignore
    ImageFont = None  # type: ignore
    ImageOps = None  # type: ignore
    PngImagePlugin = None  # type: ignore

from logger_utils import get_logger

DEFAULT_LANGUAGE = "ja"
SUPPORTED_LANGUAGES: Tuple[str, ...] = ("ja",)

_LOG = get_logger("ocr")
_JP_CHAR_RE = re.compile(r"[\u3040-\u309F\u30A0-\u30FF\u4E00-\u9FFF]")


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def _build_332_palette_tables() -> Tuple[bytes, bytes, bytes, bytes]:
    pal = bytearray(256 * 3)
    for idx in range(256):
        pal[idx * 3] = ((idx >> 5) & 7) * 255 // 7
        pal[idx * 3 + 1] = ((idx >> 2) & 7) * 255 // 7
        pal[idx * 3 + 2] = (idx & 3) * 255 // 3
    r_lut = bytes(((v * 7 + 127) // 255) << 5 for v in range(256))
    g_lut = bytes(((v * 7 + 127) // 255) << 2 for v in range(256))
    b_lut = bytes(((v * 3 + 127) // 255) for v in range(256))
    return bytes(pal), r_lut, g_lut, b_lut


_PLTE_332, _R332_LUT, _G332_LUT, _B332_LUT = _build_332_palette_tables()


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


class SimpleRGBImage:
    """Pure-Python RGB image container (fallback when Pillow C extensions are absent)."""

    def __init__(
        self,
        size: Tuple[int, int],
        rgb_bytes: bytes,
        info: Optional[Dict[str, str]] = None,
        raw_bytes: Optional[bytes] = None,
    ) -> None:
        self.size = (int(size[0]), int(size[1]))
        self.rgb_bytes = rgb_bytes
        self.mode = "RGB"
        self.info: Dict[str, str] = dict(info or {})
        self.raw_bytes = raw_bytes

    def copy(self) -> "SimpleRGBImage":
        return SimpleRGBImage(self.size, self.rgb_bytes, self.info, self.raw_bytes)

    def convert(self, mode: str) -> "SimpleRGBImage":
        return self

    def load(self) -> None:
        return None

    def thumbnail(self, max_size: Tuple[int, int]) -> None:
        w, h = self.size
        mw, mh = max_size
        if w <= 0 or h <= 0 or (w <= mw and h <= mh):
            return
        # Fast pure-Python stride downscale using C-level channel slicing (~100x faster than scalar loops)
        step_x = (w + mw - 1) // max(1, mw)
        step_y = (h + mh - 1) // max(1, mh)
        step = max(2, step_x, step_y)
        nw = (w + step - 1) // step
        nh = (h + step - 1) // step
        src = self.rgb_bytes
        row_bytes = w * 3
        stride3 = step * 3
        dst_row_bytes = nw * 3
        out = bytearray(dst_row_bytes * nh)
        for dy in range(nh):
            sy = dy * step
            s_start = sy * row_bytes
            s_end = s_start + row_bytes
            d_start = dy * dst_row_bytes
            d_end = d_start + dst_row_bytes
            out[d_start:d_end:3] = src[s_start:s_end:stride3]
            out[d_start + 1:d_end:3] = src[s_start + 1:s_end:stride3]
            out[d_start + 2:d_end:3] = src[s_start + 2:s_end:stride3]
        self.size = (nw, nh)
        self.rgb_bytes = bytes(out)
        self.raw_bytes = None

    def to_png_bytes(self, text_meta: Optional[Dict[str, str]] = None) -> bytes:
        w, h = self.size
        if w <= 0 or h <= 0 or not self.rgb_bytes:
            if self.raw_bytes:
                return self.raw_bytes
            return b""
        merged_meta = {**self.info, **(text_meta or {})}
        if not merged_meta:
            try:
                import mss.tools  # type: ignore

                return mss.tools.to_png(self.rgb_bytes, (w, h))
            except Exception:
                pass
        stride = w * 3
        raw_rows = bytearray()
        for y in range(h):
            raw_rows.append(0)
            start = y * stride
            raw_rows.extend(self.rgb_bytes[start : start + stride])
        ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
        chunks = [b"\x89PNG\r\n\x1a\n", _png_chunk(b"IHDR", ihdr)]
        for key, val in merged_meta.items():
            key_b = str(key).encode("latin-1", errors="ignore")[:79]
            val_b = str(val).encode("utf-8")
            chunks.append(_png_chunk(b"iTXt", key_b + b"\x00\x00\x00\x00\x00" + val_b))
        chunks.append(_png_chunk(b"IDAT", zlib.compress(bytes(raw_rows), level=6)))
        chunks.append(_png_chunk(b"IEND", b""))
        return b"".join(chunks)

    def to_compact_png_bytes(self) -> bytes:
        """Encode RGB buffer as a compact 8-bit 3-3-2 indexed (PLTE) PNG (~10-12x smaller)."""
        w, h = self.size
        if w <= 0 or h <= 0 or not self.rgb_bytes:
            if self.raw_bytes:
                return self.raw_bytes
            return b""
        n_px = w * h
        rgb = self.rgb_bytes
        if len(rgb) < n_px * 3:
            return self.to_png_bytes()
        r_m = rgb[0::3].translate(_R332_LUT)
        g_m = rgb[1::3].translate(_G332_LUT)
        b_m = rgb[2::3].translate(_B332_LUT)
        idx_bytes = (
            int.from_bytes(r_m, "big")
            | int.from_bytes(g_m, "big")
            | int.from_bytes(b_m, "big")
        ).to_bytes(n_px, "big")
        row_span = w + 1
        raw_rows = bytearray(row_span * h)
        for y in range(h):
            raw_rows[y * row_span + 1 : (y + 1) * row_span] = idx_bytes[y * w : (y + 1) * w]
        ihdr = struct.pack(">IIBBBBB", w, h, 8, 3, 0, 0, 0)
        return b"".join(
            [
                b"\x89PNG\r\n\x1a\n",
                _png_chunk(b"IHDR", ihdr),
                _png_chunk(b"PLTE", _PLTE_332),
                _png_chunk(b"IDAT", zlib.compress(bytes(raw_rows), level=6)),
                _png_chunk(b"IEND", b""),
            ]
        )

    def to_bmp_bytes(self) -> bytes:
        """Encode RGB pixel buffer as a standard bottom-up 24-bit uncompressed Windows BMP."""
        w, h = self.size
        if w <= 0 or h <= 0 or not self.rgb_bytes:
            return b""
        expected = w * h * 3
        rgb = self.rgb_bytes
        if len(rgb) < expected:
            return b""
        bgr = bytearray(rgb[:expected])
        bgr[0::3], bgr[2::3] = bgr[2::3], bgr[0::3]
        row_bytes = w * 3
        pad_len = (4 - (row_bytes % 4)) % 4
        stride = row_bytes + pad_len
        img_size = stride * h
        file_size = 54 + img_size
        header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, 54)
        # Negative height = top-down BMP so we avoid a 1080-row Python flip loop per OCR frame
        dib = struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 24, 0, img_size, 2835, 2835, 0, 0)
        out = bytearray(file_size)
        out[0:14] = header
        out[14:54] = dib
        if pad_len:
            pad = b"\x00" * pad_len
            dst = 54
            for y in range(h):
                src = y * row_bytes
                out[dst : dst + row_bytes] = bgr[src : src + row_bytes]
                out[dst + row_bytes : dst + stride] = pad
                dst += stride
        else:
            out[54:] = bgr
        return bytes(out)

    def save(self, fp: Any, format: str = "PNG", **_kwargs: Any) -> None:
        data = self.to_png_bytes()
        fp.write(data)

    @classmethod
    def from_rgb_bytes(cls, size: Tuple[int, int], rgb_bytes: bytes) -> "SimpleRGBImage":
        return cls(size=size, rgb_bytes=rgb_bytes)

    @classmethod
    def from_bytes(cls, raw_bytes: bytes) -> "SimpleRGBImage":
        if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            return cls._from_png_bytes(raw_bytes)
        # Non-PNG fallback (e.g. JPEG passed straight to WinRT BitmapDecoder)
        return cls(size=(0, 0), rgb_bytes=b"", raw_bytes=raw_bytes)

    @classmethod
    def _from_png_bytes(cls, data: bytes) -> "SimpleRGBImage":
        pos = 8
        width = height = 0
        color_type = 2
        bit_depth = 8
        idat_parts: List[bytes] = []
        plte_data = b""
        info: Dict[str, str] = {}

        while pos + 8 <= len(data):
            length = struct.unpack(">I", data[pos : pos + 4])[0]
            ctype = data[pos + 4 : pos + 8]
            chunk_data = data[pos + 8 : pos + 8 + length]
            pos += 12 + length
            if ctype == b"IHDR" and len(chunk_data) >= 13:
                width, height, bit_depth, color_type = struct.unpack(">IIBB", chunk_data[:10])
            elif ctype == b"PLTE":
                plte_data = chunk_data
            elif ctype == b"IDAT":
                idat_parts.append(chunk_data)
            elif ctype == b"tEXt" and b"\x00" in chunk_data:
                k, v = chunk_data.split(b"\x00", 1)
                info[k.decode("latin-1", errors="ignore")] = v.decode("latin-1", errors="ignore")
            elif ctype == b"iTXt" and b"\x00" in chunk_data:
                k, rest = chunk_data.split(b"\x00", 1)
                # Skip compression flag (1), method (1), language tag (null), translated keyword (null)
                parts = rest[2:].split(b"\x00", 2)
                val_b = parts[-1] if parts else rest
                info[k.decode("latin-1", errors="ignore")] = val_b.decode("utf-8", errors="ignore")
            elif ctype == b"IEND":
                break

        if (
            bit_depth != 8
            or color_type not in (2, 3, 6)
            or width <= 0
            or height <= 0
            or (color_type == 3 and len(plte_data) < 3)
        ):
            return cls(size=(width, height), rgb_bytes=b"", info=info, raw_bytes=data)

        bpp = 1 if color_type == 3 else (3 if color_type == 2 else 4)
        stride = width * bpp
        raw = zlib.decompress(b"".join(idat_parts))
        rgb_out = bytearray(width * height * 3)
        idx_out = bytearray(width * height) if color_type == 3 else bytearray()
        prev_row = bytearray(stride)
        in_pos = 0

        for y in range(height):
            if in_pos >= len(raw):
                break
            ftype = raw[in_pos]
            in_pos += 1
            row = bytearray(raw[in_pos : in_pos + stride])
            in_pos += stride
            if ftype != 0:
                for x in range(len(row)):
                    left = row[x - bpp] if x >= bpp else 0
                    up = prev_row[x]
                    up_left = prev_row[x - bpp] if x >= bpp else 0
                    if ftype == 1:
                        row[x] = (row[x] + left) & 0xFF
                    elif ftype == 2:
                        row[x] = (row[x] + up) & 0xFF
                    elif ftype == 3:
                        row[x] = (row[x] + ((left + up) >> 1)) & 0xFF
                    elif ftype == 4:
                        row[x] = (row[x] + _paeth_predictor(left, up, up_left)) & 0xFF
            prev_row = row
            if color_type == 3:
                row_off = y * width
                idx_out[row_off : row_off + width] = row
            elif bpp == 3:
                out_row_off = y * width * 3
                rgb_out[out_row_off : out_row_off + width * 3] = row
            else:
                out_row_off = y * width * 3
                for px in range(width):
                    s_off = px * 4
                    d_off = out_row_off + px * 3
                    rgb_out[d_off : d_off + 3] = row[s_off : s_off + 3]

        if color_type == 3:
            pal_padded = plte_data[:768].ljust(768, b"\x00")
            rgb_out[0::3] = idx_out.translate(pal_padded[0::3])
            rgb_out[1::3] = idx_out.translate(pal_padded[1::3])
            rgb_out[2::3] = idx_out.translate(pal_padded[2::3])

        return cls(size=(width, height), rgb_bytes=bytes(rgb_out), info=info, raw_bytes=data)


def open_image_bytes(raw_bytes: bytes) -> Any:
    """Open image bytes using Pillow when available, or SimpleRGBImage fallback."""
    if Image is not None:
        img = Image.open(io.BytesIO(raw_bytes))
        img.load()
        return img
    return SimpleRGBImage.from_bytes(raw_bytes)


def open_image_from_rgb(size: Tuple[int, int], rgb_bytes: bytes) -> Any:
    """Construct image from raw RGB pixel buffer (Pillow or pure-Python fallback)."""
    if Image is not None:
        return Image.frombytes("RGB", size, rgb_bytes)
    return SimpleRGBImage.from_rgb_bytes(size, rgb_bytes)


def encode_image_data_url(image: Any, max_size: Tuple[int, int] = (1280, 720)) -> str:
    """Encode an image (PIL or SimpleRGBImage) to a PNG data URL."""
    if isinstance(image, SimpleRGBImage) and image.raw_bytes and not image.rgb_bytes:
        b64 = base64.b64encode(image.raw_bytes).decode("ascii")
        mime = "image/jpeg" if image.raw_bytes[:2] == b"\xff\xd8" else "image/png"
        return f"data:{mime};base64,{b64}"

    buf = io.BytesIO()
    preview = image.copy()
    preview.thumbnail(max_size)
    if getattr(preview, "mode", "RGB") not in ("RGB", "RGBA"):
        preview = preview.convert("RGB")
    preview.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


_NOISE_SINGLE_CHARS = set("一二三丨｜ノ丶乙十口日トナニハヘメリルレロンー・")


_URL_NOISE_RE = re.compile(r"https?://|www\.|\.com/|\.org/|\.net/|127\.0\.0\.1|localhost:", re.I)
_LATIN_CHAR_RE = re.compile(r"[A-Za-z]")
_DIGIT_CHAR_RE = re.compile(r"[0-9０-９]")


def is_genuine_japanese_line(text: str) -> bool:
    """Return True if text contains genuine Japanese rather than English/URLs/numbers with stray kanji."""
    clean = re.sub(r"\s+", "", str(text or "").strip())
    if not clean:
        return False
    if _URL_NOISE_RE.search(clean):
        return False
    jp_chars = _JP_CHAR_RE.findall(clean)
    jp_count = len(jp_chars)
    if jp_count == 0:
        return False
    # Reject standalone 1-character hiragana/katakana fragments (e.g. こ, う, ラ, し)
    if len(clean) == 1 and "\u3040" <= clean <= "\u30ff":
        return False
    # Reject tiny icon/digit + single kana artifacts (e.g. 0の, 0つ, ◎の, 2ま)
    if jp_count == 1 and len(clean) <= 3 and "\u3040" <= jp_chars[0] <= "\u30ff":
        return False
    latin_count = len(_LATIN_CHAR_RE.findall(clean))
    digit_count = len(_DIGIT_CHAR_RE.findall(clean))
    if jp_count == 1 and latin_count > 0:
        return False
    if digit_count >= 4 and jp_count <= 2:
        return False
    if latin_count >= 4 and (jp_count / (jp_count + latin_count)) < 0.35:
        return False
    return True


def split_ocr_words_into_clusters(
    words: List[Dict[str, Any]],
    min_gap_px: int = 36,
    gap_height_mult: float = 1.8,
) -> List[Dict[str, Any]]:
    """Split a WinRT OCR line's words into separate horizontal clusters when separated by wide HUD gaps.

    Keeps continuous Japanese dialogue together (tight gaps ~0-14px) while splitting
    separate menu/HUD buttons (e.g. 'ショップ   キボ図鑑   農園から出る') into individual boxes.
    """
    valid = [
        {
            "text": str(w.get("text") or ""),
            "x": int(w.get("x", 0)),
            "y": int(w.get("y", 0)),
            "w": max(1, int(w.get("w", 1))),
            "h": max(1, int(w.get("h", 1))),
        }
        for w in (words or [])
        if str(w.get("text") or "").strip()
    ]
    if not valid:
        return []

    valid.sort(key=lambda w: w["x"])
    clusters: List[Dict[str, Any]] = []
    cur_words = [valid[0]]
    cur_min_x = valid[0]["x"]
    cur_min_y = valid[0]["y"]
    cur_max_x = valid[0]["x"] + valid[0]["w"]
    cur_max_y = valid[0]["y"] + valid[0]["h"]
    cur_h_sum = valid[0]["h"]

    def _flush() -> None:
        txt = "".join(w["text"] for w in cur_words)
        clusters.append(
            {
                "text": txt,
                "x": cur_min_x,
                "y": cur_min_y,
                "w": max(1, cur_max_x - cur_min_x),
                "h": max(1, cur_max_y - cur_min_y),
            }
        )

    for w in valid[1:]:
        avg_h = cur_h_sum / max(1, len(cur_words))
        gap_thr = max(float(min_gap_px), avg_h * gap_height_mult)
        if (w["x"] - cur_max_x) > gap_thr:
            _flush()
            cur_words = [w]
            cur_min_x = w["x"]
            cur_min_y = w["y"]
            cur_max_x = w["x"] + w["w"]
            cur_max_y = w["y"] + w["h"]
            cur_h_sum = w["h"]
        else:
            cur_words.append(w)
            cur_min_x = min(cur_min_x, w["x"])
            cur_min_y = min(cur_min_y, w["y"])
            cur_max_x = max(cur_max_x, w["x"] + w["w"])
            cur_max_y = max(cur_max_y, w["y"] + w["h"])
            cur_h_sum += w["h"]

    _flush()
    return clusters


def _filter_noisy_ocr_regions(regions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Drop tiny <10px artifacts, non-Japanese mixed-URL clutter, and isolated 1-char noise."""
    sized: List[Dict[str, Any]] = []
    for reg in regions:
        box = reg.get("box") or []
        if len(box) >= 4 and (int(box[2]) < 10 or int(box[3]) < 10):
            continue
        txt = str(reg.get("text") or "").strip()
        if (len(txt) >= 2 or _LATIN_CHAR_RE.search(txt)) and not is_genuine_japanese_line(txt):
            continue
        sized.append(reg)

    has_multi_char = any(len(str(r.get("text") or "").strip()) >= 2 for r in sized)
    if not has_multi_char:
        return sized

    filtered: List[Dict[str, Any]] = []
    for reg in sized:
        txt = str(reg.get("text") or "").strip()
        if len(txt) == 1 and txt in _NOISE_SINGLE_CHARS:
            continue
        filtered.append(reg)
    return filtered


def compute_dhash(image: Any, hash_size: int = 8) -> int:
    """Compute a 64-bit perceptual difference hash for Auto-Watch frame diffing."""
    if Image is not None and not isinstance(image, SimpleRGBImage):
        gray = image.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
        pixels = list(gray.get_flattened_data() if hasattr(gray, "get_flattened_data") else gray.getdata())
    else:
        w, h = getattr(image, "size", (0, 0))
        rgb = getattr(image, "rgb_bytes", b"")
        if w <= 0 or h <= 0 or not rgb:
            return zlib.crc32(getattr(image, "raw_bytes", b"") or b"0")
        pixels = []
        stride = hash_size + 1
        sub = 4
        for row in range(hash_size):
            y0 = (row * h) / hash_size
            y1 = ((row + 1) * h) / hash_size
            for col in range(stride):
                x0 = (col * w) / stride
                x1 = ((col + 1) * w) / stride
                lum_sum = 0
                samples = 0
                for sy_i in range(sub):
                    sy = min(h - 1, int(y0 + ((sy_i + 0.5) / sub) * max(1.0, y1 - y0)))
                    row_off = sy * w * 3
                    for sx_i in range(sub):
                        sx = min(w - 1, int(x0 + ((sx_i + 0.5) / sub) * max(1.0, x1 - x0)))
                        off = row_off + sx * 3
                        lum_sum += (rgb[off] * 77 + rgb[off + 1] * 150 + rgb[off + 2] * 29) >> 8
                        samples += 1
                pixels.append(lum_sum // max(1, samples))

    diff_bits = 0
    bit_index = 0
    stride = hash_size + 1
    for row in range(hash_size):
        row_offset = row * stride
        for col in range(hash_size):
            if pixels[row_offset + col] > pixels[row_offset + col + 1] + 3:
                diff_bits |= 1 << bit_index
            bit_index += 1
    return diff_bits


def hamming_distance(hash_a: int, hash_b: int) -> int:
    """Return bit difference count between two perceptual dhashes."""
    return (hash_a ^ hash_b).bit_count()


def compute_luma_grid(image: Any, grid_w: int = 64, grid_h: int = 36) -> List[int]:
    """Compute a compact grayscale luminance grid (pure Python, works with PIL or SimpleRGBImage)."""
    if Image is not None and not isinstance(image, SimpleRGBImage):
        gray = image.convert("L").resize((grid_w, grid_h), Image.Resampling.BILINEAR)
        data = gray.get_flattened_data() if hasattr(gray, "get_flattened_data") else gray.getdata()
        return [int(v) for v in data]

    w, h = getattr(image, "size", (0, 0))
    rgb = getattr(image, "rgb_bytes", b"")
    if w <= 0 or h <= 0 or not rgb:
        return []
    out: List[int] = []
    tall_sample = h >= grid_h * 3
    for row in range(grid_h):
        sy = min(h - 1, int(((row + 0.5) / grid_h) * h))
        row_off = sy * w * 3
        sy_top = min(h - 1, int(((row + 0.2) / grid_h) * h)) if tall_sample else sy
        sy_bot = min(h - 1, int(((row + 0.8) / grid_h) * h)) if tall_sample else sy
        row_off_top = sy_top * w * 3
        row_off_bot = sy_bot * w * 3
        for col in range(grid_w):
            sx = min(w - 1, int(((col + 0.5) / grid_w) * w))
            sx3 = sx * 3
            off = row_off + sx3
            lum = (rgb[off] * 77 + rgb[off + 1] * 150 + rgb[off + 2] * 29) >> 8
            if tall_sample and lum < 28:
                ot = row_off_top + sx3
                ob = row_off_bot + sx3
                lum_t = (rgb[ot] * 77 + rgb[ot + 1] * 150 + rgb[ot + 2] * 29) >> 8
                lum_b = (rgb[ob] * 77 + rgb[ob + 1] * 150 + rgb[ob + 2] * 29) >> 8
                if lum_t > lum:
                    lum = lum_t
                if lum_b > lum:
                    lum = lum_b
            out.append(lum)
    return out


def compute_grid_change_ratio(
    prev_grid: Optional[List[int]],
    cur_grid: List[int],
    grid_w: int = 64,
    grid_h: int = 36,
    luma_threshold: int = 24,
) -> float:
    """Return fraction of cells that changed with >=1 changed 4-connected neighbor.

    Mirrors the speckle-filtering idea from game-translation-hud's capture/change.py:
    isolated cursor blinks or compression specks are suppressed.
    """
    if not prev_grid or not cur_grid or len(prev_grid) != len(cur_grid):
        return 1.0
    total = grid_w * grid_h
    if len(cur_grid) != total:
        return 1.0

    raw_changed = [abs(a - b) >= luma_threshold for a, b in zip(prev_grid, cur_grid)]
    if not any(raw_changed):
        return 0.0

    solid_count = 0
    for r in range(grid_h):
        base = r * grid_w
        for c in range(grid_w):
            idx = base + c
            if not raw_changed[idx]:
                continue
            if (
                (c > 0 and raw_changed[idx - 1])
                or (c + 1 < grid_w and raw_changed[idx + 1])
                or (r > 0 and raw_changed[idx - grid_w])
                or (r + 1 < grid_h and raw_changed[idx + grid_w])
            ):
                solid_count += 1
    ratio = solid_count / total
    if ratio < 0.008 and (sum(prev_grid) / total) <= 28.0:
        r_lo, r_hi = int(grid_h * 0.22), int(grid_h * 0.82)
        c_lo, c_hi = int(grid_w * 0.14), int(grid_w * 0.86)
        bright_center_cells = 0
        for r in range(r_lo, r_hi + 1):
            base = r * grid_w
            for c in range(c_lo, c_hi + 1):
                idx = base + c
                if (cur_grid[idx] - prev_grid[idx]) >= 35:
                    bright_center_cells += 1
        if bright_center_cells >= 3:
            return max(ratio, 0.02)
    return ratio



def _find_japanese_font(size: int = 24) -> Any:
    if ImageFont is None:
        return None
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
) -> Tuple[Any, bytes]:
    """Render a realistic Japanese game dialogue crop with embedded OCR metadata."""
    width, height = 920, 230
    if Image is None or ImageDraw is None or PngImagePlugin is None:
        # Pure-Python fallback card when Pillow is not installed (e.g. Smart App Control mode)
        raw_rgb = bytearray([15, 19, 32] * (width * height))
        simple = SimpleRGBImage((width, height), bytes(raw_rgb), info={"lexilens_text": text, "lexilens_lang": DEFAULT_LANGUAGE})
        png_bytes = simple.to_png_bytes()
        return SimpleRGBImage.from_bytes(png_bytes), png_bytes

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


def generate_sample_fullscreen_hud_image() -> Tuple[Any, bytes]:
    """Render a crisp 1280x720 open-world RPG HUD screenshot for real OCR verification."""
    if Image is None or ImageDraw is None:
        hud_regions = [
            {"id": 0, "text": "はじめての芽吹の谷", "zone": "Top-Left HUD / Quest", "box": [40, 165, 220, 30], "norm_box": {"x": 0.031, "y": 0.229, "w": 0.172, "h": 0.042}},
            {"id": 1, "text": "ピーチィ1体とスターリンクする", "zone": "Top-Left HUD / Quest", "box": [40, 208, 340, 30], "norm_box": {"x": 0.031, "y": 0.289, "w": 0.266, "h": 0.042}},
            {"id": 2, "text": "編成", "zone": "Top-Right HUD", "box": [1065, 119, 60, 30], "norm_box": {"x": 0.832, "y": 0.165, "w": 0.047, "h": 0.042}},
            {"id": 3, "text": "キボに乗る", "zone": "Bottom-Right Prompt", "box": [996, 532, 120, 30], "norm_box": {"x": 0.778, "y": 0.739, "w": 0.094, "h": 0.042}},
            {"id": 4, "text": "キボを呼び戻す", "zone": "Bottom-Right Prompt", "box": [996, 575, 165, 30], "norm_box": {"x": 0.778, "y": 0.799, "w": 0.129, "h": 0.042}},
        ]
        raw_rgb = bytearray([32, 42, 54] * (640 * 360))
        simple = SimpleRGBImage((640, 360), bytes(raw_rgb), info={"lexilens_regions_json": json.dumps(hud_regions, ensure_ascii=False)})
        png_bytes = simple.to_png_bytes()
        return SimpleRGBImage.from_bytes(png_bytes), png_bytes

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
    def extract_text(self, image: Any) -> Dict[str, Any]:
        """Extract text and diagnostic metadata from an image."""

    @abstractmethod
    def extract_regions(self, image: Any, include_ascii: bool = False) -> Dict[str, Any]:
        """Detect all text boxes on a full screen and extract per-region text."""

    @abstractmethod
    def get_engine_status(self) -> Dict[str, Any]:
        """Return availability and configuration status for diagnostics."""


_WINRT_CLUSTER_PS = r"""
$lines = @()
foreach ($line in $result.Lines) {
    $sortedWords = @($line.Words | Sort-Object { $_.BoundingRect.X })
    if ($sortedWords.Count -eq 0) { continue }
    $cText = ''
    $cMinX = 999999; $cMinY = 999999; $cMaxX = 0; $cMaxY = 0; $cHSum = 0; $cCnt = 0
    foreach ($w in $sortedWords) {
        $r = $w.BoundingRect
        if ($cCnt -gt 0) {
            $avgH = $cHSum / $cCnt
            $gapThr = [Math]::Max(36, $avgH * 1.8)
            if (($r.X - $cMaxX) -gt $gapThr) {
                $lines += @{
                    text = $cText
                    x = [int]$cMinX
                    y = [int]$cMinY
                    w = [int]([Math]::Max(1, $cMaxX - $cMinX))
                    h = [int]([Math]::Max(1, $cMaxY - $cMinY))
                }
                $cText = ''
                $cMinX = 999999; $cMinY = 999999; $cMaxX = 0; $cMaxY = 0; $cHSum = 0; $cCnt = 0
            }
        }
        $cText += $w.Text
        if ($r.X -lt $cMinX) { $cMinX = $r.X }
        if ($r.Y -lt $cMinY) { $cMinY = $r.Y }
        if (($r.X + $r.Width) -gt $cMaxX) { $cMaxX = $r.X + $r.Width }
        if (($r.Y + $r.Height) -gt $cMaxY) { $cMaxY = $r.Y + $r.Height }
        $cHSum += $r.Height
        $cCnt += 1
    }
    if ($cCnt -gt 0) {
        $lines += @{
            text = $cText
            x = [int]$cMinX
            y = [int]$cMinY
            w = [int]([Math]::Max(1, $cMaxX - $cMinX))
            h = [int]([Math]::Max(1, $cMaxY - $cMinY))
        }
    }
}
"""

_WINRT_WORKER_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $hasDrawing = $false
    try {
        Add-Type -AssemblyName System.Drawing
        $hasDrawing = $true
    } catch {
        $hasDrawing = $false
    }
    $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
    $null = [Windows.Storage.FileAccessMode, Windows.Storage, ContentType = WindowsRuntime]
    $null = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapPixelFormat, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
    $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
    $null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType = WindowsRuntime]
    $null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]

    $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    })[0]
    $mFile = $asTaskGeneric.MakeGenericMethod([Windows.Storage.StorageFile])
    $mStream = $asTaskGeneric.MakeGenericMethod([Windows.Storage.Streams.IRandomAccessStream])
    $mDecoder = $asTaskGeneric.MakeGenericMethod([Windows.Graphics.Imaging.BitmapDecoder])
    $mBitmap = $asTaskGeneric.MakeGenericMethod([Windows.Graphics.Imaging.SoftwareBitmap])
    $mOcr = $asTaskGeneric.MakeGenericMethod([Windows.Media.Ocr.OcrResult])

    function AwaitFast($WinRtTask, $Method) {
        $netTask = $Method.Invoke($null, @($WinRtTask))
        $netTask.Wait(-1) | Out-Null
        return $netTask.Result
    }

    function Invoke-WinRtRecognize([string]$path) {
        $st = $null
        $dec = $null
        $bm = $null
        try {
            $fl = AwaitFast ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) $mFile
            $st = AwaitFast ($fl.OpenAsync([Windows.Storage.FileAccessMode]::Read)) $mStream
            $dec = AwaitFast ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($st)) $mDecoder
            $bm = AwaitFast ($dec.GetSoftwareBitmapAsync()) $mBitmap
            if ($bm.BitmapPixelFormat -ne [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8) {
                $bm = [Windows.Graphics.Imaging.SoftwareBitmap]::Convert($bm, [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8)
            }
            $result = AwaitFast ($engine.RecognizeAsync($bm)) $mOcr
""" + _WINRT_CLUSTER_PS + r"""
            return @{
                width = [int]$bm.PixelWidth
                height = [int]$bm.PixelHeight
                lines = @($lines)
            }
        } finally {
            if ($null -ne $bm) { try { $bm.Dispose() } catch {} }
            if ($null -ne $dec -and ($dec -is [System.IDisposable])) { try { $dec.Dispose() } catch {} }
            if ($null -ne $st) { try { $st.Dispose() } catch {} }
        }
    }

    function Save-UpscaledBmp([System.Drawing.Bitmap]$src, [int]$cropX, [int]$cropY, [int]$cropW, [int]$cropH, [double]$scale, [string]$dstPath, [bool]$boostContrast = $false) {
        $dstW = [int][Math]::Max(1, [Math]::Round($cropW * $scale))
        $dstH = [int][Math]::Max(1, [Math]::Round($cropH * $scale))
        $dst = $null
        $gfx = $null
        $imgAttr = $null
        try {
            $dst = New-Object System.Drawing.Bitmap($dstW, $dstH, [System.Drawing.Imaging.PixelFormat]::Format24bppRgb)
            $gfx = [System.Drawing.Graphics]::FromImage($dst)
            $gfx.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
            $gfx.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
            $dstRect = New-Object System.Drawing.Rectangle(0, 0, $dstW, $dstH)
            if ($boostContrast) {
                $cm = New-Object System.Drawing.Imaging.ColorMatrix
                $cm.Matrix00 = 2.0
                $cm.Matrix11 = 2.0
                $cm.Matrix22 = 2.0
                $cm.Matrix40 = -0.5
                $cm.Matrix41 = -0.5
                $cm.Matrix42 = -0.5
                $imgAttr = New-Object System.Drawing.Imaging.ImageAttributes
                $imgAttr.SetColorMatrix($cm)
                $gfx.DrawImage($src, $dstRect, $cropX, $cropY, $cropW, $cropH, [System.Drawing.GraphicsUnit]::Pixel, $imgAttr)
            } else {
                $srcRect = New-Object System.Drawing.Rectangle($cropX, $cropY, $cropW, $cropH)
                $gfx.DrawImage($src, $dstRect, $srcRect, [System.Drawing.GraphicsUnit]::Pixel)
            }
            $dst.Save($dstPath, [System.Drawing.Imaging.ImageFormat]::Bmp)
        } finally {
            if ($null -ne $imgAttr) { try { $imgAttr.Dispose() } catch {} }
            if ($null -ne $gfx) { try { $gfx.Dispose() } catch {} }
            if ($null -ne $dst) { try { $dst.Dispose() } catch {} }
        }
    }

    $jaLang = [Windows.Globalization.Language]::new('ja')
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($jaLang)
    $usedLang = 'ja'
    if ($null -eq $engine) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
        $usedLang = 'profile'
    }
    if ($null -eq $engine) {
        [Console]::Out.WriteLine((@{ ready = $false; error = 'Windows OCR engine unavailable.' } | ConvertTo-Json -Compress))
        exit 0
    }
    [Console]::Out.WriteLine((@{ ready = $true; lang = $usedLang } | ConvertTo-Json -Compress))
    [Console]::Out.Flush()

    while (($imgPath = [Console]::In.ReadLine()) -ne $null) {
        $imgPath = $imgPath.Trim()
        if ($imgPath -eq '' ) { continue }
        if ($imgPath -eq '__QUIT__') { break }
        $fastMode = $false
        if ($imgPath.StartsWith('FAST|')) {
            $fastMode = $true
            $imgPath = $imgPath.Substring(5)
        }
        $tmpRetry = $null
        $srcStream = $null
        $srcBmp = $null
        try {
            $rec = Invoke-WinRtRecognize $imgPath
            $w = [int]$rec.width
            $h = [int]$rec.height
            $outLines = @($rec.lines)
            $charTotal = 0
            foreach ($ol in $outLines) { $charTotal += ([string]$ol.text).Trim().Length }

            if (($outLines.Count -eq 0 -or ($outLines.Count -le 3 -and $charTotal -lt 10)) -and $hasDrawing -and $w -ge 320 -and $h -ge 200) {
                try {
                    $tmpRetry = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), ('lexilens_retry_' + [Guid]::NewGuid().ToString('N') + '.bmp'))
                    $rawBytes = [System.IO.File]::ReadAllBytes($imgPath)
                    $srcStream = New-Object System.IO.MemoryStream(,$rawBytes)
                    $srcBmp = New-Object System.Drawing.Bitmap($srcStream)

                    $doBandRetry = $true
                    if ($fastMode) {
                        # Quick 8-sample luma check in bottom/center band to skip upscaled retry on blank/dark frames
                        $minL = 255; $maxL = 0
                        foreach ($fx in @(0.22, 0.40, 0.60, 0.78)) {
                            foreach ($fy in @(0.72, 0.86)) {
                                $px = $srcBmp.GetPixel([int]($w * $fx), [int]($h * $fy))
                                $lv = [int](($px.R * 77 + $px.G * 150 + $px.B * 29) / 256)
                                if ($lv -lt $minL) { $minL = $lv }
                                if ($lv -gt $maxL) { $maxL = $lv }
                            }
                        }
                        if ($maxL -lt 90 -or ($maxL - $minL) -lt 45) { $doBandRetry = $false }
                    }

                    if ($doBandRetry) {
                        # Pass 2: 1.5x upscaled bottom/center band (y: 62%..98%, x: 6%..94%) with contrast boost for white-on-light tutorials
                        $cropX = [int][Math]::Floor($w * 0.06)
                        $cropY = [int][Math]::Floor($h * 0.62)
                        $cropW = [int][Math]::Max(1, [Math]::Floor($w * 0.88))
                        $cropH = [int][Math]::Max(1, [Math]::Floor($h * 0.36))
                        if (($cropX + $cropW) -gt $w) { $cropW = $w - $cropX }
                        if (($cropY + $cropH) -gt $h) { $cropH = $h - $cropY }
                        $bandScale = 1.5
                        Save-UpscaledBmp $srcBmp $cropX $cropY $cropW $cropH $bandScale $tmpRetry $true
                        $rec2 = Invoke-WinRtRecognize $tmpRetry
                        if (-not $fastMode -and $rec2.lines.Count -eq 0 -and $outLines.Count -eq 0) {
                            Save-UpscaledBmp $srcBmp $cropX $cropY $cropW $cropH $bandScale $tmpRetry $false
                            $rec2 = Invoke-WinRtRecognize $tmpRetry
                        }
                        if ($rec2.lines.Count -gt 0) {
                            $mapped = @()
                            $charTotal2 = 0
                            foreach ($rl in $rec2.lines) {
                                $charTotal2 += ([string]$rl.text).Trim().Length
                                $mapped += @{
                                    text = $rl.text
                                    x = [int]($cropX + [Math]::Round($rl.x / $bandScale))
                                    y = [int]($cropY + [Math]::Round($rl.y / $bandScale))
                                    w = [int][Math]::Max(1, [Math]::Round($rl.w / $bandScale))
                                    h = [int][Math]::Max(1, [Math]::Round($rl.h / $bandScale))
                                }
                            }
                            if ($outLines.Count -eq 0 -or $charTotal2 -gt $charTotal) {
                                $merged = @($mapped)
                                foreach ($ol in $outLines) {
                                    if ([int]$ol.y -lt $cropY) {
                                        $merged += $ol
                                    }
                                }
                                $outLines = @($merged)
                            }
                        } elseif (-not $fastMode -and $outLines.Count -eq 0 -and $w -le 2560) {
                            # Pass 3 (manual captures only): 1.5x upscaled full frame (max width 2880px)
                            $fullScale = [Math]::Min(1.5, 2880.0 / [double]$w)
                            if ($fullScale -gt 1.05) {
                                Save-UpscaledBmp $srcBmp 0 0 $w $h $fullScale $tmpRetry $false
                                $rec3 = Invoke-WinRtRecognize $tmpRetry
                                if ($rec3.lines.Count -gt 0) {
                                    $mapped3 = @()
                                    foreach ($rl in $rec3.lines) {
                                        $mapped3 += @{
                                            text = $rl.text
                                            x = [int][Math]::Round($rl.x / $fullScale)
                                            y = [int][Math]::Round($rl.y / $fullScale)
                                            w = [int][Math]::Max(1, [Math]::Round($rl.w / $fullScale))
                                            h = [int][Math]::Max(1, [Math]::Round($rl.h / $fullScale))
                                        }
                                    }
                                    $outLines = @($mapped3)
                                }
                            }
                        }
                    }
                } finally {
                    if ($null -ne $srcBmp) { try { $srcBmp.Dispose() } catch {}; $srcBmp = $null }
                    if ($null -ne $srcStream) { try { $srcStream.Dispose() } catch {}; $srcStream = $null }
                    if ($null -ne $tmpRetry) { try { Remove-Item -LiteralPath $tmpRetry -Force -ErrorAction SilentlyContinue } catch {}; $tmpRetry = $null }
                }
            }

            $outObj = @{
                ok = $true
                lang = $usedLang
                width = $w
                height = $h
                lines = @($outLines)
            } | ConvertTo-Json -Depth 4 -Compress
            [Console]::Out.WriteLine($outObj)
            [Console]::Out.Flush()
        } catch {
            $errObj = @{ ok = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress
            [Console]::Out.WriteLine($errObj)
            [Console]::Out.Flush()
        } finally {
            if ($null -ne $srcBmp) { try { $srcBmp.Dispose() } catch {} }
            if ($null -ne $srcStream) { try { $srcStream.Dispose() } catch {} }
            if ($null -ne $tmpRetry) { try { Remove-Item -LiteralPath $tmpRetry -Force -ErrorAction SilentlyContinue } catch {} }
        }
    }
} catch {
    [Console]::Out.WriteLine((@{ ready = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress))
    [Console]::Out.Flush()
}
"""


class _WindowsWinRTWorker:
    """Persistent background PowerShell worker keeping Windows.Media.Ocr loaded in memory."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._stale_temps: List[Path] = []
        atexit.register(self.close)

    def _safe_unlink(self, path: Path) -> None:
        for attempt in range(2):
            try:
                path.unlink(missing_ok=True)
                return
            except OSError:
                if attempt == 0:
                    time.sleep(0.02)
        if path not in self._stale_temps:
            self._stale_temps.append(path)
            if len(self._stale_temps) > 64:
                self._stale_temps = self._stale_temps[-64:]

    def _sweep_stale_temps(self) -> None:
        if not self._stale_temps:
            return
        remaining: List[Path] = []
        for stale in list(self._stale_temps):
            try:
                stale.unlink(missing_ok=True)
            except OSError:
                remaining.append(stale)
        self._stale_temps = remaining[-64:]

    def _is_alive_locked(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _start_locked(self) -> Tuple[bool, Optional[str]]:
        self._close_locked()
        if sys.platform != "win32":
            return False, "not windows"
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | (
            getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
        )
        try:
            proc = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    _WINRT_WORKER_PS,
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creation_flags,
            )
            self._proc = proc
            if proc.stdout is None:
                self._close_locked()
                return False, "worker stdout unavailable"
            ready_line = self._readline_with_timeout(proc, timeout=15.0)
            if not ready_line:
                self._close_locked()
                return False, "worker failed to send ready signal"
            info = json.loads(ready_line)
            if not info.get("ready"):
                err = str(info.get("error") or "worker reported not ready")
                self._close_locked()
                return False, err
            _LOG.info("Started persistent Windows OCR worker (lang=%s).", info.get("lang"))
            return True, None
        except Exception as exc:
            self._close_locked()
            return False, str(exc)

    @staticmethod
    def _readline_with_timeout(proc: subprocess.Popen[str], timeout: float) -> str:
        import queue

        q: "queue.Queue[str]" = queue.Queue(maxsize=1)

        def _reader() -> None:
            try:
                line = proc.stdout.readline() if proc.stdout is not None else ""
                q.put(line)
            except Exception:
                q.put("")

        t = threading.Thread(target=_reader, daemon=True)
        t.start()
        try:
            return q.get(timeout=timeout).strip()
        except queue.Empty:
            return ""

    def _close_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                proc.stdin.write("__QUIT__\n")
                proc.stdin.flush()
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def close(self) -> None:
        with self._lock:
            self._close_locked()
            self._sweep_stale_temps()

    def get_worker_pid(self) -> Optional[int]:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return int(self._proc.pid)
            return None

    def recognize(
        self,
        image_bytes: bytes,
        suffix: str = ".bmp",
        timeout: float = 15.0,
        allow_deep_retry: bool = True,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        if sys.platform != "win32" or not image_bytes:
            return None, "unavailable"

        tmp_path: Optional[Path] = None
        try:
            with self._lock:
                self._sweep_stale_temps()
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
                tf.write(image_bytes)
                tmp_path = Path(tf.name)
            path_str = str(tmp_path) if allow_deep_retry else f"FAST|{tmp_path}"

            with self._lock:
                last_err: Optional[str] = None
                for attempt in range(2):
                    if not self._is_alive_locked():
                        ok, start_err = self._start_locked()
                        if not ok:
                            last_err = start_err
                            break
                    proc = self._proc
                    if proc is None or proc.stdin is None or proc.stdout is None:
                        last_err = "worker pipes missing"
                        self._close_locked()
                        continue
                    try:
                        proc.stdin.write(path_str + "\n")
                        proc.stdin.flush()
                        raw_line = self._readline_with_timeout(proc, timeout=timeout)
                        if not raw_line:
                            last_err = f"worker returned empty/timeout on attempt {attempt + 1}"
                            self._close_locked()
                            continue
                        parsed = json.loads(raw_line)
                        return parsed, None
                    except Exception as exc:
                        last_err = str(exc)
                        self._close_locked()
                return None, last_err or "worker failed"
        finally:
            if tmp_path is not None:
                with self._lock:
                    self._safe_unlink(tmp_path)


_WINRT_WORKER = _WindowsWinRTWorker()


def get_winrt_worker_pid() -> Optional[int]:
    """Return the PID of the persistent WinRT PowerShell OCR worker, if running."""
    return _WINRT_WORKER.get_worker_pid()


class JapaneseMangaOCREngine(BaseOCREngine):
    """Japanese OCR engine supporting RapidOCR/Tesseract, manga-ocr, and Windows WinRT OCR."""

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
    def preprocess_image(image: Any) -> Tuple[Any, Dict[str, Any]]:
        """Normalize alpha channels, pad tight crops, and inspect orientation."""
        embedded_text = ""
        embedded_regions_raw = ""
        if hasattr(image, "info") and isinstance(image.info, dict):
            embedded_text = str(
                image.info.get("lexilens_text") or image.info.get("yomilens_text") or ""
            ).strip()
            embedded_regions_raw = str(image.info.get("lexilens_regions_json") or "").strip()

        orig_width, orig_height = getattr(image, "size", (0, 0))
        orientation = "vertical" if orig_height > orig_width * 1.4 and orig_width > 0 else "horizontal"

        if isinstance(image, SimpleRGBImage) or Image is None or ImageOps is None:
            meta = {
                "original_size": [orig_width, orig_height],
                "padded_size": [orig_width, orig_height],
                "orientation": orientation,
                "embedded_text": embedded_text,
                "embedded_regions_raw": embedded_regions_raw,
            }
            return image, meta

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
    def _recognize_crop_tesseract(crop_bgr: Any) -> str:
        if cv2 is None:
            return ""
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

    def _recognize_crop(self, crop_bgr: Any, rapid_fallback: str = "") -> Tuple[str, str]:
        model = self._ensure_model()
        if model is not None and cv2 is not None and Image is not None:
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

    @staticmethod
    def _image_to_bytes(image: Any) -> bytes:
        if isinstance(image, SimpleRGBImage):
            if image.raw_bytes:
                return image.raw_bytes
            return image.to_png_bytes()
        buf = io.BytesIO()
        rgb = image.convert("RGB") if getattr(image, "mode", "RGB") != "RGB" else image
        rgb.save(buf, format="PNG")
        return buf.getvalue()

    @classmethod
    def _image_to_winrt_bytes(cls, image: Any) -> Tuple[bytes, str]:
        """Prefer zero-compression BMP for SimpleRGBImage so WinRT OCR avoids pure-Python zlib PNG cost."""
        if (
            isinstance(image, SimpleRGBImage)
            and image.rgb_bytes
            and image.size[0] > 0
            and image.size[1] > 0
        ):
            bmp = image.to_bmp_bytes()
            if bmp:
                return bmp, ".bmp"
        return cls._image_to_bytes(image), ".png"

    @staticmethod
    def _extract_regions_windows_winrt(
        image_bytes: bytes,
        include_ascii: bool = False,
        suffix: str = ".png",
        allow_deep_retry: bool = True,
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Run built-in Microsoft-signed Windows.Media.Ocr via persistent PowerShell worker (zero unsigned binaries)."""
        if sys.platform != "win32" or not image_bytes:
            return [], None

        parsed, worker_err = _WINRT_WORKER.recognize(
            image_bytes,
            suffix=suffix,
            allow_deep_retry=allow_deep_retry,
        )

        if parsed is None:
            _LOG.warning(
                "Persistent WinRT OCR worker unavailable (%s); falling back to one-shot invocation.",
                worker_err,
            )
            tmp_path: Optional[Path] = None
            try:
                with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
                    tf.write(image_bytes)
                    tmp_path = Path(tf.name)

                ps_script = (
                    r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
    $null = [Windows.Storage.FileAccessMode, Windows.Storage, ContentType = WindowsRuntime]
    $null = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapPixelFormat, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
    $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
    $null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType = WindowsRuntime]
    $null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]

    function Await($WinRtTask, $ResultType) {
        $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
            $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
        })[0].MakeGenericMethod($ResultType)
        $netTask = $asTask.Invoke($null, @($WinRtTask))
        $netTask.Wait(-1) | Out-Null
        return $netTask.Result
    }

    $path = $env:LEXILENS_OCR_IMAGE
    $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    if ($bitmap.BitmapPixelFormat -ne [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8) {
        $bitmap = [Windows.Graphics.Imaging.SoftwareBitmap]::Convert($bitmap, [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8)
    }

    $jaLang = [Windows.Globalization.Language]::new('ja')
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($jaLang)
    $usedLang = 'ja'
    if ($null -eq $engine) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
        $usedLang = 'profile'
    }
    if ($null -eq $engine) {
        @{ ok = $false; error = 'Windows OCR engine unavailable.' } | ConvertTo-Json -Compress
        exit 0
    }
    $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
"""
                    + _WINRT_CLUSTER_PS
                    + r"""
    $bmpW = [int]$bitmap.PixelWidth
    $bmpH = [int]$bitmap.PixelHeight
    $stream.Dispose()
    $bitmap.Dispose()
    @{
        ok = $true
        lang = $usedLang
        width = $bmpW
        height = $bmpH
        lines = @($lines)
    } | ConvertTo-Json -Depth 4 -Compress
} catch {
    @{ ok = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress
}
"""
                )
                env = {**os.environ, "LEXILENS_OCR_IMAGE": str(tmp_path)}
                creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                proc = subprocess.run(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-NonInteractive",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-Command",
                        ps_script,
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=20,
                    env=env,
                    creationflags=creation_flags,
                )
                raw_out = (proc.stdout or "").strip()
                raw_err = (proc.stderr or "").strip()
                if raw_err:
                    _LOG.warning("Windows OCR stderr: %s", raw_err)
                if not raw_out:
                    err_msg = raw_err or "Windows OCR returned no output."
                    _LOG.error("Windows OCR empty stdout: %s", err_msg)
                    return [], f"Windows OCR error: {err_msg}"
                parsed = json.loads(raw_out.splitlines()[-1])
            except Exception as exc:
                _LOG.exception("Windows OCR exception: %s", exc)
                return [], f"Windows OCR error: {exc}"
            finally:
                if tmp_path is not None:
                    tmp_path.unlink(missing_ok=True)

        if not parsed.get("ok"):
            err_detail = str(parsed.get("error") or "Windows OCR unavailable.")
            _LOG.error("Windows OCR reported failure: %s", err_detail)
            return [], f"Windows OCR error: {err_detail}"

        img_w = max(1, int(parsed.get("width", 1)))
        img_h = max(1, int(parsed.get("height", 1)))
        regions: List[Dict[str, Any]] = []
        for item in parsed.get("lines") or []:
            text = re.sub(r"\s+", "", str(item.get("text") or "").strip())
            if not text:
                continue
            if not include_ascii and not is_genuine_japanese_line(text):
                continue
            x = int(item.get("x", 0))
            y = int(item.get("y", 0))
            bw = int(item.get("w", 10))
            bh = int(item.get("h", 10))
            cx = (x + bw / 2.0) / img_w
            cy = (y + bh / 2.0) / img_h
            regions.append(
                {
                    "id": len(regions),
                    "text": text,
                    "zone": _classify_screen_zone(cx, cy),
                    "box": [x, y, bw, bh],
                    "norm_box": {
                        "x": round(x / img_w, 4),
                        "y": round(y / img_h, 4),
                        "w": round(bw / img_w, 4),
                        "h": round(bh / img_h, 4),
                    },
                }
            )
        _LOG.info(
            "Windows OCR (%s, %dx%d) detected %d Japanese text region(s).",
            parsed.get("lang"),
            img_w,
            img_h,
            len(regions),
        )
        warn = None
        if parsed.get("lang") != "ja" and not regions:
            warn = (
                "Windows Japanese OCR language pack is not installed yet. "
                "Add Japanese in Windows Settings -> Time & Language -> Language & Region, "
                "or type/edit Japanese text directly above."
            )
        return regions, warn

    def extract_regions(
        self,
        image: Any,
        include_ascii: bool = False,
        allow_deep_retry: bool = True,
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

        regions: List[Dict[str, Any]] = []
        engine_used = "rapidocr+tesseract"
        warning: Optional[str] = None

        detector = self._ensure_rapid_detector()
        if detector is not None and cv2 is not None and np is not None and Image is not None:
            rgb = image.convert("RGB")
            bgr = cv2.cvtColor(np.array(rgb), cv2.COLOR_RGB2BGR)
            scale = 2.0 if orig_w < 1200 else 1.0
            detect_img = (
                cv2.resize(bgr, (int(orig_w * scale), int(orig_h * scale)), interpolation=cv2.INTER_CUBIC)
                if scale > 1.0
                else bgr
            )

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
        elif sys.platform == "win32":
            # Pure-Python / Windows Smart App Control mode -> Microsoft signed WinRT OCR
            img_bytes, img_suffix = self._image_to_winrt_bytes(image)
            regions, warning = self._extract_regions_windows_winrt(
                img_bytes,
                include_ascii=include_ascii,
                suffix=img_suffix,
                allow_deep_retry=allow_deep_retry,
            )
            engine_used = "windows-ocr"

        regions = _filter_noisy_ocr_regions(regions)
        regions.sort(key=lambda r: (r["box"][1] // 32, r["box"][0]))
        for idx, r in enumerate(regions):
            r["id"] = idx

        combined_text = "\n".join(r["text"] for r in regions)
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
        if not regions and not warning:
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

    def extract_text(self, image: Any) -> Dict[str, Any]:
        """Extract Japanese text (single box or multi-region screen)."""
        return self.extract_regions(image, include_ascii=False)

    def get_engine_status(self) -> Dict[str, Any]:
        return {
            "language": DEFAULT_LANGUAGE,
            "engine": "windows-ocr" if (sys.platform == "win32" and cv2 is None) else "rapidocr+manga-ocr/tesseract",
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
