"""Tesseract (chi_tra+eng) adapter using --psm 7 and image_to_data confidence extraction."""

from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path

from PIL import Image

from ocr_pipeline.engines.base import OcrEngine
from ocr_pipeline.schema import CropItem, CropResult

DEFAULT_WINDOWS_TESSERACT_PATHS: tuple[Path, ...] = (
    Path(__file__).resolve().parents[3] / "tools" / "tesseract" / "tesseract.exe",
    Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
)

_CJK_RANGE = r"\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff"
_RE_CJK_SPACE_CJK = re.compile(rf"(?<=[{_CJK_RANGE}])\s+(?=[{_CJK_RANGE}])")


def resolve_tesseract_cmd() -> str | None:
    """Resolve tesseract.exe via TESSERACT_CMD, PATH, or default Windows install locations."""
    env_cmd = os.environ.get("TESSERACT_CMD")
    if env_cmd and Path(env_cmd).exists():
        return env_cmd
    in_path = shutil.which("tesseract")
    if in_path:
        return in_path
    for candidate in DEFAULT_WINDOWS_TESSERACT_PATHS:
        if candidate.exists():
            return str(candidate)
    return None


class TesseractOcrEngine(OcrEngine):
    """Tesseract OCR engine using chi_tra+eng and --psm 7 per single-line crop."""

    name = "tesseract"

    def __init__(self, lang: str = "chi_tra+eng") -> None:
        self.lang = lang
        self._pytesseract = None

    def warm_up(self) -> float:
        t0 = time.perf_counter()
        import pytesseract

        cmd = resolve_tesseract_cmd()
        if not cmd:
            raise FileNotFoundError(
                "tesseract.exe not found in TESSERACT_CMD, PATH, or C:\\Program Files\\Tesseract-OCR."
            )
        pytesseract.pytesseract.tesseract_cmd = cmd
        langs = pytesseract.get_languages(config="")
        for req in self.lang.split("+"):
            if req not in langs:
                raise RuntimeError(
                    f"Tesseract language '{req}' not found. Installed languages: {langs}."
                )
        self._pytesseract = pytesseract
        return time.perf_counter() - t0

    def _recognize_single(self, img_rgb) -> tuple[str, float | None]:
        assert self._pytesseract is not None
        pil_img = Image.fromarray(img_rgb, mode="RGB")
        data = self._pytesseract.image_to_data(
            pil_img,
            lang=self.lang,
            config="--psm 7",
            output_type=self._pytesseract.Output.DICT,
        )
        words: list[str] = []
        confs: list[float] = []
        for txt, conf_raw in zip(data.get("text", []), data.get("conf", [])):
            t = str(txt).strip()
            if not t:
                continue
            words.append(t)
            try:
                c = float(conf_raw)
                if c >= 0:
                    confs.append(c / 100.0)
            except (TypeError, ValueError):
                pass
        raw = " ".join(words).strip()
        cleaned = _RE_CJK_SPACE_CJK.sub("", raw)
        mean_conf = (sum(confs) / len(confs)) if confs else None
        return cleaned, mean_conf

    def recognize_crops(self, crops: list[CropItem]) -> list[CropResult]:
        if self._pytesseract is None:
            self.warm_up()

        results: list[CropResult] = []
        for crop in crops:
            if crop.is_blank or not crop.sub_images_rgb:
                results.append(CropResult(text="", confidence=1.0))
                continue
            parts: list[str] = []
            scores: list[float] = []
            for sub_img in crop.sub_images_rgb:
                txt, conf = self._recognize_single(sub_img)
                if txt:
                    parts.append(txt)
                if conf is not None:
                    scores.append(conf)
            merged = " ".join(parts).strip() if len(parts) > 1 else (parts[0] if parts else "")
            mean_conf = (sum(scores) / len(scores)) if scores else None
            results.append(CropResult(text=merged, confidence=mean_conf))
        return results
