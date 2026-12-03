"""Main CLI runner for single-engine OCR extraction, metrics logging, and resumable batches."""

from __future__ import annotations

# Pin CPU threads BEFORE importing numpy / onnxruntime (M8)
import os

for _var in (
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "ORT_INTRA_OP_NUM_THREADS",
    "ORT_INTER_OP_NUM_THREADS",
):
    os.environ.setdefault(_var, "1")

import argparse
import ctypes
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import psutil

from ocr_pipeline.engines import create_engine
from ocr_pipeline.exporter import append_checkpoint, export_outputs, load_checkpoint_index
from ocr_pipeline.image_io import compute_file_sha256, discover_images, load_rgb_image
from ocr_pipeline.schema import CANONICAL_FIELDS, ImageRecord
from ocr_pipeline.segmenter import DEFAULT_TEMPLATE_DIR, LabelTemplateBank, PiiBoundaryError, extract_field_crops
from ocr_pipeline.validator import validate_and_redact

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def _set_windows_sleep_guard(enable: bool) -> None:
    if sys.platform != "win32":
        return
    try:
        flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) if enable else ES_CONTINUOUS
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


def process_single_image(
    img_path: Path,
    input_root: Path,
    templates: LabelTemplateBank,
    engine,
) -> ImageRecord:
    """Process one vehicle registration image through segmentation, OCR, and validation."""
    rel_path = img_path.relative_to(input_root).as_posix()
    sha256 = compute_file_sha256(img_path)
    t0 = time.perf_counter()

    try:
        rgb = load_rgb_image(img_path)
        crops, seg_warnings = extract_field_crops(rgb, templates)
        ocr_results = engine.recognize_crops(crops)

        raw_fields: dict[str, str] = {k: "" for k in CANONICAL_FIELDS}
        for crop, res in zip(crops, ocr_results):
            raw_fields[crop.field_key] = res.text

        sanitized_fields, val_warnings = validate_and_redact(raw_fields, crops)
        all_warnings = seg_warnings + val_warnings
        status = "warning" if all_warnings else "ok"
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return ImageRecord(
            source_file=rel_path,
            file_sha256=sha256,
            status=status,
            error="",
            warnings=all_warnings,
            fields=sanitized_fields,
            elapsed_ms=elapsed_ms,
        )
    except PiiBoundaryError as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return ImageRecord(
            source_file=rel_path,
            file_sha256=sha256,
            status="failed",
            error=str(exc),
            warnings=[],
            fields={k: "" for k in CANONICAL_FIELDS},
            elapsed_ms=elapsed_ms,
        )
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return ImageRecord(
            source_file=rel_path,
            file_sha256=sha256,
            status="failed",
            error=f"{type(exc).__name__}: {exc}",
            warnings=[],
            fields={k: "" for k in CANONICAL_FIELDS},
            elapsed_ms=elapsed_ms,
        )


