"""Stage 4: Pure-text field cleaning, normalization, and Taiwan National ID domain validation."""

from __future__ import annotations

import datetime
import re
from typing import Any

from src.utils import (
    ALL_FIELDS,
    BACK_FIELDS,
    FIELD_LABELS,
    FRONT_FIELDS,
    OPTIONAL_BLANK_FIELDS,
    FieldResult,
    FieldStatus,
)

# Official Taiwan National ID letter-to-two-digit code mapping
_ID_LETTER_MAP: dict[str, int] = {
    "A": 10, "B": 11, "C": 12, "D": 13, "E": 14, "F": 15, "G": 16, "H": 17,
    "I": 34, "J": 18, "K": 19, "L": 20, "M": 21, "N": 22, "O": 35, "P": 23,
    "Q": 24, "R": 25, "S": 26, "T": 27, "U": 28, "V": 29, "W": 32, "X": 30,
    "Y": 31, "Z": 33,
}

_FULLWIDTH_TRANS = str.maketrans(
    "０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ（）",
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz()",
)

_ID_REGEX = re.compile(r"^[A-Z][12]\d{8}$")
_ROC_DATE_REGEX = re.compile(r"民國\s*(\d{1,3})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")


def to_halfwidth_alnum_parens(text: str) -> str:
    return text.translate(_FULLWIDTH_TRANS)


def validate_taiwan_id_checksum(id_str: str) -> tuple[bool, list[str]]:
    """Validate Taiwan National ID regex ^[A-Z][12]\\d{8}$ and official weighted mod-10 checksum."""
    errors: list[str] = []
    if not _ID_REGEX.match(id_str):
        errors.append("format_mismatch: expected ^[A-Z][12]\\d{8}$")
        return False, errors

    code = _ID_LETTER_MAP[id_str[0]]
    d1, d2 = code // 10, code % 10
    weights = [1, 9, 8, 7, 6, 5, 4, 3, 2, 1, 1]
    digits = [d1, d2] + [int(c) for c in id_str[1:]]
    total = sum(w * d for w, d in zip(weights, digits))
    if total % 10 != 0:
        errors.append("checksum_failed: mod-10 invalid")
        return False, errors
    return True, []


def parse_roc_date(text: str) -> tuple[datetime.date | None, list[str]]:
    """Parse ROC date (民國YYY年MM月DD日) and validate calendar/leap-year via datetime.date."""
    m = _ROC_DATE_REGEX.search(text)
    if not m:
        return None, ["roc_date_format_mismatch"]
    roc_year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    ad_year = roc_year + 1911
    try:
        dt = datetime.date(ad_year, month, day)
    except ValueError as exc:
        return None, [f"invalid_calendar_date: {exc}"]
    if not (1912 <= ad_year <= 2100):
        return None, ["year_out_of_range"]
    return dt, []


def clean_field_text(field_name: str, raw_text: str | None) -> str:
    """Normalize raw OCR output per field without doing any Simplified->Traditional conversion."""
    if not raw_text:
        return ""
    text = to_halfwidth_alnum_parens(raw_text).strip()

    # Strip accidental label prefixes if OCR picked up the printed label edge
    label_prefixes = {
        "name": r"^姓\s*名[:：]?\s*",
        "birth_date": r"^(?:出\s*生\s*)?(?:年\s*月\s*日)?[:：]?\s*",
        "gender": r"^性\s*別[:：]?\s*",
        "id_number": r"^統\s*一\s*編\s*號[:：]?\s*",
        "issue_date": r"^發\s*證\s*日\s*期[:：]?\s*",
        "father": r"^父[:：]?\s*",
        "mother": r"^母[:：]?\s*",
        "spouse": r"^配\s*偶[:：]?\s*",
        "military_service": r"^役\s*別[:：]?\s*",
        "birthplace": r"^出\s*生\s*地[:：]?\s*",
        "address": r"^住\s*址[:：]?\s*",
    }
    if field_name in label_prefixes:
        text = re.sub(label_prefixes[field_name], "", text).strip()

    if field_name in {"name", "father", "mother", "spouse"}:
        # Collapse wide character kerning (e.g., "陳 大 明" -> "陳大明")
        return re.sub(r"\s+", "", text)

    if field_name == "id_number":
        return re.sub(r"\s+", "", text).upper()

    if field_name == "gender":
        compact = re.sub(r"\s+", "", text)
        if "男" in compact:
            return "男"
        if "女" in compact:
            return "女"
        return compact

    if field_name == "birth_date":
        # Remove internal spaces around 民國 / 年 / 月 / 日
        return re.sub(r"\s+", "", text)

    if field_name == "issue_date":
        # Preserve full string (e.g. 民國110年1月1日(北市)換發) with normalized half-width parens
        return re.sub(r"\s+", "", text)

    if field_name in {"military_service", "birthplace", "address"}:
        # Join multi-line address / remove whitespace
        return re.sub(r"\s+", "", text)

    return text


