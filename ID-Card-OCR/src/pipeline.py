"""Single-image offline Taiwan National ID card OCR CLI entrypoint."""

from __future__ import annotations

import os

# Inject CPU thread caps BEFORE importing numpy / cv2 / onnxruntime / torch / paddle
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
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import psutil

from src.localization.localizers import LOCALIZER_METHODS, build_localizer
from src.localization.roi_templates import map_textboxes_to_fields
from src.ocr.engines import OCR_ENGINE_IDS, apply_cpu_thread_env, build_ocr_engine
from src.postprocess import postprocess_card_fields
from src.preprocessing import GLOBAL_PREPROCESS_STRATEGIES, PREPROCESS_STRATEGIES, apply_preprocess
from src.utils import (
    OUTPUTS_DIR,
    PROJECT_ROOT,
    CardOCRResult,
    TextBox,
    load_image_bgr,
    mask_card_result,
    save_image_bgr,
)


def _needs_subprocess_isolation(localizer_name: str, ocr_engine: str) -> bool:
    """Use worker subprocess only when mixing ONNX localizer with Paddle/PyTorch or custom venv override."""
    if os.environ.get(f"OCR_PYTHON_{ocr_engine.upper()}"):
        return True
    uses_onnx_localizer = localizer_name in {"dbnet_anchor", "hybrid_rectify_anchor"}
    if uses_onnx_localizer and ocr_engine in {"paddleocr", "easyocr"}:
        return True
    return False


