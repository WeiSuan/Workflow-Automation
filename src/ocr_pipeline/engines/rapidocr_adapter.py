"""RapidOCR ONNX adapter (PP-OCRv4 rec-only + OpenCC s2tw + punctuation normalization)."""

from __future__ import annotations

import time
from pathlib import Path

from ocr_pipeline.engines.base import OcrEngine
from ocr_pipeline.schema import CropItem, CropResult

_PUNCT_TRANS = str.maketrans({
    "（": "(",
    "）": ")",
    "，": ",",
    "：": ":",
    "　": " ",
})


class RapidOcrEngine(OcrEngine):
    """RapidOCR ONNX Runtime recognition-only engine (PP-OCRv4 + OpenCC s2tw)."""

    name = "rapidocr"

    def __init__(
        self,
        threads: int = 1,
        rec_model_path: Path | None = None,
        rec_keys_path: Path | None = None,
    ) -> None:
        self.threads = max(1, int(threads))
        self.rec_model_path = Path(rec_model_path) if rec_model_path else None
        self.rec_keys_path = Path(rec_keys_path) if rec_keys_path else None
        self._engine = None
        self._cc = None

    def warm_up(self) -> float:
        t0 = time.perf_counter()
        from opencc import OpenCC
        from rapidocr_onnxruntime import RapidOCR

        kwargs: dict = {
            "use_det": False,
            "use_cls": False,
            "use_rec": True,
            "intra_op_num_threads": self.threads,
            "inter_op_num_threads": 1,
        }
        if self.rec_model_path is not None and self.rec_keys_path is not None:
            kwargs["rec_model_path"] = str(self.rec_model_path)
            kwargs["rec_keys_path"] = str(self.rec_keys_path)

        self._engine = RapidOCR(**kwargs)
        self._cc = OpenCC("s2tw")
        return time.perf_counter() - t0

    def _normalize_text(self, text: str) -> str:
        s = text.strip().translate(_PUNCT_TRANS)
        if self._cc is not None and s:
            s = self._cc.convert(s)
        return s.strip()

    def _recognize_single(self, img_rgb) -> tuple[str, float | None]:
        assert self._engine is not None, "Call warm_up() before recognize_crops()."
        res, _ = self._engine(img_rgb, use_det=False, use_cls=False, use_rec=True)
        if not res:
            return "", None
        first = res[0]
        if isinstance(first, (list, tuple)):
            if len(first) == 2:
                return self._normalize_text(str(first[0])), float(first[1])
            if len(first) >= 3:
                return self._normalize_text(str(first[1])), float(first[2])
        return self._normalize_text(str(first)), None

    def recognize_crops(self, crops: list[CropItem]) -> list[CropResult]:
        if self._engine is None:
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
