"""3-stage factorized benchmark orchestrator with isolated OCR worker subprocesses and PII-masked reporting."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np

from src.localization.localizers import (
    LOCALIZER_METHODS,
    build_localizer,
    order_quad_points,
    warp_card_from_corners,
)
from src.localization.roi_templates import map_textboxes_to_fields
from src.ocr.engines import OCR_ENGINE_IDS, apply_cpu_thread_env
from src.postprocess import clean_field_text, postprocess_card_fields
from src.preprocessing import GLOBAL_PREPROCESS_STRATEGIES, PREPROCESS_STRATEGIES, apply_preprocess
from src.synthetic_stress import generate_stress_suite
from src.utils import (
    BACK_FIELDS,
    FIELD_LABELS,
    FRONT_FIELDS,
    OUTPUTS_DIR,
    PROJECT_ROOT,
    FieldStatus,
    TextBox,
    assert_no_pii_in_text,
    load_image_bgr,
    mask_field_value,
    save_image_bgr,
)


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def compute_cer(pred: str, gt: str) -> float:
    if not gt:
        return 0.0 if not pred else 1.0
    return min(1.0, _levenshtein(pred, gt) / float(len(gt)))


def compute_corner_error_px(pred_corners: list[list[float]] | None, gt_corners: list[list[float]]) -> float | None:
    if pred_corners is None:
        return None
    p = order_quad_points(np.asarray(pred_corners, dtype=np.float32))
    g = order_quad_points(np.asarray(gt_corners, dtype=np.float32))
    return float(np.mean(np.linalg.norm(p - g, axis=1)))


def _run_worker_batch(
    engine_id: str,
    tasks: list[dict[str, Any]],
    mode: str,
    tag: str,
) -> dict[str, Any]:
    cache_dir = OUTPUTS_DIR / "cache" / "manifests"
    cache_dir.mkdir(parents=True, exist_ok=True)
    m_path = cache_dir / f"{tag}_{engine_id}_{mode}_manifest.json"
    o_path = cache_dir / f"{tag}_{engine_id}_{mode}_out.json"
    m_path.write_text(
        json.dumps({"engine": engine_id, "tasks": tasks}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env.update(apply_cpu_thread_env(2))
    py_exe = os.environ.get(f"OCR_PYTHON_{engine_id.upper()}", sys.executable)
    cold_budget = 120
    per_item = 60 if mode == "full" else 15
    timeout_s = cold_budget + per_item * max(len(tasks), 1)

    print(f"  [WORKER] {tag} | engine={engine_id} | mode={mode} | tasks={len(tasks)} | timeout={timeout_s}s")
    proc = subprocess.run(
        [py_exe, "-m", "src.ocr.worker", "--manifest", str(m_path), "--output", str(o_path)],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    if proc.returncode != 0 or not o_path.exists():
        raise RuntimeError(
            f"Worker failed ({tag}/{engine_id}/{mode}): rc={proc.returncode}\nstderr={proc.stderr[-600:]}"
        )
    return json.loads(o_path.read_text(encoding="utf-8"))


def _score_predictions(
    items: list[dict[str, Any]],
    gt_dict: dict[str, Any],
    preds_by_item: dict[str, tuple[dict[str, tuple[str | None, float | None]], bool]],
) -> dict[str, Any]:
    """Compute Raw and Post-processed EM, CER, Blank Specificity, and Validation Pass Rate."""
    raw_em_hits, raw_total, raw_cers = 0, 0, []
    post_em_hits, post_total, post_cers = 0, 0, []
    blank_hits, blank_total = 0, 0
    val_pass, val_total = 0, 0
    per_field_em: dict[str, list[int]] = {}
    masked_samples: dict[str, dict[str, str]] = {}

    for item in items:
        item_id = item["id"]
        side = item["side"]
        gt_fields = gt_dict[side]["fields"]
        active = FRONT_FIELDS if side == "front" else BACK_FIELDS
        raw_map, localized = preds_by_item[item_id]

        post_fields, _ = postprocess_card_fields(side, raw_map, localized=localized)

        for fname in active:
            gt_val = gt_fields[fname]
            raw_txt = (raw_map.get(fname, ("", None))[0] or "").strip()
            post_res = post_fields[fname]
            post_val = post_res.value if post_res.value is not None else ""

            # Raw metric (direct comparison without cleaning)
            raw_total += 1
            if raw_txt == gt_val:
                raw_em_hits += 1
            raw_cers.append(compute_cer(raw_txt, gt_val))

            # Post-processed metric
            post_total += 1
            em = int(post_val == gt_val)
            post_em_hits += em
            post_cers.append(compute_cer(post_val, gt_val))
            per_field_em.setdefault(fname, []).append(em)

            if gt_val == "":
                blank_total += 1
                if post_res.status == FieldStatus.BLANK_ON_CARD.value and post_val == "":
                    blank_hits += 1

            if fname in {"id_number", "birth_date", "issue_date", "gender"}:
                val_total += 1
                if post_res.status == FieldStatus.EXTRACTED.value and not post_res.validation_errors:
                    val_pass += 1

            # Store masked clean sample output for verification table
            if item["split"] == "clean":
                masked_samples.setdefault(side, {})[fname] = (
                    f"{mask_field_value(fname, post_val)} [{post_res.status}]"
                )

    return {
        "raw_em": round(100.0 * raw_em_hits / max(raw_total, 1), 1),
        "raw_cer": round(100.0 * float(np.mean(raw_cers)) if raw_cers else 0.0, 2),
        "post_em": round(100.0 * post_em_hits / max(post_total, 1), 1),
        "post_cer": round(100.0 * float(np.mean(post_cers)) if post_cers else 0.0, 2),
        "blank_spec": round(100.0 * blank_hits / max(blank_total, 1), 1) if blank_total else None,
        "val_pass": round(100.0 * val_pass / max(val_total, 1), 1) if val_total else None,
        "per_field_em": {k: round(100.0 * sum(v) / len(v), 1) for k, v in per_field_em.items()},
        "masked_clean": masked_samples,
    }


def _build_method_b_templates(gt_dict: dict[str, Any], base_dir: Path) -> None:
    tdir = OUTPUTS_DIR / "cache" / "templates"
    tdir.mkdir(parents=True, exist_ok=True)
    for side in ("front", "back"):
        img = load_image_bgr(base_dir / gt_dict[side]["image"])
        corners = np.asarray(gt_dict[side]["corners"], dtype=np.float32)
        rectified = warp_card_from_corners(img, corners)
        save_image_bgr(tdir / f"{side}.png", rectified)


def run_benchmark(gt_path: Path) -> dict[str, Any]:
    gt_dict = json.loads(gt_path.read_text(encoding="utf-8"))
    base_dir = PROJECT_ROOT

    print("=== Step 0: Building Method B templates & Synthetic Stress Suite (seed=42) ===")
    _build_method_b_templates(gt_dict, base_dir)
    stress_entries = generate_stress_suite(gt_dict, base_dir, seed=42)

    clean_entries = [
        {
            "id": f"{side}_clean",
            "side": side,
            "variant": "clean",
            "split": "clean",
            "image_path": str((base_dir / gt_dict[side]["image"]).resolve()),
            "corners": gt_dict[side]["corners"],
        }
        for side in ("front", "back")
    ]
    all_entries = clean_entries + stress_entries

    # ------------------------------------------------------------------
    # Stage 1: 4 Localization Methods (raw BGR + RapidOCR)
    # ------------------------------------------------------------------
    print("\n=== Stage 1: Localization Comparison (4 Methods on raw BGR + RapidOCR) ===")
    stage1_summary: dict[str, Any] = {}
    stage1_loc_cache: dict[str, dict[str, Any]] = {}

    for method in LOCALIZER_METHODS:
        localizer = build_localizer(method)
        crop_dir = OUTPUTS_DIR / "cache" / "stage1" / method
        crop_dir.mkdir(parents=True, exist_ok=True)
        tasks: list[dict[str, Any]] = []
        loc_meta: dict[str, Any] = {}

        for entry in all_entries:
            img = load_image_bgr(entry["image_path"])
            loc_res = localizer.localize(img, entry["side"])
            err_px = compute_corner_error_px(loc_res.corners, entry["corners"])
            loc_meta[entry["id"]] = {
                "localized": loc_res.localized,
                "elapsed_ms": loc_res.elapsed_ms,
                "corner_err_px": err_px,
                "mapped_fields": loc_res.mapped_fields,
                "crops": {},
            }
            if method != "dbnet_anchor":
                for fname, cimg in loc_res.crops.items():
                    cpath = save_image_bgr(crop_dir / f"{entry['id']}_{fname}.png", cimg)
                    loc_meta[entry["id"]]["crops"][fname] = str(cpath.resolve())
                    tasks.append(
                        {
                            "task_id": f"{entry['id']}__{fname}",
                            "mode": "crop",
                            "image_path": str(cpath.resolve()),
                            "field_name": fname,
                        }
                    )

        stage1_loc_cache[method] = loc_meta
        preds_by_item: dict[str, tuple[dict[str, tuple[str | None, float | None]], bool]] = {}

        if method == "dbnet_anchor":
            for entry in all_entries:
                meta = loc_meta[entry["id"]]
                preds_by_item[entry["id"]] = (meta["mapped_fields"] or {}, meta["localized"])
        else:
            w_out = _run_worker_batch("rapidocr", tasks, mode="crop", tag=f"stage1_{method}")
            res_map = {r["task_id"]: r for r in w_out["results"]}
            for entry in all_entries:
                side = entry["side"]
                active = FRONT_FIELDS if side == "front" else BACK_FIELDS
                fmap: dict[str, tuple[str | None, float | None]] = {}
                for fname in active:
                    r = res_map[f"{entry['id']}__{fname}"]
                    fmap[fname] = (r["text"], r["confidence"])
                preds_by_item[entry["id"]] = (fmap, loc_meta[entry["id"]]["localized"])

        clean_score = _score_predictions(clean_entries, gt_dict, preds_by_item)
        stress_score = _score_predictions(stress_entries, gt_dict, preds_by_item)

        clean_errs = [loc_meta[e["id"]]["corner_err_px"] for e in clean_entries if loc_meta[e["id"]]["corner_err_px"] is not None]
        stress_errs = [loc_meta[e["id"]]["corner_err_px"] for e in stress_entries if loc_meta[e["id"]]["corner_err_px"] is not None]
        stage1_summary[method] = {
            "clean_loc_rate": round(100.0 * sum(1 for e in clean_entries if loc_meta[e["id"]]["localized"]) / len(clean_entries), 1),
            "stress_loc_rate": round(100.0 * sum(1 for e in stress_entries if loc_meta[e["id"]]["localized"]) / len(stress_entries), 1),
            "clean_corner_err_px": None if method in {"dbnet_anchor", "feature_homography_roi"} else (round(float(np.mean(clean_errs)), 1) if clean_errs else None),
            "stress_corner_err_px": None if method == "dbnet_anchor" else (round(float(np.mean(stress_errs)), 1) if stress_errs else None),
            "median_loc_ms": round(float(np.median([loc_meta[e["id"]]["elapsed_ms"] for e in all_entries])), 1),
            "clean": clean_score,
            "stress": stress_score,
        }
        print(
            f"  -> {method:<24} | Clean Post-EM={clean_score['post_em']}% | "
            f"Stress Post-EM={stress_score['post_em']}% | med_loc={stage1_summary[method]['median_loc_ms']}ms"
        )

    # Pick best ROI localizer for Stage 2 & Stage 3a (prefer highest stress+clean post_em among ROI methods A & D)
    roi_candidates = ["hybrid_rectify_anchor", "contour_roi"]
    best_roi_localizer = max(
        roi_candidates,
        key=lambda m: (stage1_summary[m]["clean"]["post_em"] + stage1_summary[m]["stress"]["post_em"]),
    )
    print(f"  [Selected Best ROI Localizer for Stage 2 & Stage 3a]: {best_roi_localizer}")

    # ------------------------------------------------------------------
    # Stage 2: 5 Preprocessing Strategies Ablation (Best ROI Localizer + RapidOCR)
    # ------------------------------------------------------------------
    print(f"\n=== Stage 2: Preprocessing Ablation (5 Strategies on {best_roi_localizer} + RapidOCR) ===")
    stage2_summary: dict[str, Any] = {}
    stage2_crop_paths: dict[str, dict[str, dict[str, str]]] = {}

    for pre in PREPROCESS_STRATEGIES:
        pre_dir = OUTPUTS_DIR / "cache" / "stage2" / pre
        pre_dir.mkdir(parents=True, exist_ok=True)
        tasks = []
        stage2_crop_paths[pre] = {}

        for entry in all_entries:
            eid = entry["id"]
            stage2_crop_paths[pre][eid] = {}
            for fname, raw_crop_path in stage1_loc_cache[best_roi_localizer][eid]["crops"].items():
                crop_bgr = load_image_bgr(raw_crop_path)
                proc_bgr = apply_preprocess(crop_bgr, pre, field_name=fname)
                p_path = save_image_bgr(pre_dir / f"{eid}_{fname}.png", proc_bgr)
                stage2_crop_paths[pre][eid][fname] = str(p_path.resolve())
                tasks.append(
                    {
                        "task_id": f"{eid}__{fname}",
                        "mode": "crop",
                        "image_path": str(p_path.resolve()),
                        "field_name": fname,
                    }
                )

        w_out = _run_worker_batch("rapidocr", tasks, mode="crop", tag=f"stage2_{pre}")
        res_map = {r["task_id"]: r for r in w_out["results"]}
        preds_by_item = {}
        for entry in all_entries:
            eid = entry["id"]
            active = FRONT_FIELDS if entry["side"] == "front" else BACK_FIELDS
            fmap = {fname: (res_map[f"{eid}__{fname}"]["text"], res_map[f"{eid}__{fname}"]["confidence"]) for fname in active}
            preds_by_item[eid] = (fmap, stage1_loc_cache[best_roi_localizer][eid]["localized"])

        clean_score = _score_predictions(clean_entries, gt_dict, preds_by_item)
        stress_score = _score_predictions(stress_entries, gt_dict, preds_by_item)
        stage2_summary[pre] = {"clean": clean_score, "stress": stress_score}
        print(
            f"  -> {pre:<20} | Clean Post-EM={clean_score['post_em']}% (CER={clean_score['post_cer']}%) | "
            f"Stress Post-EM={stress_score['post_em']}% (CER={stress_score['post_cer']}%)"
        )

    top1_pre = max(
        PREPROCESS_STRATEGIES,
        key=lambda p: (stage2_summary[p]["clean"]["post_em"] + stage2_summary[p]["stress"]["post_em"], -stage2_summary[p]["stress"]["post_cer"]),
    )
    best_global_pre = max(
        GLOBAL_PREPROCESS_STRATEGIES,
        key=lambda p: (stage2_summary[p]["clean"]["post_em"] + stage2_summary[p]["stress"]["post_em"], -stage2_summary[p]["stress"]["post_cer"]),
    )
    print(f"  [Selected Stage 2 Top-1]: {top1_pre} | [Best Global for Full-Image Mode]: {best_global_pre}")

    # ------------------------------------------------------------------
    # Stage 3a: 4 OCR Engines in Isolated Subprocesses (ROI Crop Mode)
    # ------------------------------------------------------------------
    print(f"\n=== Stage 3a: 4 OCR Engines — ROI Crop Mode (Preprocess={top1_pre}) ===")
    stage3_roi_summary: dict[str, Any] = {}

    roi_runs: list[tuple[str, str, str]] = [
        (eng, top1_pre, f"{eng}_roi_{top1_pre}") for eng in OCR_ENGINE_IDS
    ]
    if top1_pre != "adaptive_binarize":
        roi_runs.append(("tesseract", "adaptive_binarize", "tesseract_roi_adaptive_binarize"))

    for eng, pre_name, run_key in roi_runs:
        tasks = []
        for entry in all_entries:
            eid = entry["id"]
            for fname, p_path in stage2_crop_paths[pre_name][eid].items():
                tasks.append(
                    {
                        "task_id": f"{eid}__{fname}",
                        "mode": "crop",
                        "image_path": p_path,
                        "field_name": fname,
                    }
                )

        w_out = _run_worker_batch(eng, tasks, mode="crop", tag=f"stage3a_{run_key}")
        res_map = {r["task_id"]: r for r in w_out["results"]}
        preds_by_item = {}
        card_times_clean, card_times_stress = [], []

        for entry in all_entries:
            eid = entry["id"]
            active = FRONT_FIELDS if entry["side"] == "front" else BACK_FIELDS
            fmap = {}
            card_ms = 0.0
            for fname in active:
                r = res_map[f"{eid}__{fname}"]
                fmap[fname] = (r["text"], r["confidence"])
                card_ms += float(r["warm_inference_ms"])
            preds_by_item[eid] = (fmap, stage1_loc_cache[best_roi_localizer][eid]["localized"])
            if entry["split"] == "clean":
                card_times_clean.append(card_ms)
            else:
                card_times_stress.append(card_ms)

        clean_score = _score_predictions(clean_entries, gt_dict, preds_by_item)
        stress_score = _score_predictions(stress_entries, gt_dict, preds_by_item)
        all_times = card_times_clean + card_times_stress
        stage3_roi_summary[run_key] = {
            "engine": eng,
            "preprocess": pre_name,
            "cold_load_ms": w_out["cold_load_ms"],
            "peak_wset_mb": w_out["peak_wset_mb"],
            "warm_p50_ms": round(float(np.median(all_times)), 1),
            "warm_p95_ms": round(float(np.percentile(all_times, 95)), 1),
            "clean": clean_score,
            "stress": stress_score,
        }
        print(
            f"  -> {run_key:<32} | Clean Post-EM={clean_score['post_em']}% | "
            f"Stress Post-EM={stress_score['post_em']}% | warm_p50={stage3_roi_summary[run_key]['warm_p50_ms']}ms | "
            f"peak_wset={w_out['peak_wset_mb']}MB"
        )

    # ------------------------------------------------------------------
    # Stage 3b: 3 Detection-Capable OCR Engines — Full-Image Anchor Mode
    # ------------------------------------------------------------------
    print(f"\n=== Stage 3b: Full-Image Anchor Mode (Preprocess={best_global_pre}) ===")
    full_dir = OUTPUTS_DIR / "cache" / "stage3_full" / best_global_pre
    full_dir.mkdir(parents=True, exist_ok=True)
    full_tasks: list[dict[str, Any]] = []
    full_shapes: dict[str, tuple[int, int]] = {}
    for entry in all_entries:
        img = load_image_bgr(entry["image_path"])
        proc = apply_preprocess(img, best_global_pre, field_name=None)
        full_shapes[entry["id"]] = proc.shape[:2]
        fpath = save_image_bgr(full_dir / f"{entry['id']}.png", proc)
        full_tasks.append({"task_id": entry["id"], "mode": "full", "image_path": str(fpath.resolve()), "field_name": None})

    stage3_full_summary: dict[str, Any] = {}
    for eng in ("rapidocr", "paddleocr", "easyocr"):
        w_out = _run_worker_batch(eng, full_tasks, mode="full", tag=f"stage3b_{eng}_full")
        res_map = {r["task_id"]: r for r in w_out["results"]}
        preds_by_item = {}
        all_times = []
        for entry in all_entries:
            eid = entry["id"]
            r = res_map[eid]
            all_times.append(float(r["warm_inference_ms"]))
            boxes = [TextBox.from_dict(b) for b in r.get("boxes", [])]
            mapped = map_textboxes_to_fields(boxes, entry["side"], full_shapes[eid])
            preds_by_item[eid] = (mapped, len(boxes) > 0)

        clean_score = _score_predictions(clean_entries, gt_dict, preds_by_item)
        stress_score = _score_predictions(stress_entries, gt_dict, preds_by_item)
        stage3_full_summary[eng] = {
            "engine": eng,
            "preprocess": best_global_pre,
            "cold_load_ms": w_out["cold_load_ms"],
            "peak_wset_mb": w_out["peak_wset_mb"],
            "warm_p50_ms": round(float(np.median(all_times)), 1),
            "warm_p95_ms": round(float(np.percentile(all_times, 95)), 1),
            "clean": clean_score,
            "stress": stress_score,
        }
        print(
            f"  -> {eng:<12} (full) | Clean Post-EM={clean_score['post_em']}% | "
            f"Stress Post-EM={stress_score['post_em']}% | warm_p50={stage3_full_summary[eng]['warm_p50_ms']}ms | "
            f"peak_wset={w_out['peak_wset_mb']}MB"
        )

    summary = {
        "best_roi_localizer": best_roi_localizer,
        "top1_preprocess": top1_pre,
        "best_global_preprocess": best_global_pre,
        "stage1_localization": stage1_summary,
        "stage2_preprocessing": stage2_summary,
        "stage3_roi_ocr": stage3_roi_summary,
        "stage3_full_ocr": stage3_full_summary,
    }

    md_text = _render_masked_markdown_tables(summary)
    assert_no_pii_in_text(md_text, gt_dict, target_label="outputs/masked_tables.md")

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    md_path = OUTPUTS_DIR / "masked_tables.md"
    md_path.write_text(md_text, encoding="utf-8")

    summary_json_text = json.dumps(summary, ensure_ascii=False, indent=2)
    assert_no_pii_in_text(summary_json_text, gt_dict, target_label="outputs/benchmark_summary_masked.json")
    (OUTPUTS_DIR / "benchmark_summary_masked.json").write_text(summary_json_text, encoding="utf-8")

    print(f"\n[DONE] Masked quantitative tables written to {md_path} (PII plaintext scan PASSED).")
    return summary


def _render_masked_markdown_tables(summary: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("## Stage 1：4 種邊界與欄位定位方法比較（固定原圖 BGR + RapidOCR）\n")
    lines.append(
        "| 定位方法 | Clean 定位率 | Stress 定位率 | Clean 角點誤差 (px) | Stress 角點誤差 (px) | 中位定位耗時 (ms) | Clean Post-EM | Stress Post-EM | Stress Post-CER |"
    )
    lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
    for m, d in summary["stage1_localization"].items():
        c_err = "N/A" if d["clean_corner_err_px"] is None else f"{d['clean_corner_err_px']}"
        s_err = "N/A" if d["stress_corner_err_px"] is None else f"{d['stress_corner_err_px']}"
        c_em = "N/A (模板洩漏)" if m == "feature_homography_roi" else f"{d['clean']['post_em']}%"
        lines.append(
            f"| `{m}` | {d['clean_loc_rate']}% | {d['stress_loc_rate']}% | {c_err} | {s_err} | "
            f"{d['median_loc_ms']} | {c_em} | {d['stress']['post_em']}% | {d['stress']['post_cer']}% |"
        )

    lines.append(f"\n## Stage 2：5 種影像前處理策略消融（固定 `{summary['best_roi_localizer']}` + RapidOCR）\n")
    lines.append("| 前處理策略 | Clean Raw-EM | Clean Post-EM | Clean Post-CER | Stress Raw-EM | Stress Post-EM | Stress Post-CER |")
    lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: |")
    for p, d in summary["stage2_preprocessing"].items():
        lines.append(
            f"| `{p}` | {d['clean']['raw_em']}% | {d['clean']['post_em']}% | {d['clean']['post_cer']}% | "
            f"{d['stress']['raw_em']}% | {d['stress']['post_em']}% | {d['stress']['post_cer']}% |"
        )

    lines.append(f"\n## Stage 3a：4 套本地 OCR 引擎 — ROI 裁切模式（固定 `{summary['best_roi_localizer']}`）\n")
    lines.append(
        "| 引擎 / 前處理 | Clean Raw-EM | Clean Post-EM | Stress Post-EM | Stress Post-CER | 空白欄正確率 (Stress) | 校驗通過率 (Stress) | 冷啟動 (ms) | 熱推論 p50 / p95 (ms, N=14) | 峰值記憶體 peak_wset (MB) |"
    )
    lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
    for k, d in summary["stage3_roi_ocr"].items():
        b_spec = "N/A" if d["stress"]["blank_spec"] is None else f"{d['stress']['blank_spec']}%"
        v_pass = "N/A" if d["stress"]["val_pass"] is None else f"{d['stress']['val_pass']}%"
        lines.append(
            f"| `{d['engine']}` (`{d['preprocess']}`) | {d['clean']['raw_em']}% | {d['clean']['post_em']}% | "
            f"{d['stress']['post_em']}% | {d['stress']['post_cer']}% | {b_spec} | {v_pass} | "
            f"{d['cold_load_ms']} | {d['warm_p50_ms']} / {d['warm_p95_ms']} | {d['peak_wset_mb']} |"
        )

    lines.append(f"\n## Stage 3b：3 套具偵測能力引擎 — 全圖錨點模式（前處理 `{summary['best_global_preprocess']}`，`max_side=1600`）\n")
    lines.append(
        "| 引擎 | Clean Raw-EM | Clean Post-EM | Stress Post-EM | Stress Post-CER | 空白欄正確率 (Stress) | 校驗通過率 (Stress) | 冷啟動 (ms) | 熱推論 p50 / p95 (ms, N=14) | 峰值記憶體 peak_wset (MB) |"
    )
    lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
    for eng, d in summary["stage3_full_ocr"].items():
        b_spec = "N/A" if d["stress"]["blank_spec"] is None else f"{d['stress']['blank_spec']}%"
        v_pass = "N/A" if d["stress"]["val_pass"] is None else f"{d['stress']['val_pass']}%"
        lines.append(
            f"| `{eng}` | {d['clean']['raw_em']}% | {d['clean']['post_em']}% | "
            f"{d['stress']['post_em']}% | {d['stress']['post_cer']}% | {b_spec} | {v_pass} | "
            f"{d['cold_load_ms']} | {d['warm_p50_ms']} / {d['warm_p95_ms']} | {d['peak_wset_mb']} |"
        )

    lines.append("\n## Clean Baseline 遮罩後欄位輸出對照（ROI 模式，所有真實個資皆已強制遮罩）\n")
    roi_keys = list(summary["stage3_roi_ocr"].keys())
    header = "| 欄位 | " + " | ".join(f"`{k}`" for k in roi_keys) + " |"
    sep = "| :--- | " + " | ".join(":---" for _ in roi_keys) + " |"
    lines.append(header)
    lines.append(sep)
    for side, flist in (("front", FRONT_FIELDS), ("back", BACK_FIELDS)):
        for fname in flist:
            row_vals = [
                summary["stage3_roi_ocr"][k]["clean"]["masked_clean"].get(side, {}).get(fname, "-")
                for k in roi_keys
            ]
            lines.append(f"| {FIELD_LABELS[fname]} (`{fname}`) | " + " | ".join(row_vals) + " |")

    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run 3-stage Taiwan ID Card OCR benchmark.")
    parser.add_argument("--gt", default="ground_truth.local.json", help="Path to local ground truth JSON.")
    args = parser.parse_args()
    run_benchmark(Path(args.gt))
    return 0


if __name__ == "__main__":
    sys.exit(main())