def _run_via_worker(
    ocr_engine: str,
    tasks: list[dict[str, Any]],
    mode: str,
) -> dict[str, Any]:
    tmp_dir = OUTPUTS_DIR / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    ts = int(time.time() * 1000)
    manifest_path = tmp_dir / f"single_{ocr_engine}_{ts}_manifest.json"
    output_path = tmp_dir / f"single_{ocr_engine}_{ts}_out.json"
    manifest_path.write_text(
        json.dumps({"engine": ocr_engine, "tasks": tasks}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env.update(apply_cpu_thread_env(2))
    py_exe = os.environ.get(f"OCR_PYTHON_{ocr_engine.upper()}", sys.executable)
    timeout_s = 120 + (60 * len(tasks) if mode == "full" else 15 * len(tasks))

    proc = subprocess.run(
        [py_exe, "-m", "src.ocr.worker", "--manifest", str(manifest_path), "--output", str(output_path)],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    if proc.returncode != 0 or not output_path.exists():
        raise RuntimeError(f"OCR worker failed ({ocr_engine}): rc={proc.returncode}, stderr={proc.stderr}")
    return json.loads(output_path.read_text(encoding="utf-8"))


def run_single_image(
    image_path: str | Path,
    side: str,
    localize_method: str = "hybrid_rectify_anchor",
    preprocess_strategy: str = "raw",
    ocr_engine: str = "rapidocr",
    template_path: str | Path | None = None,
) -> CardOCRResult:
    img_bgr = load_image_bgr(image_path)

    # Stage 1: Localization (always takes raw BGR)
    localizer = build_localizer(localize_method, template_path=template_path)
    loc_res = localizer.localize(img_bgr, side)
    warnings = list(loc_res.warnings)

    # Stage 2: Post-localization OCR Photometric Preprocessing
    t_pre = time.perf_counter()
    is_full_mode = localize_method == "dbnet_anchor"
    effective_pre = preprocess_strategy
    if is_full_mode and preprocess_strategy == "field_chromatic":
        effective_pre = "raw"
        warnings.append("field_chromatic_not_applicable_to_full_mode: fallback_to_raw")

    preprocessed_crops: dict[str, Any] = {}
    preprocessed_full: Any = None
    if is_full_mode:
        preprocessed_full = apply_preprocess(img_bgr, effective_pre, field_name=None)
    else:
        for fname, crop_img in loc_res.crops.items():
            preprocessed_crops[fname] = apply_preprocess(crop_img, effective_pre, field_name=fname)
    pre_ms = (time.perf_counter() - t_pre) * 1000.0

    # Stage 3: OCR Inference (in-process by default; subprocess if cross-framework or custom venv)
    raw_fields: dict[str, tuple[str | None, float | None]] = {}
    cold_load_ms = 0.0
    ocr_ms = 0.0
    peak_wset_mb: float | None = None

    if is_full_mode and ocr_engine == "rapidocr" and effective_pre == "raw" and loc_res.mapped_fields is not None:
        # Avoid redundant RapidOCR pass when Method C already ran RapidOCR on raw image
        raw_fields = loc_res.mapped_fields
        mem = psutil.Process().memory_info()
        peak_wset_mb = getattr(mem, "peak_wset", mem.rss) / (1024.0 * 1024.0)
    elif _needs_subprocess_isolation(localize_method, ocr_engine):
        tmp_dir = OUTPUTS_DIR / "tmp"
        tasks: list[dict[str, Any]] = []
        if is_full_mode:
            fpath = save_image_bgr(tmp_dir / f"full_{side}.png", preprocessed_full)
            tasks.append({"task_id": "full", "mode": "full", "image_path": str(fpath.resolve()), "field_name": None})
            w_out = _run_via_worker(ocr_engine, tasks, mode="full")
            cold_load_ms = w_out["cold_load_ms"]
            peak_wset_mb = w_out["peak_wset_mb"]
            r0 = w_out["results"][0]
            ocr_ms = r0["warm_inference_ms"]
            if r0["error"]:
                warnings.append(f"ocr_error: {r0['error']}")
            boxes = [TextBox.from_dict(b) for b in r0.get("boxes", [])]
            raw_fields = map_textboxes_to_fields(boxes, side, preprocessed_full.shape[:2])
        else:
            for fname, cimg in preprocessed_crops.items():
                cpath = save_image_bgr(tmp_dir / f"crop_{side}_{fname}.png", cimg)
                tasks.append(
                    {"task_id": fname, "mode": "crop", "image_path": str(cpath.resolve()), "field_name": fname}
                )
            w_out = _run_via_worker(ocr_engine, tasks, mode="crop")
            cold_load_ms = w_out["cold_load_ms"]
            peak_wset_mb = w_out["peak_wset_mb"]
            for item in w_out["results"]:
                ocr_ms += item["warm_inference_ms"]
                if item["error"]:
                    warnings.append(f"{item['task_id']}: {item['error']}")
                    raw_fields[item["task_id"]] = (None, None)
                else:
                    raw_fields[item["task_id"]] = (item["text"], item["confidence"])
    else:
        engine = build_ocr_engine(ocr_engine)
        t_load = time.perf_counter()
        engine.load()
        cold_load_ms = (time.perf_counter() - t_load) * 1000.0

        t_ocr = time.perf_counter()
        if is_full_mode:
            boxes = engine.predict_full(preprocessed_full, max_side=1600)
            raw_fields = map_textboxes_to_fields(boxes, side, preprocessed_full.shape[:2])
        else:
            for fname, cimg in preprocessed_crops.items():
                txt, conf = engine.predict_crop(cimg, fname)
                raw_fields[fname] = (txt, conf)
        ocr_ms = (time.perf_counter() - t_ocr) * 1000.0
        mem = psutil.Process().memory_info()
        peak_wset_mb = getattr(mem, "peak_wset", mem.rss) / (1024.0 * 1024.0)
        engine.close()

    # Stage 4: Domain Post-Processing & Validation
    t_post = time.perf_counter()
    fields, post_warnings = postprocess_card_fields(side, raw_fields, localized=loc_res.localized)
    warnings.extend(post_warnings)
    post_ms = (time.perf_counter() - t_post) * 1000.0

    total_warm = loc_res.elapsed_ms + pre_ms + ocr_ms + post_ms
    return CardOCRResult(
        image_path=str(Path(image_path).name),
        card_side=side,
        pipeline={
            "localizer": localize_method,
            "preprocess": effective_pre,
            "ocr_engine": ocr_engine,
        },
        localized=loc_res.localized,
        timing_ms={
            "cold_load": cold_load_ms,
            "localize": loc_res.elapsed_ms,
            "preprocess": pre_ms,
            "ocr": ocr_ms,
            "postprocess": post_ms,
            "total_warm": total_warm,
        },
        peak_wset_mb=peak_wset_mb,
        fields=fields,
        warnings=warnings,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Single-image offline Taiwan ID Card OCR CLI.")
    parser.add_argument("--image", required=True, help="Path to ID card image.")
    parser.add_argument("--side", required=True, choices=["front", "back"], help="Card side (front or back).")
    parser.add_argument("--localize", default="hybrid_rectify_anchor", choices=LOCALIZER_METHODS)
    parser.add_argument("--preprocess", default="raw", choices=PREPROCESS_STRATEGIES)
    parser.add_argument("--ocr", default="rapidocr", choices=OCR_ENGINE_IDS)
    parser.add_argument("--template", default=None, help="Optional reference template path for Method B.")
    parser.add_argument("--output", default=None, help="Output JSON path (default: outputs/<stem>_<ocr>.json).")
    parser.add_argument("--mask", action="store_true", help="Mask sensitive PII fields in JSON output.")
    args = parser.parse_args()

    res = run_single_image(
        image_path=args.image,
        side=args.side,
        localize_method=args.localize,
        preprocess_strategy=args.preprocess,
        ocr_engine=args.ocr,
        template_path=args.template,
    )
    out_dict = res.to_dict()
    if args.mask:
        out_dict = mask_card_result(out_dict)

    out_path = Path(args.output) if args.output else (OUTPUTS_DIR / f"{Path(args.image).stem}_{args.ocr}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out_dict, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(out_dict, ensure_ascii=False, indent=2))
    print(f"\nSaved JSON -> {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
