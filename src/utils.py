"""Windows UTF-8-safe image I/O, canonical 11-field schema, PII masking & plaintext leak scanner."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = PROJECT_ROOT / "models"
OUTPUTS_DIR = PROJECT_ROOT / "outputs"

CANONICAL_WIDTH = 1028
CANONICAL_HEIGHT = 648
ID1_ASPECT_RATIO = 85.6 / 53.98  # ~1.5858

FRONT_FIELDS = ["name", "birth_date", "gender", "id_number", "issue_date"]
BACK_FIELDS = ["father", "mother", "spouse", "military_service", "birthplace", "address"]
ALL_FIELDS = FRONT_FIELDS + BACK_FIELDS
OPTIONAL_BLANK_FIELDS = {"spouse", "military_service"}

FIELD_LABELS: dict[str, str] = {
    "name": "姓名",
    "birth_date": "出生年月日",
    "gender": "性別",
    "id_number": "統一編號",
    "issue_date": "發證日期",
    "father": "父",
    "mother": "母",
    "spouse": "配偶",
    "military_service": "役別",
    "birthplace": "出生地",
    "address": "住址",
}

SENSITIVE_FIELDS = {"name", "birth_date", "id_number", "issue_date", "father", "mother", "spouse", "address"}


class FieldStatus(str, Enum):
    EXTRACTED = "extracted"
    BLANK_ON_CARD = "blank_on_card"
    OCR_FAILED = "ocr_failed"
    INVALID = "invalid"
    NOT_APPLICABLE = "not_applicable"


@dataclass
class TextBox:
    polygon: list[list[float]]  # [[x1,y1],[x2,y2],[x3,y3],[x4,y4]]
    text: str
    confidence: float

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        xs = [p[0] for p in self.polygon]
        ys = [p[1] for p in self.polygon]
        return (min(xs), min(ys), max(xs), max(ys))

    @property
    def center(self) -> tuple[float, float]:
        x1, y1, x2, y2 = self.bbox
        return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "polygon": [[round(float(x), 2), round(float(y), 2)] for x, y in self.polygon],
            "text": self.text,
            "confidence": round(float(self.confidence), 4),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TextBox":
        return cls(
            polygon=[[float(p[0]), float(p[1])] for p in data["polygon"]],
            text=str(data.get("text", "")),
            confidence=float(data.get("confidence", 0.0)),
        )


@dataclass
class FieldResult:
    label: str
    raw_text: str | None
    value: str | None
    status: str
    confidence: float | None
    validation_errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CardOCRResult:
    image_path: str
    card_side: str
    pipeline: dict[str, str]
    localized: bool
    timing_ms: dict[str, float]
    peak_wset_mb: float | None
    fields: dict[str, FieldResult]
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "image_path": self.image_path,
            "card_side": self.card_side,
            "pipeline": self.pipeline,
            "localized": self.localized,
            "timing_ms": {k: round(float(v), 2) for k, v in self.timing_ms.items()},
            "peak_wset_mb": round(float(self.peak_wset_mb), 2) if self.peak_wset_mb is not None else None,
            "fields": {k: v.to_dict() for k, v in self.fields.items()},
            "warnings": self.warnings,
        }


# ---------------------------------------------------------------------------
# Windows UTF-8-safe Image I/O
# ---------------------------------------------------------------------------

def load_image_bgr(path: str | Path) -> np.ndarray:
    """Read an image on Windows safely even when the path contains CJK / full-width chars."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Image not found: {p}")
    data = np.fromfile(str(p), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"Failed to decode image: {p}")
    return img


