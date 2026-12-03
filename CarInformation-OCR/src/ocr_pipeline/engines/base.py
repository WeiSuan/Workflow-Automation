"""OCR engine base interface and CPU thread-pinning helper."""

from __future__ import annotations

import os
from abc import ABC, abstractmethod

from ocr_pipeline.schema import CropItem, CropResult


def pin_cpu_threads(threads: int = 1) -> None:
    """Pin BLAS/OpenMP/ONNX thread env vars (call before importing numpy/onnxruntime)."""
    val = str(max(1, int(threads)))
    for var in (
        "OMP_NUM_THREADS",
        "MKL_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
        "ORT_INTRA_OP_NUM_THREADS",
        "ORT_INTER_OP_NUM_THREADS",
    ):
        os.environ[var] = val


class OcrEngine(ABC):
    """Unified in-process interface for pluggable pure-CPU OCR engines."""

    name: str = "base"

    @abstractmethod
    def warm_up(self) -> float:
        """Validate host prerequisites, load model, and return cold-start seconds."""

    @abstractmethod
    def recognize_crops(self, crops: list[CropItem]) -> list[CropResult]:
        """Recognize text for each CropItem in order (blank items return empty string)."""