def postprocess_card_fields(
    side: str,
    raw_fields: dict[str, tuple[str | None, float | None]],
    localized: bool,
) -> tuple[dict[str, FieldResult], list[str]]:
    """Build canonical 11-field dict and run Taiwan ID domain validations."""
    active_fields = FRONT_FIELDS if side == "front" else BACK_FIELDS
    results: dict[str, FieldResult] = {}
    warnings: list[str] = []

    parsed_dates: dict[str, datetime.date | None] = {}

    for fname in ALL_FIELDS:
        label = FIELD_LABELS[fname]
        if fname not in active_fields:
            results[fname] = FieldResult(
                label=label,
                raw_text=None,
                value=None,
                status=FieldStatus.NOT_APPLICABLE.value,
                confidence=None,
                validation_errors=[],
            )
            continue

        raw_text, conf = raw_fields.get(fname, (None, None))
        cleaned = clean_field_text(fname, raw_text)

        # Treat ultra-low-confidence guilloché noise on optional blank fields as blank
        if cleaned and fname in OPTIONAL_BLANK_FIELDS and conf is not None and conf < 0.35 and len(cleaned) <= 2:
            cleaned = ""

        if not cleaned:
            if localized and fname in OPTIONAL_BLANK_FIELDS:
                results[fname] = FieldResult(
                    label=label,
                    raw_text=raw_text if raw_text is not None else "",
                    value="",
                    status=FieldStatus.BLANK_ON_CARD.value,
                    confidence=conf,
                    validation_errors=[],
                )
            else:
                results[fname] = FieldResult(
                    label=label,
                    raw_text=raw_text,
                    value=None,
                    status=FieldStatus.OCR_FAILED.value,
                    confidence=conf,
                    validation_errors=["empty_ocr_output"],
                )
            continue

        errors: list[str] = []
        if fname == "id_number":
            _, id_errs = validate_taiwan_id_checksum(cleaned)
            errors.extend(id_errs)
        elif fname == "gender":
            if cleaned not in {"男", "女"}:
                errors.append(f"invalid_gender: {cleaned}")
        elif fname in {"birth_date", "issue_date"}:
            dt, dt_errs = parse_roc_date(cleaned)
            parsed_dates[fname] = dt
            errors.extend(dt_errs)

        status = FieldStatus.INVALID.value if errors else FieldStatus.EXTRACTED.value
        results[fname] = FieldResult(
            label=label,
            raw_text=raw_text,
            value=cleaned,
            status=status,
            confidence=conf,
            validation_errors=errors,
        )

    # Cross-field domain checks (front side)
    if side == "front":
        id_res = results["id_number"]
        gender_res = results["gender"]
        if id_res.value and _ID_REGEX.match(id_res.value) and gender_res.value in {"男", "女"}:
            expected_gender = "男" if id_res.value[1] == "1" else "女"
            if gender_res.value != expected_gender:
                msg = f"gender_id_mismatch: gender={gender_res.value}, id_2nd={id_res.value[1]}"
                gender_res.validation_errors.append(msg)
                gender_res.status = FieldStatus.INVALID.value
                warnings.append(msg)

        b_dt = parsed_dates.get("birth_date")
        i_dt = parsed_dates.get("issue_date")
        if b_dt and i_dt and i_dt <= b_dt:
            msg = f"issue_date_not_after_birth_date: {i_dt} <= {b_dt}"
            results["issue_date"].validation_errors.append(msg)
            results["issue_date"].status = FieldStatus.INVALID.value
            warnings.append(msg)

    return results, warnings
