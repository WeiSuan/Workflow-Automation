"""Ephemeral isolated OCR worker subprocess (loads 1 engine once per mode, measures cold/warm/peak_wset)."""

from __future__ import annotations

import os

# Inject CPU thread caps BEFORE importing numpy / cv2 / torch / paddle / onnxruntime
for _k, _v in {
    "OMP_NUM_THREADS": "2",
    "OMP_THREAD_LIMIT": "2",
    "MKL_NUM_THREADS": "2",
    "OPENBLAS_NUM_THREADS": "2",
    "VECLIB_MAXIMUM_THREADS": "2",
    "NUMEXPR_NUM_THREADS": "2",
}.items():
    os.environ.setdefault(_k, _v)

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import psutil

from src.ocr.engines import build_ocr_engine
from src.utils import load_image_bgr


def _get_peak_wset_mb() -> float:
    mem = psutil.Process().memory_info()
    peak_bytes = getattr(mem, "peak_wset", mem.rss)
    return round(float(peak_bytes) / (1024.0 * 1024.0), 2)


def run_worker(manifest_path: Path, output_path: Path) -> None:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    engine_id: str = manifest["engine"]
    tasks: list[dict[str, Any]] = manifest.get("tasks", [])

    engine = build_ocr_engine(engine_id)
    t_load = time.perf_counter()
    engine.load()
    cold_load_ms = (time.perf_counter() - t_load) * 1000.0

    results: list[dict[str, Any]] = []
    for task in tasks:
        task_id = task["task_id"]
        mode = task["mode"]
        img_path = Path(task["image_path"])
        field_name = task.get("field_name")

        t0 = time.perf_counter()
        try:
            img_bgr = load_image_bgr(img_path)
            if mode == "crop":
                text, conf = engine.predict_crop(img_bgr, field_name or "")
                warm_ms = (time.perf_counter() - t0) * 1000.0
                results.append(
                    {
                        "task_id": task_id,
                        "warm_inference_ms": round(warm_ms, 2),
                        "text": text,
                        "confidence": conf,
                        "boxes": [],
                        "error": None,
                    }
                )
            elif mode == "full":
                boxes = engine.predict_full(img_bgr, max_side=1600)
                warm_ms = (time.perf_counter() - t0) * 1000.0
                results.append(
                    {
                        "task_id": task_id,
                        "warm_inference_ms": round(warm_ms, 2),
                        "text": None,
                        "confidence": None,
                        "boxes": [b.to_dict() for b in boxes],
                        "error": None,
                    }
                )
            else:
                raise ValueError(f"Unknown task mode: {mode}")
        except Exception as exc:  # noqa: BLE001
            warm_ms = (time.perf_counter() - t0) * 1000.0
            results.append(
                {
                    "task_id": task_id,
                    "warm_inference_ms": round(warm_ms, 2),
                    "text": None,
                    "confidence": None,
                    "boxes": [],
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )

    peak_wset_mb = _get_peak_wset_mb()
    engine.close()

    payload = {
        "engine": engine_id,
        "cold_load_ms": round(cold_load_ms, 2),
        "peak_wset_mb": peak_wset_mb,
        "results": results,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Isolated OCR worker subprocess.")
    parser.add_argument("--manifest", required=True, help="Path to input manifest JSON.")
    parser.add_argument("--output", required=True, help="Path to output result JSON.")
    args = parser.parse_args()
    run_worker(Path(args.manifest), Path(args.output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
