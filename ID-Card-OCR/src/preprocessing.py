"""Stage 2: Post-localization OCR photometric preprocessing strategies (5 variants)."""

from __future__ import annotations

import cv2
import numpy as np

PREPROCESS_STRATEGIES = [
    "raw",
    "clahe_lab",
    "denoise_sharpen",
    "adaptive_binarize",
    "field_chromatic",
]

GLOBAL_PREPROCESS_STRATEGIES = [
    "raw",
    "clahe_lab",
    "denoise_sharpen",
    "adaptive_binarize",
]


def _clahe_lab(image_bgr: np.ndarray) -> np.ndarray:
    lab = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    l_eq = clahe.apply(l_ch)
    return cv2.cvtColor(cv2.merge([l_eq, a_ch, b_ch]), cv2.COLOR_LAB2BGR)


def _denoise_sharpen(image_bgr: np.ndarray) -> np.ndarray:
    denoised = cv2.bilateralFilter(image_bgr, d=5, sigmaColor=45, sigmaSpace=45)
    blurred = cv2.GaussianBlur(denoised, (0, 0), sigmaX=1.2)
    sharpened = cv2.addWeighted(denoised, 1.45, blurred, -0.45, 0)
    return sharpened


def _adaptive_binarize(image_bgr: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    binary = cv2.adaptiveThreshold(
        blur,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        25,
        10,
    )
    return cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR)


def _field_chromatic(image_bgr: np.ndarray, field_name: str | None) -> np.ndarray:
    """Field-aware chromatic channel extraction (ROI mode only).

    - Red-ink `id_number`: use CIELAB `a*` (red-green axis) inverted + green channel
      so red ink becomes high-contrast dark text while suppressing warm yellow guilloché.
    - Black-ink CJK fields: use Red channel (suppresses warm yellow/red security pattern
      while keeping black ink dark) with gentle CLAHE.
    """
    if field_name == "id_number":
        lab = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2LAB)
        _, a_ch, _ = cv2.split(lab)
        # Red ink has high a* (>128). Invert so red ink -> dark, background -> light.
        a_norm = cv2.normalize(a_ch, None, 0, 255, cv2.NORM_MINMAX)
        inv_a = 255 - a_norm
        # Blend with green channel where red ink is also dark
        _, g_ch, _ = cv2.split(image_bgr)
        blended = cv2.addWeighted(inv_a, 0.65, g_ch, 0.35, 0)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        enhanced = clahe.apply(blended)
        return cv2.cvtColor(enhanced, cv2.COLOR_GRAY2BGR)

    # Black-ink Chinese fields: Red channel suppresses warm yellow/pink anti-counterfeit pattern
    _, _, r_ch = cv2.split(image_bgr)
    clahe = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8))
    enhanced = clahe.apply(r_ch)
    return cv2.cvtColor(enhanced, cv2.COLOR_GRAY2BGR)


def apply_preprocess(
    image_bgr: np.ndarray,
    strategy: str,
    field_name: str | None = None,
) -> np.ndarray:
    """Apply one of the 5 preprocessing strategies to a rectified card or field ROI."""
    if strategy == "raw":
        return image_bgr.copy()
    if strategy == "clahe_lab":
        return _clahe_lab(image_bgr)
    if strategy == "denoise_sharpen":
        return _denoise_sharpen(image_bgr)
    if strategy == "adaptive_binarize":
        return _adaptive_binarize(image_bgr)
    if strategy == "field_chromatic":
        return _field_chromatic(image_bgr, field_name=field_name)
    raise ValueError(f"Unknown preprocessing strategy: {strategy}")
