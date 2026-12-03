"""Unit tests for 33-field validation, hard PII redaction, JSONL resume, and Excel @ text export."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from ocr_pipeline.exporter import append_checkpoint, export_outputs, load_checkpoint_index
from ocr_pipeline.schema import ALL_OUTPUT_COLUMNS, CANONICAL_FIELDS, ImageRecord
from ocr_pipeline.validator import REDACTED_TOKEN, validate_and_redact


def test_canonical_schema_has_33_fields_with_separated_fees() -> None:
    assert len(CANONICAL_FIELDS) == 33
    assert "欠繳燃料費" in CANONICAL_FIELDS
    assert "欠繳公路養管費" in CANONICAL_FIELDS
    assert "欠繳公路養管費期別" in CANONICAL_FIELDS
    assert len(ALL_OUTPUT_COLUMNS) == 37


def test_validator_hard_pii_redaction_and_simplified_leak() -> None:
    fields = {k: "" for k in CANONICAL_FIELDS}
    fields["查詢車號"] = "AAA-0000 A123456789"
    fields["牌照狀態"] = "本区缴销重领"
    fields["發牌日期"] = "0980101"
    fields["欠繳燃料費"] = "不顯示,不顯示"
    fields["欠繳公路養管費"] = "1(次),700(元)"

    sanitized, warnings = validate_and_redact(fields)
    assert "A123456789" not in sanitized["查詢車號"]
    assert REDACTED_TOKEN in sanitized["查詢車號"]
    assert any(w.startswith("pii_redacted:查詢車號") for w in warnings)
    assert any(w.startswith("simplified_leak:牌照狀態:") for w in warnings)
    assert not any("發牌日期" in w for w in warnings)
    assert not any("欠繳燃料費" in w for w in warnings)
    assert not any("欠繳公路養管費" in w for w in warnings)


def test_exporter_flat_json_and_excel_text_format(tmp_path: Path) -> None:
    fields = {k: "" for k in CANONICAL_FIELDS}
    fields["查詢車號"] = "1234E5"
    fields["發牌日期"] = "0980101"
    fields["欠繳燃料費"] = "0(次),0(元)"
    fields["欠繳公路養管費"] = ""

    rec = ImageRecord(
        source_file="sample.gif",
        file_sha256="abc123",
        status="warning",
        error="",
        warnings=["w1", "w2"],
        fields=fields,
        elapsed_ms=12.5,
    )
    json_path, xlsx_path = export_outputs([rec], tmp_path, "test_out")
    assert json_path.exists()
    assert xlsx_path.exists()
    assert not (tmp_path / "test_out.json.tmp").exists()
    assert not (tmp_path / "test_out.xlsx.tmp").exists()

    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert len(data) == 1
    assert list(data[0].keys()) == list(ALL_OUTPUT_COLUMNS)
    assert data[0]["發牌日期"] == "0980101"
    assert data[0]["查詢車號"] == "1234E5"
    assert data[0]["warnings"] == ["w1", "w2"]

    # Verify xlsx contains literal text strings (not coerced to float/int) and @ format
    with zipfile.ZipFile(xlsx_path, "r") as zf:
        styles_xml = zf.read("xl/styles.xml").decode("utf-8")
        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert 'numFmtId="49"' in styles_xml or "@" in styles_xml
        assert "0980101" in sheet_xml
        assert "1234E5" in sheet_xml
        assert "w1; w2" in sheet_xml


def test_checkpoint_resume_tolerates_truncated_trailing_line(tmp_path: Path) -> None:
    cp = tmp_path / "cp.jsonl"
    rec1 = ImageRecord(source_file="a.gif", file_sha256="h1", status="ok", fields={k: "" for k in CANONICAL_FIELDS})
    append_checkpoint(cp, rec1)
    # Simulate abrupt power-loss truncated trailing line
    with cp.open("a", encoding="utf-8") as fp:
        fp.write('{"source_file": "b.gif", "file_sha256": "h2", "status": "ok"')

    idx = load_checkpoint_index(cp)
    assert ("a.gif", "h1") in idx
    assert len(idx) == 1