def run_pipeline(
    engine_name: str,
    input_dir: Path,
    output_dir: Path,
    prefix: str | None = None,
    recursive: bool = False,
    resume: bool = False,
    template_dir: Path = DEFAULT_TEMPLATE_DIR,
) -> dict[str, Any]:
    """Run OCR pipeline on all images in input_dir and export JSON, Excel, and metrics."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    run_prefix = prefix or engine_name
    checkpoint_path = out_dir / f"{run_prefix}_checkpoint.jsonl"
    metrics_path = out_dir / f"{run_prefix}_metrics.json"

    images = discover_images(input_dir, recursive=recursive)
    templates = LabelTemplateBank.load(template_dir)
    engine = create_engine(engine_name)

    proc = psutil.Process(os.getpid())
    peak_rss_mb = proc.memory_info().rss / (1024 * 1024)

    cold_start_s = engine.warm_up()
    peak_rss_mb = max(peak_rss_mb, proc.memory_info().rss / (1024 * 1024))

    completed_index: dict[tuple[str, str], ImageRecord] = {}
    if resume and checkpoint_path.exists():
        completed_index = load_checkpoint_index(checkpoint_path)

    records: list[ImageRecord] = []
    latencies_ms: list[float] = []
    skipped_count = 0

    _set_windows_sleep_guard(True)
    batch_t0 = time.perf_counter()
    try:
        for idx, img_path in enumerate(images, start=1):
            rel_path = img_path.relative_to(input_dir).as_posix()
            sha256 = compute_file_sha256(img_path)
            existing = completed_index.get((rel_path, sha256))
            if resume and existing is not None and existing.status in {"ok", "warning"}:
                records.append(existing)
                skipped_count += 1
                continue

            rec = process_single_image(img_path, input_dir, templates, engine)
            records.append(rec)
            latencies_ms.append(rec.elapsed_ms)
            append_checkpoint(checkpoint_path, rec)

            rss_mb = proc.memory_info().rss / (1024 * 1024)
            if rss_mb > peak_rss_mb:
                peak_rss_mb = rss_mb

            if idx % 50 == 0 or idx == len(images):
                avg_ms = (sum(latencies_ms) / len(latencies_ms)) if latencies_ms else 0.0
                print(
                    f"[{engine_name}] {idx}/{len(images)} done | avg={avg_ms:.1f}ms/img | "
                    f"peak_rss={peak_rss_mb:.1f}MB",
                    flush=True,
                )
    finally:
        _set_windows_sleep_guard(False)

    total_wall_s = time.perf_counter() - batch_t0
    json_path, xlsx_path = export_outputs(records, out_dir, run_prefix)

    # Aggregate telemetry
    sorted_lat = sorted(latencies_ms)
    p50_ms = statistics.median(sorted_lat) if sorted_lat else 0.0
    p95_idx = min(len(sorted_lat) - 1, int(len(sorted_lat) * 0.95)) if sorted_lat else 0
    p95_ms = sorted_lat[p95_idx] if sorted_lat else 0.0
    mean_ms = (sum(sorted_lat) / len(sorted_lat)) if sorted_lat else 0.0
    projected_10k_hours = (mean_ms / 1000.0) * 10000.0 / 3600.0

    ok_cnt = sum(1 for r in records if r.status == "ok")
    warn_cnt = sum(1 for r in records if r.status == "warning")
    fail_cnt = sum(1 for r in records if r.status == "failed")
    simp_leaks = sum(
        1 for r in records for w in r.warnings if w.startswith("simplified_leak:")
    )
    pii_redactions = sum(
        1 for r in records for w in r.warnings if w.startswith("pii_redacted:")
    )

    metrics = {
        "engine": engine_name,
        "total_images": len(images),
        "processed_images": len(latencies_ms),
        "resumed_skipped": skipped_count,
        "ok_count": ok_cnt,
        "warning_count": warn_cnt,
        "failed_count": fail_cnt,
        "simplified_leak_count": simp_leaks,
        "pii_redaction_count": pii_redactions,
        "cold_start_s": round(cold_start_s, 3),
        "total_wall_s": round(total_wall_s, 3),
        "mean_ms": round(mean_ms, 2),
        "p50_ms": round(p50_ms, 2),
        "p95_ms": round(p95_ms, 2),
        "projected_10k_hours": round(projected_10k_hours, 2),
        "peak_rss_mb": round(peak_rss_mb, 1),
        "json_path": str(json_path),
        "xlsx_path": str(xlsx_path),
    }
    metrics_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(description="Local CPU vehicle registration OCR runner")
    parser.add_argument("--engine", required=True, choices=["rapidocr", "winrt", "tesseract"])
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--prefix", default=None)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--recursive", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()

    metrics = run_pipeline(
        engine_name=args.engine,
        input_dir=args.input,
        output_dir=args.output_dir,
        prefix=args.prefix,
        recursive=args.recursive,
        resume=args.resume,
    )
    print(json.dumps(metrics, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
