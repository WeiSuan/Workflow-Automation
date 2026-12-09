"""Core unit tests using strictly fictitious data (zero real PII)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from src.localization.roi_templates import map_textboxes_to_fields
from src.postprocess import (
    clean_field_text,
    parse_roc_date,
    postprocess_card_fields,
    validate_taiwan_id_checksum,
)
from src.preprocessing import PREPROCESS_STRATEGIES, apply_preprocess
from src.utils import (
    FieldStatus,
    TextBox,
    assert_no_pii_in_text,
    load_image_bgr,
    mask_card_result,
    mask_field_value,
    save_image_bgr,
    scan_text_for_pii,
)


def test_windows_unicode_image_io(tmp_path: Path) -> None:
    """Verify non-ASCII + mixed half/full-width parentheses filename round-trip on Windows."""
    img = np.full((64, 128, 3), 180, dtype=np.uint8)
    path = tmp_path / "測試樣本(正面）.jpg"
    save_image_bgr(path, img)
    loaded = load_image_bgr(path)
    assert loaded.shape == (64, 128, 3)


def test_taiwan_id_checksum_and_regex() -> None:
    # A123456789 is a well-known valid fictitious Taiwan National ID checksum
    ok, errs = validate_taiwan_id_checksum("A123456789")
    assert ok and errs == []

    # Invalid checksum
    ok, errs = validate_taiwan_id_checksum("A123456788")
    assert not ok and any("checksum" in e for e in errs)

    # ARC resident code 8/9 must be rejected per tightened ^[A-Z][12]\d{8}$
    ok, errs = validate_taiwan_id_checksum("A800000014")
    assert not ok and any("format_mismatch" in e for e in errs)


def test_roc_date_and_leap_year() -> None:
    # ROC 109 = AD 2020 (leap year) -> Feb 29 valid
    dt, errs = parse_roc_date("民國109年2月29日")
    assert dt is not None and dt.year == 2020 and not errs

    # ROC 110 = AD 2021 (non-leap year) -> Feb 29 invalid
    dt, errs = parse_roc_date("民國110年2月29日")
    assert dt is None and errs


def test_postprocess_kerning_parens_and_blank_spouse() -> None:
    assert clean_field_text("name", "陳  大  明") == "陳大明"
    assert clean_field_text("issue_date", "民國110年1月1日（北市）換發") == "民國110年1月1日(北市)換發"

    back_raw = {
        "father": ("陳 金 龍", 0.95),
        "mother": ("林 美 華", 0.94),
        "spouse": ("", None),
        "military_service": ("常兵備役", 0.92),
        "birthplace": ("臺灣省臺北縣", 0.96),
        "address": ("臺北市大安區和平東路 100號", 0.93),
    }
    fields, warnings = postprocess_card_fields("back", back_raw, localized=True)
    assert not warnings
    assert fields["spouse"].status == FieldStatus.BLANK_ON_CARD.value
    assert fields["spouse"].value == ""
    assert fields["name"].status == FieldStatus.NOT_APPLICABLE.value
    assert fields["father"].value == "陳金龍"
    assert fields["address"].value == "臺北市大安區和平東路100號"


def test_postprocess_gender_id_mismatch_and_issue_before_birth() -> None:
    front_raw = {
        "name": ("陳大明", 0.95),
        "birth_date": ("民國90年5月10日", 0.95),
        "gender": ("女", 0.95),  # mismatches A1... (1 = male)
        "id_number": ("A123456789", 0.99),
        "issue_date": ("民國85年1月1日(北市)換發", 0.95),  # before birth_date
    }
    fields, warnings = postprocess_card_fields("front", front_raw, localized=True)
    assert fields["gender"].status == FieldStatus.INVALID.value
    assert fields["issue_date"].status == FieldStatus.INVALID.value
    assert len(warnings) == 2


def test_preprocessing_all_5_strategies() -> None:
    dummy = np.full((60, 180, 3), (180, 210, 230), dtype=np.uint8)
    for strat in PREPROCESS_STRATEGIES:
        out = apply_preprocess(dummy, strat, field_name="id_number")
        assert out.shape == dummy.shape
        assert out.dtype == np.uint8


def test_map_textboxes_to_fields_back_side() -> None:
    w, h = 1028, 648
    boxes = [
        TextBox([[60, 40], [110, 40], [110, 90], [60, 90]], "父", 0.99),
        TextBox([[160, 40], [210, 40], [210, 90], [160, 90]], "陳", 0.98),
        TextBox([[260, 40], [310, 40], [310, 90], [260, 90]], "大", 0.97),
        TextBox([[360, 40], [410, 40], [410, 90], [360, 90]], "海", 0.96),
        TextBox([[505, 40], [555, 40], [555, 90], [505, 90]], "母", 0.99),
        TextBox([[610, 40], [850, 40], [850, 90], [610, 90]], "林美華", 0.95),
        TextBox([[60, 140], [160, 140], [160, 185], [60, 185]], "配偶", 0.99),
        TextBox([[505, 140], [610, 140], [610, 185], [505, 185]], "役別", 0.99),
        TextBox([[640, 140], [820, 140], [820, 185], [640, 185]], "常兵備役", 0.94),
        TextBox([[60, 230], [165, 230], [165, 275], [60, 275]], "出生地", 0.99),
        TextBox([[190, 230], [460, 230], [460, 275], [190, 275]], "臺灣省臺北縣", 0.95),
        TextBox([[60, 340], [165, 340], [165, 395], [60, 395]], "住址", 0.99),
        TextBox([[190, 320], [620, 320], [620, 360], [190, 360]], "臺北市大安區古亭里1鄰", 0.93),
        TextBox([[190, 370], [420, 370], [420, 415], [190, 415]], "和平東路100號", 0.92),
        # Bottom-right green serial must be ignored
        TextBox([[650, 540], [920, 540], [920, 595], [650, 595]], "0123456789", 0.99),
    ]
    mapped = map_textboxes_to_fields(boxes, "back", (h, w))
    assert clean_field_text("father", mapped["father"][0]) == "陳大海"
    assert clean_field_text("mother", mapped["mother"][0]) == "林美華"
    assert mapped["spouse"][0] == ""
    assert clean_field_text("address", mapped["address"][0]) == "臺北市大安區古亭里1鄰和平東路100號"


def test_pii_masking_and_leak_scanner() -> None:
    gt_fake = {
        "front": {
            "fields": {
                "name": "陳大明",
                "birth_date": "民國80年1月1日",
                "gender": "男",
                "id_number": "A123456789",
                "issue_date": "民國110年1月1日(北市)換發",
            }
        },
        "back": {
            "fields": {
                "father": "陳大海",
                "mother": "林美華",
                "spouse": "",
                "military_service": "常兵備役",
                "birthplace": "臺灣省臺北縣",
                "address": "臺北市大安區古亭里1鄰和平東路100號",
            }
        },
    }
    assert mask_field_value("name", "陳大明") == "陳○○"
    assert mask_field_value("id_number", "A123456789") == "A1********"
    assert mask_field_value("birth_date", "民國80年1月1日") == "民國80年○月○日"
    assert mask_field_value("issue_date", "民國110年1月1日(北市)換發") == "民國110年○月○日(北市)換發"
    assert mask_field_value("address", "臺北市大安區古亭里1鄰和平東路100號").startswith("臺北市大安區○")
    assert mask_field_value("gender", "男") == "男"

    sample_result = {
        "fields": {
            "name": {"raw_text": "陳 大 明", "value": "陳大明"},
            "id_number": {"raw_text": "A123456789", "value": "A123456789"},
            "address": {"raw_text": "臺北市大安區古亭里1鄰和平東路100號", "value": "臺北市大安區古亭里1鄰和平東路100號"},
        }
    }
    masked = mask_card_result(sample_result)
    masked_str = str(masked)
    assert scan_text_for_pii(masked_str, gt_fake) == []

    with pytest.raises(ValueError):
        assert_no_pii_in_text("不小心洩漏了和平東路100號", gt_fake)
    with pytest.raises(ValueError):
        assert_no_pii_in_text("誤認字號 B234567890", gt_fake)
