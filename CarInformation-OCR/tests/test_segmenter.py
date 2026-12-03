"""Unit tests for magic-byte image discovery, Unicode loading, and fail-closed segmentation."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from ocr_pipeline.image_io import discover_images, load_rgb_image
from ocr_pipeline.segmenter import LabelTemplateBank, PiiBoundaryError, extract_field_crops

ROOT = Path(__file__).resolve().parents[1]
CAR_DATA = ROOT / "CarData"


def _require_car_data() -> list[Path]:
    if not CAR_DATA.exists():
        pytest.skip("Local CarData directory not present (excluded from git)")
    imgs = discover_images(CAR_DATA)
    if not imgs:
        pytest.skip("No images found in local CarData directory")
    return imgs


def test_segmenter_all_local_car_data_images_zero_warnings() -> None:
    imgs = _require_car_data()
    templates = LabelTemplateBank.load()
    for p in imgs:
        rgb = load_rgb_image(p)
        crops, warnings = extract_field_crops(rgb, templates)
        assert warnings == [], f"Unexpected warnings on {p.name}: {warnings}"
        assert len(crops) in (31, 32), f"Unexpected crop count {len(crops)} on {p.name}"
        assert len({c.field_key for c in crops}) == len(crops), f"Duplicate keys on {p.name}"


def test_segmenter_fail_closed_on_missing_pii_boundary() -> None:
    templates = LabelTemplateBank.load()
    blank_img = np.full((200, 500, 3), 255, dtype=np.uint8)
    with pytest.raises(PiiBoundaryError):
        extract_field_crops(blank_img, templates)
