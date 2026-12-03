"""Atomic JSON/Excel (xlsxwriter @ text) export and JSONL checkpoint utilities."""

from __future__ import annotations

import json
import os
from pathlib import Path

import xlsxwriter

from ocr_pipeline.schema import ALL_OUTPUT_COLUMNS, ImageRecord


def append_checkpoint(jsonl_path: Path, record: ImageRecord) -> None:
    """Append one ImageRecord as a single JSONL line and flush immediately."""
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record.to_checkpoint_dict(), ensure_ascii=False)
    with jsonl_path.open("a", encoding="utf-8") as fp:
        fp.write(line + "\n")
        fp.flush()


def load_checkpoint_index(jsonl_path: Path) -> dict[tuple[str, str], ImageRecord]:
    """Load checkpoint records keyed by (source_file, file_sha256) using last-write-wins.

    Tolerates a single truncated/corrupted trailing line after an abrupt crash.
    """
    index: dict[tuple[str, str], ImageRecord] = {}
    if not jsonl_path.exists():
        return index

    raw_lines = jsonl_path.read_text(encoding="utf-8", errors="replace").splitlines()
    for idx, line in enumerate(raw_lines):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            data = json.loads(stripped)
            rec = ImageRecord.from_checkpoint_dict(data)
            index[(rec.source_file, rec.file_sha256)] = rec
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            if idx == len(raw_lines) - 1:
                # Truncated trailing line from abrupt interruption — safely ignored
                break
            continue
    return index


def export_outputs(
    records: list[ImageRecord],
    output_dir: Path,
    prefix: str,
) -> tuple[Path, Path]:
    """Atomically export flat 37-key JSON and text-formatted (@) Excel files."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    json_path = out_dir / f"{prefix}.json"
    xlsx_path = out_dir / f"{prefix}.xlsx"
    json_tmp = out_dir / f"{prefix}.json.tmp"
    xlsx_tmp = out_dir / f"{prefix}.xlsx.tmp"

    flat_rows = [rec.to_flat_dict() for rec in records]

    # 1. Atomic JSON export
    with json_tmp.open("w", encoding="utf-8") as fp:
        json.dump(flat_rows, fp, ensure_ascii=False, indent=2)
    os.replace(json_tmp, json_path)

    # 2. Atomic Excel export using xlsxwriter constant_memory mode with @ text format
    workbook = xlsxwriter.Workbook(str(xlsx_tmp), {"constant_memory": True})
    try:
        worksheet = workbook.add_worksheet("CarData")
        text_fmt = workbook.add_format({"num_format": "@"})
        header_fmt = workbook.add_format({"bold": True, "num_format": "@"})

        # Apply @ text format across all 37 columns in O(1)
        worksheet.set_column(0, len(ALL_OUTPUT_COLUMNS) - 1, 18, text_fmt)

        # Write header row
        for col_idx, col_name in enumerate(ALL_OUTPUT_COLUMNS):
            worksheet.write_string(0, col_idx, col_name, header_fmt)

        # Write data rows (all values explicitly written as strings)
        for row_idx, flat in enumerate(flat_rows, start=1):
            for col_idx, col_name in enumerate(ALL_OUTPUT_COLUMNS):
                val = flat.get(col_name, "")
                if col_name == "warnings" and isinstance(val, list):
                    cell_str = "; ".join(str(w) for w in val)
                else:
                    cell_str = str(val)
                worksheet.write_string(row_idx, col_idx, cell_str, text_fmt)
    finally:
        workbook.close()

    os.replace(xlsx_tmp, xlsx_path)
    return json_path, xlsx_path
