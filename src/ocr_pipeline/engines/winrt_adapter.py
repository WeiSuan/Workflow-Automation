"""Windows native WinRT OCR (zh-TW) adapter using BGRA8 SoftwareBitmap & single asyncio loop."""

from __future__ import annotations

import asyncio
import re
import time

import numpy as np

from ocr_pipeline.engines.base import OcrEngine
from ocr_pipeline.schema import CropItem, CropResult

# Remove spaces inserted by WinRT OCR between CJK characters while keeping Latin/digit spaces
_CJK_RANGE = r"\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff"
_RE_CJK_SPACE_CJK = re.compile(rf"(?<=[{_CJK_RANGE}])\s+(?=[{_CJK_RANGE}])")
_RE_CJK_SPACE_PUNCT = re.compile(rf"(?<=[{_CJK_RANGE}])\s+(?=[()（）,，、：:．.])")
_RE_PUNCT_SPACE_CJK = re.compile(rf"(?<=[()（）,，、：:．.])\s+(?=[{_CJK_RANGE}])")
_RE_DIGIT_SPACE_PUNCT = re.compile(r"(?<=\d)\s+(?=[()（）,，])")
_RE_PUNCT_SPACE_DIGIT = re.compile(r"(?<=[()（）,，])\s+(?=\d)")


def clean_winrt_text(text: str) -> str:
    """Clean extraneous spaces inserted by Windows WinRT OCR around CJK & punctuation."""
    s = text.strip()
    s = _RE_CJK_SPACE_CJK.sub("", s)
    s = _RE_CJK_SPACE_PUNCT.sub("", s)
    s = _RE_PUNCT_SPACE_CJK.sub("", s)
    s = _RE_DIGIT_SPACE_PUNCT.sub("", s)
    s = _RE_PUNCT_SPACE_DIGIT.sub("", s)
    return re.sub(r"\s{2,}", " ", s).strip()


class WinRtOcrEngine(OcrEngine):
    """Windows native WinRT OCR engine for zh-TW + alphanumeric text."""

    name = "winrt"

    def __init__(self, language_tag: str = "zh-Hant-TW") -> None:
        self.language_tag = language_tag
        self._ocr_engine = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def warm_up(self) -> float:
        t0 = time.perf_counter()
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine as WinRtApiOcrEngine

        candidates = [self.language_tag, "zh-Hant-TW", "zh-TW"]
        chosen_lang = None
        for tag in candidates:
            lang = Language(tag)
            if WinRtApiOcrEngine.is_language_supported(lang):
                chosen_lang = lang
                break
        if chosen_lang is None:
            avail = [l.language_tag for l in WinRtApiOcrEngine.available_recognizer_languages]
            raise RuntimeError(
                f"Windows OCR Traditional Chinese language ({candidates}) is not installed. "
                f"Available languages: {avail}."
            )
        self._ocr_engine = WinRtApiOcrEngine.try_create_from_language(chosen_lang)
        if self._ocr_engine is None:
            raise RuntimeError(f"Failed to initialize Windows WinRT OCR for '{self.language_tag}'.")
        return time.perf_counter() - t0

    async def _recognize_single_async(self, img_rgb: np.ndarray) -> str:
        from winrt.windows.graphics.imaging import (
            BitmapAlphaMode,
            BitmapPixelFormat,
            SoftwareBitmap,
        )
        from winrt.windows.storage.streams import DataWriter

        # WinRT OCR drops very small crops (e.g. single CJK char '黑'/'無'); add generous white margin
        pad_y, pad_x = 16, 24
        padded = np.pad(
            img_rgb,
            ((pad_y, pad_y), (pad_x, pad_x), (0, 0)),
            mode="constant",
            constant_values=255,
        )
        h, w, _ = padded.shape
        # Convert RGB -> BGRA8 (WinRT does not support 3-channel RGB8)
        bgra = np.empty((h, w, 4), dtype=np.uint8)
        bgra[:, :, 0] = padded[:, :, 2]
        bgra[:, :, 1] = padded[:, :, 1]
        bgra[:, :, 2] = padded[:, :, 0]
        bgra[:, :, 3] = 255

        writer = DataWriter()
        writer.write_bytes(bgra.tobytes())
        buf = writer.detach_buffer()
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            buf,
            BitmapPixelFormat.BGRA8,
            w,
            h,
            BitmapAlphaMode.IGNORE,
        )
        result = await self._ocr_engine.recognize_async(bitmap)
        lines = [line.text for line in result.lines] if result and result.lines else []
        return clean_winrt_text(" ".join(lines))

    async def _recognize_batch_async(self, crops: list[CropItem]) -> list[CropResult]:
        results: list[CropResult] = []
        for crop in crops:
            if crop.is_blank or not crop.sub_images_rgb:
                results.append(CropResult(text="", confidence=None))
                continue
            parts: list[str] = []
            for sub_img in crop.sub_images_rgb:
                txt = await self._recognize_single_async(sub_img)
                if txt:
                    parts.append(txt)
            merged = " ".join(parts).strip() if len(parts) > 1 else (parts[0] if parts else "")
            # WinRT OCR does not expose confidence scores (B2)
            results.append(CropResult(text=merged, confidence=None))
        return results

    def recognize_crops(self, crops: list[CropItem]) -> list[CropResult]:
        if self._ocr_engine is None:
            self.warm_up()
        if self._loop is None or self._loop.is_closed():
            self._loop = asyncio.new_event_loop()
        return self._loop.run_until_complete(self._recognize_batch_async(crops))
