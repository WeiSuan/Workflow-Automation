"""Serialized single-engine benchmark orchestrator & cross-engine diff compiler."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import xlsxwriter

from ocr_pipeline.schema import CANONICAL_FIELDS

DEFAULT_ENGINES = ("rapidocr", "winrt", "tesseract")


def _score_against_ground_truth(
    records_by_file: dict[str, dict[str, Any]],
    ground_truth: dict[str, dict[str, str]],
) -> tuple[int, int, float]:
    total = 0
    matched = 0
    for fname, gt_fields in ground_truth.items():
        rec = records_by_file.get(fname)
        for key in CANONICAL_FIELDS:
            if key not in gt_fields:
                continue
            total += 1
            pred = str(rec.get(key, "")) if rec else ""
            if pred == str(gt_fields[key]):
                matched += 1
    acc = (matched / total * 100.0) if total else 0.0
    return matched, total, acc


def run_benchmark(
    input_dir: Path,
    output_dir: Path,
    engines: list[str],
    ground_truth_path: Path | None = None,
) -> None:
    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    gt_data: dict[str, dict[str, str]] = {}
    if ground_truth_path and ground_truth_path.exists():
        gt_data = json.loads(ground_truth_path.read_text(encoding="utf-8"))

    engine_metrics: dict[str, dict[str, Any]] = {}
    engine_records: dict[str, dict[str, dict[str, Any]]] = {}
    engine_errors: dict[str, str] = {}

    for eng in engines:
        eng_out = out_root / eng
        eng_out.mkdir(parents=True, exist_ok=True)
        cmd = [
            sys.executable,
            "-m",
            "ocr_pipeline.runner",
            "--engine",
            eng,
            "--input",
            str(input_dir),
            "--output-dir",
            str(eng_out),
            "--prefix",
            eng,
            "--workers",
            "1",
        ]
        print(f"=== Running serialized benchmark for engine: {eng} ===", flush=True)
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            err_msg = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
            engine_errors[eng] = err_msg
            print(f"[{eng}] FAILED: {err_msg}", flush=True)
            continue

        metrics_file = eng_out / f"{eng}_metrics.json"
        json_file = eng_out / f"{eng}.json"
        metrics = json.loads(metrics_file.read_text(encoding="utf-8"))
        rows = json.loads(json_file.read_text(encoding="utf-8"))
        by_file = {r["source_file"]: r for r in rows}

        if gt_data:
            matched, total, acc = _score_against_ground_truth(by_file, gt_data)
            metrics["gt_matched"] = matched
            metrics["gt_total"] = total
            metrics["gt_exact_match_pct"] = round(acc, 2)

        engine_metrics[eng] = metrics
        engine_records[eng] = by_file

    # Write benchmark_summary.md
    lines: list[str] = [
        "# Phase 1 Pure-CPU OCR Benchmark Summary",
        "",
        f"- **Input Directory:** `{input_dir}`",
        f"- **Engines Tested:** {', '.join(engines)}",
        "",
        "| Engine | Status | Cold Start (s) | Mean (ms/img) | p50 (ms) | p95 (ms) | Proj. 10k (hrs) | Peak RSS (MB) | GT Exact Match | Simp. Leaks | PII Redactions | Warnings |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    for eng in engines:
        if eng in engine_errors:
            short_err = engine_errors[eng].splitlines()[-1][:80]
            lines.append(f"| `{eng}` | FAILED (`{short_err}`) | - | - | - | - | - | - | - | - | - | - |")
            continue
        m = engine_metrics[eng]
        gt_str = f"{m['gt_exact_match_pct']}% ({m['gt_matched']}/{m['gt_total']})" if "gt_exact_match_pct" in m else "N/A"
        lines.append(
            f"| `{eng}` | OK ({m['ok_count']} ok / {m['warning_count']} warn / {m['failed_count']} fail) | "
            f"{m['cold_start_s']} | {m['mean_ms']} | {m['p50_ms']} | {m['p95_ms']} | "
            f"{m['projected_10k_hours']} | {m['peak_rss_mb']} | {gt_str} | "
            f"{m['simplified_leak_count']} | {m['pii_redaction_count']} | {m['warning_count']} |"
        )

    if engine_errors:
        lines.extend(["", "## Engine Failures / Unavailable Prerequisites", ""])
        for eng, err in engine_errors.items():
            lines.append(f"### `{eng}`")
            lines.append("```text")
            lines.append(err)
            lines.append("```")

    summary_path = out_root / "benchmark_summary.md"
    summary_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Write engine_diff.xlsx comparing all successful engines + ground truth
    active_engines = [e for e in engines if e in engine_records]
    all_files = sorted({f for recs in engine_records.values() for f in recs.keys()})
    diff_path = out_root / "engine_diff.xlsx"
    wb = xlsxwriter.Workbook(str(diff_path), {"constant_memory": True})
    try:
        ws = wb.add_worksheet("EngineDiff")
        text_fmt = wb.add_format({"num_format": "@"})
        hdr_fmt = wb.add_format({"bold": True, "num_format": "@"})
        headers = ["source_file", "field_key", "ground_truth"] + active_engines
        ws.set_column(0, len(headers) - 1, 22, text_fmt)
        for c, h in enumerate(headers):
            ws.write_string(0, c, h, hdr_fmt)

        row_idx = 1
        for fname in all_files:
            gt_row = gt_data.get(fname, {})
            for key in CANONICAL_FIELDS:
                vals = [str(engine_records[e].get(fname, {}).get(key, "")) for e in active_engines]
                gt_val = str(gt_row.get(key, "")) if fname in gt_data else ""
                has_diff = len(set(vals)) > 1 or (fname in gt_data and any(v != gt_val for v in vals))
                if not has_diff:
                    continue
                ws.write_string(row_idx, 0, fname, text_fmt)
                ws.write_string(row_idx, 1, key, text_fmt)
                ws.write_string(row_idx, 2, gt_val, text_fmt)
                for c_off, v in enumerate(vals):
                    ws.write_string(row_idx, 3 + c_off, v, text_fmt)
                row_idx += 1
    finally:
        wb.close()

    print(f"Benchmark summary written to {summary_path}")
    print(f"Engine diff written to {diff_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run serialized multi-engine OCR benchmark")
    parser.add_argument("--input", type=Path, default=Path("CarData"))
    parser.add_argument("--output-dir", type=Path, default=Path("outputs"))
    parser.add_argument("--engines", nargs="+", default=list(DEFAULT_ENGINES))
    parser.add_argument("--ground-truth", type=Path, default=Path("tests/fixtures/ground_truth.json"))
    args = parser.parse_args()
    run_benchmark(args.input, args.output_dir, args.engines, args.ground_truth)


if __name__ == "__main__":
    main()
