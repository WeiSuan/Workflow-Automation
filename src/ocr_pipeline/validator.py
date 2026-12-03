"""Deterministic 33-field validation, hard PII redaction, and Simplified Chinese leak checks."""

from __future__ import annotations

import re

from ocr_pipeline.schema import CANONICAL_FIELDS, CropItem

PII_REGEX = re.compile(r"[A-Z][1289A-D]\d{8}")
REDACTED_TOKEN = "[REDACTED_PII]"

MASK_VALUES: frozenset[str] = frozenset({"", "不顯示", "不顯示,不顯示"})

ROC_DATE_RE = re.compile(r"^\d{6,7}$")
YYYYMM_RE = re.compile(r"^\d{6}$")
COUNT_RE = re.compile(r"^\d+\(次\)$")
COUNT_FEE_RE = re.compile(r"^\d+\(次\),\d+\(元\)$")
DISPLACEMENT_RE = re.compile(r"^\d+(\.\d+)?(\s*cc|\(單位[:：]馬力\))$", re.IGNORECASE)

ROC_DATE_FIELDS: frozenset[str] = frozenset({
    "行照有效日",
    "狀態日期",
    "發牌日期",
    "原發照日期",
    "補換照日期",
    "下次定檢日",
    "動保迄日",
    "吊扣迄日",
})

YYYYMM_FIELDS: frozenset[str] = frozenset({"出廠年月"})

COUNT_FIELDS: frozenset[str] = frozenset({
    "動保次數",
    "禁止異動",
    "環保違規",
    "違反強制責任險",
    "違反公路法第75條",
})

COUNT_FEE_FIELDS: frozenset[str] = frozenset({
    "未結案交通違規",
    "欠繳牌照稅",
    "欠繳燃料費",
    "欠繳公路養管費",
})

DISPLACEMENT_FIELDS: frozenset[str] = frozenset({"排氣量"})

# Strictly-Simplified-only characters (excluding shared Traditional chars like 牌/照/停/汽/期/別/台)
STRICT_SIMPLIFIED_CHARS: frozenset[str] = frozenset(
    "缴领无车区销违规险条结税养费厂颜样监换检动辆货电头灯厢"
    "马达丰众运异处报驶补发证号码资显"
)


def detect_simplified_chars(text: str) -> list[str]:
    """Return sorted unique strictly-Simplified characters found in text."""
    found = sorted({ch for ch in text if ch in STRICT_SIMPLIFIED_CHARS})
    return found


def validate_and_redact(
    fields: dict[str, str],
    crops: list[CropItem] | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Redact any PII in memory, then validate all 33 canonical fields."""
    sanitized: dict[str, str] = {}
    warnings: list[str] = []

    crop_by_key = {c.field_key: c for c in (crops or [])}

    for key in CANONICAL_FIELDS:
        raw_val = str(fields.get(key, "")).strip()

        # 1. Hard in-memory PII redaction before any disk write or logging
        if PII_REGEX.search(raw_val):
            raw_val = PII_REGEX.sub(REDACTED_TOKEN, raw_val)
            warnings.append(f"pii_redacted:{key}")

        sanitized[key] = raw_val

        # 2. Blank-cell ink consistency check
        crop = crop_by_key.get(key)
        if crop is not None and not crop.is_blank and raw_val == "":
            warnings.append(f"nonblank_crop_empty_ocr:{key}")

        # 3. Simplified Chinese leakage check
        simp = detect_simplified_chars(raw_val)
        if simp:
            warnings.append(f"simplified_leak:{key}:{''.join(simp)}")

        # 4. Field-specific format checks (all allow empty or masked values)
        if raw_val in MASK_VALUES:
            continue

        if key in ROC_DATE_FIELDS and not ROC_DATE_RE.match(raw_val):
            warnings.append(f"invalid_roc_date:{key}={raw_val}")
        elif key in YYYYMM_FIELDS and not YYYYMM_RE.match(raw_val):
            warnings.append(f"invalid_yyyymm:{key}={raw_val}")
        elif key in COUNT_FIELDS and not COUNT_RE.match(raw_val):
            warnings.append(f"invalid_count:{key}={raw_val}")
        elif key in COUNT_FEE_FIELDS and not COUNT_FEE_RE.match(raw_val):
            warnings.append(f"invalid_count_fee:{key}={raw_val}")
        elif key in DISPLACEMENT_FIELDS and not DISPLACEMENT_RE.match(raw_val):
            warnings.append(f"invalid_displacement:{key}={raw_val}")

    return sanitized, warnings
