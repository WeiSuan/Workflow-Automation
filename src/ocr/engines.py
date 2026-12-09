"""4 local offline Traditional-Chinese OCR engines with uniform lifecycle and CPU guards."""

from __future__ import annotations

import os
import shutil
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from src.localization.roi_templates import _sort_boxes_reading_order
from src.utils import MODELS_DIR, TextBox, bgr_to_pil, ensure_ascii_tempdir, resize_max_side

OCR_ENGINE_IDS = ["rapidocr", "paddleocr", "tesseract", "easyocr"]


def apply_cpu_thread_env(num_threads: int = 2) -> dict[str, str]:
    """Return and apply uniform CPU thread environment caps (must run before numeric imports)."""
    env_vars = {
        "OMP_NUM_THREADS": str(num_threads),
        "OMP_THREAD_LIMIT": str(num_threads),
        "MKL_NUM_THREADS": str(num_threads),
        "OPENBLAS_NUM_THREADS": str(num_threads),
        "VECLIB_MAXIMUM_THREADS": str(num_threads),
        "NUMEXPR_NUM_THREADS": str(num_threads),
    }
    for k, v in env_vars.items():
        os.environ[k] = v
    return env_vars


def find_tesseract_binary() -> str:
    """Locate Windows tesseract.exe binary."""
    env_cmd = os.environ.get("TESSERACT_CMD")
    if env_cmd and Path(env_cmd).exists():
        return env_cmd
    which = shutil.which("tesseract")
    if which:
        return which
    candidates = [
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
        Path.home() / "AppData" / "Local" / "Programs" / "Tesseract-OCR" / "tesseract.exe",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    raise FileNotFoundError(
        "tesseract.exe not found. Install UB-Mannheim Tesseract 5.x or set TESSERACT_CMD."
    )


class BaseOCREngine(ABC):
    engine_id: str = ""

    @abstractmethod
    def load(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def predict_crop(self, image_bgr: np.ndarray, field_name: str) -> tuple[str, float]:
        """Recognize a single field ROI crop. Skips detection for single-line fields; keeps detection for multi-line address."""
        raise NotImplementedError

    @abstractmethod
    def predict_full(self, image_bgr: np.ndarray, max_side: int = 1600) -> list[TextBox]:
        """Detect and recognize all text boxes on a full card image (downscaled to max_side)."""
        raise NotImplementedError

    def close(self) -> None:
        return None


class RapidOCREngine(BaseOCREngine):
    engine_id = "rapidocr"

    def __init__(self, models_dir: Path | None = None) -> None:
        self.models_dir = (models_dir or (MODELS_DIR / "rapidocr")).resolve()
        self._engine: Any = None

    def load(self) -> None:
        from rapidocr_onnxruntime import RapidOCR

        det_path = self.models_dir / "ch_PP-OCRv4_det_infer.onnx"
        rec_path = self.models_dir / "chinese_cht_PP-OCRv3_rec_infer.onnx"
        keys_path = self.models_dir / "chinese_cht_dict.txt"
        cls_path = self.models_dir / "ch_ppocr_mobile_v2.0_cls_infer.onnx"

        missing = [str(p) for p in (det_path, rec_path, keys_path, cls_path) if not p.exists()]
        if missing:
            raise FileNotFoundError(f"RapidOCR offline weights missing: {missing}. Run scripts/setup_models.py.")

        self._engine = RapidOCR(
            det_model_path=str(det_path),
            rec_model_path=str(rec_path),
            rec_keys_path=str(keys_path),
            cls_model_path=str(cls_path),
            intra_op_num_threads=2,
            inter_op_num_threads=1,
        )

    def predict_crop(self, image_bgr: np.ndarray, field_name: str) -> tuple[str, float]:
        if self._engine is None:
            self.load()
        if field_name == "address":
            # Multi-line address: keep detection enabled inside ROI and sort reading order
            result, _ = self._engine(image_bgr, use_det=True, use_cls=False, use_rec=True)
            if not result:
                return "", 0.0
            boxes = [
                TextBox(polygon=[[float(p[0]), float(p[1])] for p in r[0]], text=str(r[1]), confidence=float(r[2]))
                for r in result
            ]
            ordered = _sort_boxes_reading_order(boxes, multiline=True)
            text = "".join(b.text.strip() for b in ordered)
            conf = sum(b.confidence for b in ordered) / len(ordered)
            return text, round(conf, 4)

        # Single-line ROI: skip detection for speed & accuracy
        result, _ = self._engine(image_bgr, use_det=False, use_cls=False, use_rec=True)
        if not result:
            return "", 0.0
        # When use_det=False, rapidocr returns [[text, score]]
        first = result[0]
        if len(first) == 2:
            return str(first[0]).strip(), round(float(first[1]), 4)
        return str(first[1]).strip(), round(float(first[2]), 4)

    def predict_full(self, image_bgr: np.ndarray, max_side: int = 1600) -> list[TextBox]:
        if self._engine is None:
            self.load()
        resized, scale = resize_max_side(image_bgr, max_side=max_side)
        result, _ = self._engine(resized, use_det=True, use_cls=False, use_rec=True)
        if not result:
            return []
        inv = 1.0 / scale
        boxes: list[TextBox] = []
        for item in result:
            poly = [[float(p[0]) * inv, float(p[1]) * inv] for p in item[0]]
            boxes.append(TextBox(polygon=poly, text=str(item[1]), confidence=float(item[2])))
        return boxes

    def close(self) -> None:
        self._engine = None


class PaddleOCREngine(BaseOCREngine):
    engine_id = "paddleocr"

    def __init__(self, models_dir: Path | None = None) -> None:
        self.models_dir = (models_dir or (MODELS_DIR / "paddleocr")).resolve()
        self._ocr: Any = None

    def load(self) -> None:
        from paddleocr import PaddleOCR

        det_dir = self.models_dir / "det"
        rec_dir = self.models_dir / "rec"
        cls_dir = self.models_dir / "cls"
        dict_path = self.models_dir / "chinese_cht_dict.txt"

        missing = [str(p) for p in (det_dir, rec_dir, cls_dir, dict_path) if not p.exists()]
        if missing:
            raise FileNotFoundError(f"PaddleOCR offline weights missing: {missing}. Run scripts/setup_models.py.")

        self._ocr = PaddleOCR(
            lang="chinese_cht",
            use_gpu=False,
            enable_mkldnn=False,
            use_angle_cls=False,
            show_log=False,
            det_model_dir=str(det_dir),
            rec_model_dir=str(rec_dir),
            cls_model_dir=str(cls_dir),
            rec_char_dict_path=str(dict_path),
            cpu_threads=2,
        )

    def predict_crop(self, image_bgr: np.ndarray, field_name: str) -> tuple[str, float]:
        if self._ocr is None:
            self.load()
        if field_name == "address":
            res = self._ocr.ocr(image_bgr, det=True, rec=True, cls=False)
            if not res or not res[0]:
                return "", 0.0
            boxes = [
                TextBox(
                    polygon=[[float(p[0]), float(p[1])] for p in line[0]],
                    text=str(line[1][0]),
                    confidence=float(line[1][1]),
                )
                for line in res[0]
            ]
            ordered = _sort_boxes_reading_order(boxes, multiline=True)
            text = "".join(b.text.strip() for b in ordered)
            conf = sum(b.confidence for b in ordered) / len(ordered)
            return text, round(conf, 4)

        res = self._ocr.ocr(image_bgr, det=False, rec=True, cls=False)
        if not res or not res[0]:
            return "", 0.0
        item = res[0][0]
        return str(item[0]).strip(), round(float(item[1]), 4)

    def predict_full(self, image_bgr: np.ndarray, max_side: int = 1600) -> list[TextBox]:
        if self._ocr is None:
            self.load()
        resized, scale = resize_max_side(image_bgr, max_side=max_side)
        res = self._ocr.ocr(resized, det=True, rec=True, cls=False)
        if not res or not res[0]:
            return []
        inv = 1.0 / scale
        boxes: list[TextBox] = []
        for line in res[0]:
            poly = [[float(p[0]) * inv, float(p[1]) * inv] for p in line[0]]
            boxes.append(TextBox(polygon=poly, text=str(line[1][0]), confidence=float(line[1][1])))
        return boxes

    def close(self) -> None:
        self._ocr = None


class TesseractOCREngine(BaseOCREngine):
    engine_id = "tesseract"

    def __init__(self, tessdata_dir: Path | None = None) -> None:
        self.tessdata_dir = (tessdata_dir or (MODELS_DIR / "tessdata")).resolve()
        self._pytesseract: Any = None
        self._api_chi: Any = None
        self._api_eng: Any = None
        self._use_tesserocr: bool = False

    def load(self) -> None:
        chi_tra = self.tessdata_dir / "chi_tra.traineddata"
        eng = self.tessdata_dir / "eng.traineddata"
        if not chi_tra.exists() or not eng.exists():
            raise FileNotFoundError(
                f"Tesseract traineddata missing in {self.tessdata_dir}. Run scripts/setup_models.py."
            )

        os.environ["TESSDATA_PREFIX"] = str(self.tessdata_dir)
        os.environ["OMP_THREAD_LIMIT"] = "2"

        # Prefer in-process tesserocr (Tesseract 5.5 C++ binding: no external installer, accurate peak_wset)
        try:
            import tesserocr

            self._api_chi = tesserocr.PyTessBaseAPI(
                path=str(self.tessdata_dir),
                lang="chi_tra+eng",
                psm=tesserocr.PSM.SINGLE_LINE,
            )
            self._api_eng = tesserocr.PyTessBaseAPI(
                path=str(self.tessdata_dir),
                lang="eng",
                psm=tesserocr.PSM.SINGLE_LINE,
            )
            self._api_eng.SetVariable("tessedit_char_whitelist", "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
            self._use_tesserocr = True
            return
        except ImportError:
            pass

        import pytesseract

        ensure_ascii_tempdir()
        tess_cmd = find_tesseract_binary()
        pytesseract.pytesseract.tesseract_cmd = tess_cmd
        self._pytesseract = pytesseract
        self._use_tesserocr = False

    def predict_crop(self, image_bgr: np.ndarray, field_name: str) -> tuple[str, float]:
        if not self._use_tesserocr and self._pytesseract is None:
            self.load()
        pil_img = bgr_to_pil(image_bgr)

        if self._use_tesserocr:
            import tesserocr

            if field_name == "id_number":
                api = self._api_eng
                api.SetPageSegMode(tesserocr.PSM.SINGLE_LINE)
            elif field_name == "address":
                api = self._api_chi
                api.SetPageSegMode(tesserocr.PSM.SINGLE_BLOCK)
            else:
                api = self._api_chi
                api.SetPageSegMode(tesserocr.PSM.SINGLE_LINE)

            api.SetImage(pil_img)
            text = (api.GetUTF8Text() or "").strip()
            text = " ".join(text.splitlines()).strip()
            conf = float(api.MeanTextConf()) / 100.0 if text else 0.0
            return text, round(max(0.0, min(1.0, conf)), 4)

        if field_name == "id_number":
            lang = "eng"
            cfg = "--psm 7 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        elif field_name == "address":
            lang = "chi_tra+eng"
            cfg = "--psm 6"
        else:
            lang = "chi_tra+eng"
            cfg = "--psm 7"

        data = self._pytesseract.image_to_data(
            pil_img,
            lang=lang,
            config=cfg,
            output_type=self._pytesseract.Output.DICT,
        )
        words: list[str] = []
        confs: list[float] = []
        for txt, conf_raw in zip(data.get("text", []), data.get("conf", [])):
            t = str(txt).strip()
            try:
                c = float(conf_raw)
            except (TypeError, ValueError):
                c = -1.0
            if t and c >= 0:
                words.append(t)
                confs.append(c / 100.0)
        if not words:
            return "", 0.0
        return " ".join(words), round(sum(confs) / len(confs), 4)

    def predict_full(self, image_bgr: np.ndarray, max_side: int = 1600) -> list[TextBox]:
        if not self._use_tesserocr and self._pytesseract is None:
            self.load()
        resized, scale = resize_max_side(image_bgr, max_side=max_side)
        pil_img = bgr_to_pil(resized)
        inv = 1.0 / scale

        if self._use_tesserocr:
            import tesserocr

            api = self._api_chi
            api.SetPageSegMode(tesserocr.PSM.SINGLE_BLOCK)
            api.SetImage(pil_img)
            api.Recognize()
            ri = api.GetIterator()
            level = tesserocr.RIL.TEXTLINE
            boxes: list[TextBox] = []
            if ri is not None:
                for r in tesserocr.iterate_level(ri, level):
                    txt = (r.GetUTF8Text(level) or "").strip()
                    if not txt:
                        continue
                    bbox = r.BoundingBox(level)
                    if not bbox:
                        continue
                    x1, y1, x2, y2 = bbox
                    conf = max(0.0, min(1.0, float(r.Confidence(level)) / 100.0))
                    poly = [[x1 * inv, y1 * inv], [x2 * inv, y1 * inv], [x2 * inv, y2 * inv], [x1 * inv, y2 * inv]]
                    boxes.append(TextBox(polygon=poly, text=txt, confidence=round(conf, 4)))
            return boxes

        data = self._pytesseract.image_to_data(
            pil_img,
            lang="chi_tra+eng",
            config="--psm 6",
            output_type=self._pytesseract.Output.DICT,
        )
        boxes = []
        n = len(data.get("text", []))
        for i in range(n):
            t = str(data["text"][i]).strip()
            try:
                c = float(data["conf"][i])
            except (TypeError, ValueError):
                c = -1.0
            if not t or c < 0:
                continue
            x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
            poly = [
                [x * inv, y * inv],
                [(x + w) * inv, y * inv],
                [(x + w) * inv, (y + h) * inv],
                [x * inv, (y + h) * inv],
            ]
            boxes.append(TextBox(polygon=poly, text=t, confidence=round(c / 100.0, 4)))
        return boxes

    def close(self) -> None:
        if self._api_chi is not None:
            self._api_chi.End()
            self._api_chi = None
        if self._api_eng is not None:
            self._api_eng.End()
            self._api_eng = None
        self._pytesseract = None


class EasyOCREngine(BaseOCREngine):
    engine_id = "easyocr"

    def __init__(self, models_dir: Path | None = None) -> None:
        self.models_dir = (models_dir or (MODELS_DIR / "easyocr")).resolve()
        self._reader: Any = None

    def load(self) -> None:
        import torch
        import easyocr

        torch.set_num_threads(2)
        det_w = self.models_dir / "craft_mlt_25k.pth"
        rec_w = self.models_dir / "chinese.pth"
        if not det_w.exists() or not rec_w.exists():
            raise FileNotFoundError(
                f"EasyOCR offline weights missing in {self.models_dir} "
                f"(expected craft_mlt_25k.pth and chinese.pth). Run scripts/setup_models.py."
            )

        self._reader = easyocr.Reader(
            ["ch_tra", "en"],
            gpu=False,
            download_enabled=False,
            model_storage_directory=str(self.models_dir),
            verbose=False,
        )

    def predict_crop(self, image_bgr: np.ndarray, field_name: str) -> tuple[str, float]:
        if self._reader is None:
            self.load()
        img_rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
        if field_name == "address":
            res = self._reader.readtext(img_rgb, detail=1)
            if not res:
                return "", 0.0
            boxes = [
                TextBox(
                    polygon=[[float(p[0]), float(p[1])] for p in r[0]],
                    text=str(r[1]),
                    confidence=float(r[2]),
                )
                for r in res
            ]
            ordered = _sort_boxes_reading_order(boxes, multiline=True)
            text = "".join(b.text.strip() for b in ordered)
            conf = sum(b.confidence for b in ordered) / len(ordered)
            return text, round(conf, 4)

        # Single-line ROI: skip CRAFT detection via recognize()
        res = self._reader.recognize(img_rgb, detail=1)
        if not res:
            return "", 0.0
        item = res[0]
        return str(item[1]).strip(), round(float(item[2]), 4)

    def predict_full(self, image_bgr: np.ndarray, max_side: int = 1600) -> list[TextBox]:
        if self._reader is None:
            self.load()
        resized, scale = resize_max_side(image_bgr, max_side=max_side)
        img_rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
        res = self._reader.readtext(img_rgb, detail=1)
        if not res:
            return []
        inv = 1.0 / scale
        boxes: list[TextBox] = []
        for poly_raw, text, conf in res:
            poly = [[float(p[0]) * inv, float(p[1]) * inv] for p in poly_raw]
            boxes.append(TextBox(polygon=poly, text=str(text), confidence=round(float(conf), 4)))
        return boxes

    def close(self) -> None:
        self._reader = None


def build_ocr_engine(engine_id: str) -> BaseOCREngine:
    if engine_id == "rapidocr":
        return RapidOCREngine()
    if engine_id == "paddleocr":
        return PaddleOCREngine()
    if engine_id == "tesseract":
        return TesseractOCREngine()
    if engine_id == "easyocr":
        return EasyOCREngine()
    raise ValueError(f"Unknown OCR engine: {engine_id}")