def save_image_bgr(path: str | Path, image_bgr: np.ndarray) -> Path:
    """Write an image on Windows safely even when the path contains non-ASCII characters."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ext = p.suffix.lower() or ".png"
    ok, buf = cv2.imencode(ext, image_bgr)
    if not ok:
        raise ValueError(f"Failed to encode image for path: {p}")
    buf.tofile(str(p))
    return p


def bgr_to_pil(image_bgr: np.ndarray) -> Image.Image:
    """Convert OpenCV BGR ndarray to PIL RGB Image."""
    if image_bgr.ndim == 2:
        return Image.fromarray(image_bgr)
    return Image.fromarray(cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB))


def ensure_ascii_tempdir() -> Path:
    """Create and bind a pure-ASCII temp directory for pytesseract on Windows."""
    tmp_dir = OUTPUTS_DIR / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_str = str(tmp_dir.resolve())
    tempfile.tempdir = tmp_str
    os.environ["TEMP"] = tmp_str
    os.environ["TMP"] = tmp_str
    return tmp_dir


def resize_max_side(image_bgr: np.ndarray, max_side: int = 1600) -> tuple[np.ndarray, float]:
    """Downscale image if max(H, W) > max_side, returning (resized_img, scale_factor)."""
    h, w = image_bgr.shape[:2]
    longest = max(h, w)
    if longest <= max_side:
        return image_bgr, 1.0
    scale = max_side / float(longest)
    resized = cv2.resize(image_bgr, (int(round(w * scale)), int(round(h * scale))), interpolation=cv2.INTER_AREA)
    return resized, scale


# ---------------------------------------------------------------------------
# Key-Based Mandatory PII Masking
# ---------------------------------------------------------------------------

def mask_name(text: str | None) -> str | None:
    if text is None:
        return None
    cleaned = re.sub(r"\s+", "", text)
    if not cleaned:
        return ""
    if len(cleaned) == 1:
        return "○"
    return cleaned[0] + "○" * (len(cleaned) - 1)


def mask_id_number(text: str | None) -> str | None:
    if text is None:
        return None
    cleaned = re.sub(r"\s+", "", text)
    if not cleaned:
        return ""
    if len(cleaned) <= 2:
        return "*" * len(cleaned)
    return cleaned[:2] + "*" * (len(cleaned) - 2)


def mask_date(text: str | None) -> str | None:
    """Mask month and day as ○月○日 while preserving ROC year and issuing office/type."""
    if text is None:
        return None
    if not text.strip():
        return ""
    # Replace month & day digits even with spaces
    masked = re.sub(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日", "○月○日", text)
    if masked == text:
        # Fallback if OCR mangled 月/日: mask any trailing numeric sequences after first 2-3 digit year
        parts = re.split(r"(\d+)", text)
        digit_groups = 0
        out = []
        for part in parts:
            if part.isdigit():
                digit_groups += 1
                out.append(part if digit_groups == 1 else "○")
            else:
                out.append(part)
        masked = "".join(out)
    return masked


def mask_address(text: str | None) -> str | None:
    """Keep county/city and township/district; mask neighborhood/street/number as ○."""
    if text is None:
        return None
    cleaned = re.sub(r"\s+", "", text)
    if not cleaned:
        return ""
    m = re.match(r"^([\u4e00-\u9fff]{2,3}[縣市][\u4e00-\u9fff]{1,4}[鄉鎮市區])(.*)$", cleaned)
    if m:
        prefix, rest = m.group(1), m.group(2)
        return prefix + ("○" * min(max(len(rest), 4), 10) if rest else "")
    # Fallback: if OCR clipped county/city prefix, mask entire string to prevent leaking neighborhood/street
    return "○" * min(max(len(cleaned), 4), 10)


def mask_field_value(field_name: str, text: str | None) -> str | None:
    if text is None:
        return None
    if field_name in {"name", "father", "mother", "spouse"}:
        return mask_name(text)
    if field_name == "id_number":
        return mask_id_number(text)
    if field_name in {"birth_date", "issue_date"}:
        return mask_date(text)
    if field_name == "address":
        return mask_address(text)
    # gender, military_service, birthplace retained verbatim
    return text


def mask_card_result(result_dict: dict[str, Any]) -> dict[str, Any]:
    """Return a deep-copied result dict with mandatory key-based masking on both raw_text and value."""
    cloned = json.loads(json.dumps(result_dict, ensure_ascii=False))
    fields = cloned.get("fields", {})
    for fname, fdata in fields.items():
        if isinstance(fdata, dict):
            fdata["raw_text"] = mask_field_value(fname, fdata.get("raw_text"))
            fdata["value"] = mask_field_value(fname, fdata.get("value"))
    return cloned


# ---------------------------------------------------------------------------
# Plaintext PII Leak Scanner
# ---------------------------------------------------------------------------

ID_PATTERN_REGEX = re.compile(r"[A-Z][12]\d{8}")


def _extract_pii_tokens(gt_dict: dict[str, Any]) -> list[tuple[str, str]]:
    """Extract full sensitive strings and high-risk substrings from ground_truth.local.json."""
    tokens: list[tuple[str, str]] = []
    for side in ("front", "back"):
        side_data = gt_dict.get(side, {})
        fields = side_data.get("fields", {})
        for fname in SENSITIVE_FIELDS:
            val = fields.get(fname)
            if not val or not isinstance(val, str):
                continue
            compact = re.sub(r"\s+", "", val)
            if not compact:
                continue
            tokens.append((f"{side}.{fname}.full", compact))
            if fname in {"name", "father", "mother", "spouse"} and len(compact) >= 3:
                # Given name (last 2 chars)
                tokens.append((f"{side}.{fname}.given", compact[1:]))
            elif fname == "address":
                m = re.match(r"^([\u4e00-\u9fff]{2,3}[縣市][\u4e00-\u9fff]{1,4}[鄉鎮市區])(.+)$", compact)
                if m:
                    rest = m.group(2)
                    if len(rest) >= 3:
                        tokens.append((f"{side}.address.detail", rest))
                    # Street / road / number fragment (exclude 鄰/里/村 prefix)
                    road_m = re.search(r"([^\d鄰里村]{2,6}[路街大道巷弄]\d+號?)", rest)
                    if road_m:
                        tokens.append((f"{side}.address.road", road_m.group(1)))
                    li_m = re.search(r"([\u4e00-\u9fff]{2,4}[里村]\d+鄰)", rest)
                    if li_m:
                        tokens.append((f"{side}.address.li", li_m.group(1)))
    return tokens


def scan_text_for_pii(text: str, gt_dict: dict[str, Any]) -> list[str]:
    """Return list of PII leak findings (empty list means clean)."""
    findings: list[str] = []
    compact_text = re.sub(r"[ \t]+", "", text)

    # 1. Exact sensitive strings & substrings from ground truth
    for label, token in _extract_pii_tokens(gt_dict):
        if token in text or token in compact_text:
            findings.append(f"Matched ground-truth token [{label}]")

    # 2. Regex check for any unmasked Taiwan ID number
    for m in ID_PATTERN_REGEX.finditer(text):
        findings.append(f"Matched unmasked Taiwan ID regex at pos {m.start()}: {m.group(0)[:2]}********")

    return findings


def assert_no_pii_in_text(text: str, gt_dict: dict[str, Any], target_label: str = "report") -> None:
    findings = scan_text_for_pii(text, gt_dict)
    if findings:
        detail = "; ".join(findings)
        raise ValueError(f"PII plaintext leak detected in {target_label}: {detail}")


def _main() -> int:
    parser = argparse.ArgumentParser(description="Utility CLI: scan files for unmasked PII.")
    parser.add_argument("--scan-pii", required=True, help="Path to Markdown/text file to scan.")
    parser.add_argument("--gt", required=True, help="Path to ground_truth.local.json.")
    args = parser.parse_args()

    target_path = Path(args.scan_pii)
    gt_path = Path(args.gt)
    text = target_path.read_text(encoding="utf-8")
    gt_dict = json.loads(gt_path.read_text(encoding="utf-8"))

    findings = scan_text_for_pii(text, gt_dict)
    if findings:
        print(f"[FAIL] PII plaintext leak detected in {target_path}:")
        for f in findings:
            print(f"  - {f}")
        return 1
    print(f"[PASS] No unmasked PII found in {target_path}.")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
