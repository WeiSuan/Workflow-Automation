"""OCR engine factory."""

from __future__ import annotations

from ocr_pipeline.engines.base import OcrEngine


def create_engine(name: str) -> OcrEngine:
    """Instantiate a pure-CPU OCR engine adapter by name."""
    key = name.strip().lower()
    if key == "rapidocr":
        from ocr_pipeline.engines.rapidocr_adapter import RapidOcrEngine

        return RapidOcrEngine()
    if key == "winrt":
        from ocr_pipeline.engines.winrt_adapter import WinRtOcrEngine

        return WinRtOcrEngine()
    if key == "tesseract":
        from ocr_pipeline.engines.tesseract_adapter import TesseractOcrEngine

        return TesseractOcrEngine()
    raise ValueError(f"Unsupported OCR engine: {name!r}. Choose from: rapidocr, winrt, tesseract")
