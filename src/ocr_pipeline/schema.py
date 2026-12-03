"""Canonical 33-field schema and data structures for vehicle registration OCR."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

METADATA_FIELDS: tuple[str, ...] = (
    "source_file",
    "status",
    "error",
    "warnings",
)

CANONICAL_FIELDS: tuple[str, ...] = (
    "查詢車號",
    "目前車號",
    "上次車號",
    "行照有效日",
    "牌照狀態",
    "狀態日期",
    "車種",
    "燃料",
    "廠牌",
    "型式",
    "出廠年月",
    "顏色",
    "式樣",
    "排氣量",
    "目前管轄單位",
    "發牌日期",
    "原發照日期",
    "補換照日期",
    "下次定檢日",
    "延檢申請",
    "動保迄日",
    "動保次數",
    "吊扣迄日",
    "禁止異動",
    "環保違規",
    "違反強制責任險",
    "違反公路法第75條",
    "未結案交通違規",
    "欠繳牌照稅",
    "違反牌照稅法",
    "欠繳燃料費",
    "欠繳公路養管費",
    "欠繳公路養管費期別",
)

STOP_LABELS: tuple[str, ...] = (
    "注意：",
    "里程數資訊",
)

ALL_OUTPUT_COLUMNS: tuple[str, ...] = METADATA_FIELDS + CANONICAL_FIELDS


@dataclass(slots=True)
class CropItem:
    """One field's segmented chromatic value crop(s) ready for single-line OCR."""

    field_key: str
    sub_images_rgb: list[np.ndarray]
    is_blank: bool
    color_pixel_count: int


@dataclass(slots=True)
class CropResult:
    """OCR recognition output for a single field."""

    text: str
    confidence: float | None = None


@dataclass(slots=True)
class ImageRecord:
    """Structured extraction output for one vehicle registration image."""

    source_file: str
    file_sha256: str
    status: str  # "ok" | "warning" | "failed"
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    fields: dict[str, str] = field(default_factory=dict)
    elapsed_ms: float = 0.0

    def to_flat_dict(self) -> dict[str, Any]:
        """Return the canonical 37-key flat dictionary matching Excel columns."""
        row: dict[str, Any] = {
            "source_file": self.source_file,
            "status": self.status,
            "error": self.error,
            "warnings": list(self.warnings),
        }
        for key in CANONICAL_FIELDS:
            row[key] = str(self.fields.get(key, ""))
        return row

    def to_checkpoint_dict(self) -> dict[str, Any]:
        """Return checkpoint representation including sha256 and timing."""
        return {
            "source_file": self.source_file,
            "file_sha256": self.file_sha256,
            "status": self.status,
            "error": self.error,
            "warnings": list(self.warnings),
            "fields": {k: str(self.fields.get(k, "")) for k in CANONICAL_FIELDS},
            "elapsed_ms": round(self.elapsed_ms, 3),
        }

    @classmethod
    def from_checkpoint_dict(cls, data: dict[str, Any]) -> "ImageRecord":
        """Reconstruct an ImageRecord from a JSONL checkpoint line."""
        raw_fields = data.get("fields", {})
        return cls(
            source_file=str(data["source_file"]),
            file_sha256=str(data["file_sha256"]),
            status=str(data["status"]),
            error=str(data.get("error", "")),
            warnings=[str(w) for w in data.get("warnings", [])],
            fields={k: str(raw_fields.get(k, "")) for k in CANONICAL_FIELDS},
            elapsed_ms=float(data.get("elapsed_ms", 0.0)),
        )
