"""Fail-closed horizontal-line row segmentation, OCR-free label template matching,
and chromatic (blue/red) value extraction using Pillow + NumPy only.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PIL import Image

from ocr_pipeline.schema import CANONICAL_FIELDS, STOP_LABELS, CropItem

# Default segmentation constants (B3)
GRAY_MIN = 50
GRAY_MAX = 230
GRAY_MAX_CHROMA = 20
HORIZ_LINE_COVERAGE = 0.70

BLACK_MAX_RGB = 90
BLACK_MAX_CHROMA = 30
LABEL_MERGE_GAP_PX = 14
LABEL_MIN_WIDTH_PX = 16
LABEL_MIN_PIXELS = 15

CHROMA_THRESHOLD = 40
BLANK_MIN_PIXELS = 8
BLANK_MIN_HEIGHT_PX = 6

NOMINAL_LINE_HEIGHT_PX = 15
MULTILINE_SPLIT_THRESHOLD_PX = 24  # ~1.6x nominal line height

UPSCALE_FACTOR = 3
WHITE_PAD_PX = 16
TEMPLATE_NORM_HEIGHT = 24
TEMPLATE_MATCH_THRESHOLD = 0.55

DEFAULT_TEMPLATE_DIR = Path(__file__).resolve().parents[2] / "assets" / "label_templates"


class PiiBoundaryError(RuntimeError):
    """Raised when the Row-0 PII separator before 【查詢車號】 cannot be verified."""


def _find_contiguous_runs(mask_1d: np.ndarray, max_gap: int = 0) -> list[tuple[int, int]]:
    """Return inclusive [start, end] index spans where mask_1d is True, merging small gaps."""
    idx = np.flatnonzero(mask_1d)
    if idx.size == 0:
        return []
    runs: list[tuple[int, int]] = []
    start = int(idx[0])
    prev = int(idx[0])
    for cur_val in idx[1:]:
        cur = int(cur_val)
        if cur - prev <= max_gap + 1:
            prev = cur
        else:
            runs.append((start, prev))
            start = cur
            prev = cur
    runs.append((start, prev))
    return runs


def slice_table_rows(rgb: np.ndarray) -> list[tuple[int, int, np.ndarray]]:
    """Slice table into row strips bounded by horizontal gray separator lines.

    Returns a list of (y_start, y_end, strip_rgb) tuples.
    """
    h, w, _ = rgb.shape
    r = rgb[:, :, 0].astype(np.int16)
    g = rgb[:, :, 1].astype(np.int16)
    b = rgb[:, :, 2].astype(np.int16)
    max_c = np.maximum(np.maximum(r, g), b)
    min_c = np.minimum(np.minimum(r, g), b)
    chroma = max_c - min_c

    is_gray = (min_c >= GRAY_MIN) & (max_c <= GRAY_MAX) & (chroma <= GRAY_MAX_CHROMA)
    row_cov = is_gray.mean(axis=1)
    sep_runs = _find_contiguous_runs(row_cov >= HORIZ_LINE_COVERAGE, max_gap=2)

    if len(sep_runs) < 2:
        return []

    strips: list[tuple[int, int, np.ndarray]] = []
    for i in range(len(sep_runs) - 1):
        y0 = sep_runs[i][1] + 1
        y1 = sep_runs[i + 1][0]
        if y1 - y0 >= 14:
            strips.append((y0, y1, rgb[y0:y1, :, :]))
    return strips


def extract_black_label_spans(strip_rgb: np.ndarray) -> list[tuple[int, int, np.ndarray]]:
    """Locate 1-2 black 【欄位名】 horizontal spans inside a row strip.

    Returns list of (x0, x1, binary_ink_crop) tuples sorted left-to-right.
    """
    h, w, _ = strip_rgb.shape
    margin_x = 5
    margin_y = 3
    inner = strip_rgb[margin_y : max(margin_y + 1, h - margin_y), margin_x : max(margin_x + 1, w - margin_x)]
    if inner.size == 0:
        return []

    r = inner[:, :, 0].astype(np.int16)
    g = inner[:, :, 1].astype(np.int16)
    b = inner[:, :, 2].astype(np.int16)
    max_c = np.maximum(np.maximum(r, g), b)
    min_c = np.minimum(np.minimum(r, g), b)
    chroma = max_c - min_c

    black_mask = (max_c <= BLACK_MAX_RGB) & (chroma <= BLACK_MAX_CHROMA)
    # Defensively clear any leftover horizontal table border line inside the strip
    border_rows = black_mask.mean(axis=1) >= 0.50
    if border_rows.any():
        black_mask[border_rows, :] = False

    col_has_ink = black_mask.any(axis=0)
    x_runs = _find_contiguous_runs(col_has_ink, max_gap=LABEL_MERGE_GAP_PX)

    spans: list[tuple[int, int, np.ndarray]] = []
    for rx0, rx1 in x_runs:
        sub_mask = black_mask[:, rx0 : rx1 + 1]
        if int(sub_mask.sum()) < LABEL_MIN_PIXELS:
            continue
        ys = np.flatnonzero(sub_mask.any(axis=1))
        xs = np.flatnonzero(sub_mask.any(axis=0))
        if ys.size == 0 or xs.size == 0:
            continue
        ty0, ty1 = int(ys[0]), int(ys[-1])
        tx0, tx1 = int(xs[0]), int(xs[-1])
        tight = sub_mask[ty0 : ty1 + 1, tx0 : tx1 + 1]
        if tight.shape[1] < LABEL_MIN_WIDTH_PX:
            continue
        abs_x0 = margin_x + rx0 + tx0
        abs_x1 = margin_x + rx0 + tx1
        spans.append((abs_x0, abs_x1, tight))
    return spans


def normalize_binary_mask(mask: np.ndarray, target_h: int = TEMPLATE_NORM_HEIGHT) -> np.ndarray:
    """Resize a tight boolean ink mask to fixed height preserving aspect ratio."""
    h, w = mask.shape
    scale = target_h / max(1, h)
    new_w = max(4, int(round(w * scale)))
    img = Image.fromarray((mask.astype(np.uint8) * 255), mode="L")
    resized = img.resize((new_w, target_h), Image.Resampling.BILINEAR)
    arr = np.asarray(resized, dtype=np.float32) / 255.0
    return arr


class LabelTemplateBank:
    """Closed-vocabulary OCR-free template matcher for the 33 canonical labels + stop markers."""

    def __init__(self, templates: dict[str, list[np.ndarray]]) -> None:
        self.templates = templates

    @classmethod
    def load(cls, template_dir: Path = DEFAULT_TEMPLATE_DIR) -> "LabelTemplateBank":
        manifest_path = template_dir / "manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(
                f"Label template manifest not found at {manifest_path}. "
                "Run `python scripts/build_label_templates.py` first."
            )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        templates: dict[str, list[np.ndarray]] = {}
        for label, filenames in manifest.items():
            arrays: list[np.ndarray] = []
            for fname in filenames:
                with Image.open(template_dir / fname) as img:
                    arr = np.asarray(img.convert("L"), dtype=np.float32) / 255.0
                    arrays.append(arr)
            templates[label] = arrays
        return cls(templates)

    def match(self, black_mask: np.ndarray) -> tuple[str | None, float]:
        """Match a tight black-ink label crop against the closed vocabulary."""
        query = normalize_binary_mask(black_mask)
        qh, qw = query.shape
        q_flat = query - query.mean()
        q_norm = float(np.linalg.norm(q_flat))
        if q_norm < 1e-6:
            return None, 0.0

        best_label: str | None = None
        best_score = -1.0

        for label, tmpl_list in self.templates.items():
            for tmpl in tmpl_list:
                th, tw = tmpl.shape
                # Fast aspect-ratio width pre-filter
                if abs(tw - qw) / max(tw, qw) > 0.28:
                    continue
                if tw != qw:
                    t_img = Image.fromarray((tmpl * 255).astype(np.uint8), mode="L")
                    t_arr = np.asarray(t_img.resize((qw, qh), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
                else:
                    t_arr = tmpl
                t_flat = t_arr - t_arr.mean()
                t_norm = float(np.linalg.norm(t_flat))
                if t_norm < 1e-6:
                    continue
                ncc = float(np.dot(q_flat.ravel(), t_flat.ravel()) / (q_norm * t_norm))
                if ncc > best_score:
                    best_score = ncc
                    best_label = label

        return best_label, best_score


def _render_chromatic_crop(
    sub_rgb: np.ndarray,
    sub_chroma_mask: np.ndarray,
    upscale: int = 2,
    pad_x: int = 12,
    pad_y: int = 8,
) -> np.ndarray:
    """Convert colored (blue/red) text on white background to crisp grayscale via min(R,G,B).

    Because pure white -> 255 and pure blue/red -> 0, taking min(R,G,B) preserves
    100% of thin serif strokes and anti-aliased edges without threshold erosion.
    """
    gray = np.min(sub_rgb, axis=2).astype(np.uint8)
    # Suppress faint near-white background noise (> 245 -> 255)
    gray[gray > 245] = 255

    pil_gray = Image.fromarray(gray, mode="L")
    new_w = max(1, pil_gray.width * upscale)
    new_h = max(1, pil_gray.height * upscale)
    upscaled = pil_gray.resize((new_w, new_h), Image.Resampling.BICUBIC)

    canvas = Image.new("RGB", (new_w + 2 * pad_x, new_h + 2 * pad_y), (255, 255, 255))
    canvas.paste(upscaled.convert("RGB"), (pad_x, pad_y))
    return np.asarray(canvas, dtype=np.uint8)


def _extract_value_subcrops(region_rgb: np.ndarray) -> tuple[list[np.ndarray], bool, int]:
    """Extract 1+ single-line upscaled RGB subcrops from a value region."""
    if region_rgb.size == 0:
        return [], True, 0

    r = region_rgb[:, :, 0].astype(np.int16)
    g = region_rgb[:, :, 1].astype(np.int16)
    b = region_rgb[:, :, 2].astype(np.int16)
    max_c = np.maximum(np.maximum(r, g), b)
    min_c = np.minimum(np.minimum(r, g), b)
    chroma_mask = (max_c - min_c) > CHROMA_THRESHOLD

    pixel_count = int(chroma_mask.sum())
    if pixel_count < BLANK_MIN_PIXELS:
        return [], True, pixel_count

    ys = np.flatnonzero(chroma_mask.any(axis=1))
    xs = np.flatnonzero(chroma_mask.any(axis=0))
    if ys.size == 0 or xs.size == 0:
        return [], True, pixel_count

    y0, y1 = int(ys[0]), int(ys[-1])
    x0, x1 = int(xs[0]), int(xs[-1])
    bbox_h = y1 - y0 + 1
    if bbox_h < BLANK_MIN_HEIGHT_PX:
        return [], True, pixel_count

    # Pad tight crop by 1px inside region bounds to preserve anti-aliased edges
    py0 = max(0, y0 - 1)
    py1 = min(region_rgb.shape[0], y1 + 2)
    px0 = max(0, x0 - 1)
    px1 = min(region_rgb.shape[1], x1 + 2)

    tight_rgb = region_rgb[py0:py1, px0:px1, :]
    tight_mask = chroma_mask[py0:py1, px0:px1]

    # Multi-line sub-splitting via 1D horizontal ink projection (B3)
    sub_images: list[np.ndarray] = []
    if bbox_h > MULTILINE_SPLIT_THRESHOLD_PX:
        row_has_ink = tight_mask.any(axis=1)
        line_runs = _find_contiguous_runs(row_has_ink, max_gap=1)
        for ly0, ly1 in line_runs:
            if ly1 - ly0 + 1 < BLANK_MIN_HEIGHT_PX:
                continue
            sub_m = tight_mask[ly0 : ly1 + 1, :]
            sub_xs = np.flatnonzero(sub_m.any(axis=0))
            if sub_xs.size == 0:
                continue
            sx0 = max(0, int(sub_xs[0]) - 1)
            sx1 = min(tight_rgb.shape[1], int(sub_xs[-1]) + 2)
            sub_images.append(_render_chromatic_crop(tight_rgb[ly0 : ly1 + 1, sx0:sx1, :], sub_m[:, sx0:sx1]))
    else:
        sub_images.append(_render_chromatic_crop(tight_rgb, tight_mask))

    if not sub_images:
        return [], True, pixel_count
    return sub_images, False, pixel_count


def extract_field_crops(
    rgb: np.ndarray,
    templates: LabelTemplateBank,
) -> tuple[list[CropItem], list[str]]:
    """Segment a vehicle registration screenshot into ordered field CropItems.

    Fail-closed PII guarantee: verifies horizontal separator above 【查詢車號】
    before discarding Row 0. Raises PiiBoundaryError if unverified.
    """
    strips = slice_table_rows(rgb)
    if len(strips) < 3:
        raise PiiBoundaryError("pii_boundary_unverified:too_few_table_rows")

    # Fail-closed check: Row 0 is the query PII header; strip[1] MUST begin with 【查詢車號】
    first_data_spans = extract_black_label_spans(strips[1][2])
    if not first_data_spans:
        raise PiiBoundaryError("pii_boundary_unverified:no_label_in_row_1")

    first_label, first_score = templates.match(first_data_spans[0][2])
    if first_label != "查詢車號" or first_score < TEMPLATE_MATCH_THRESHOLD:
        raise PiiBoundaryError(
            f"pii_boundary_unverified:expected_查詢車號_got_{first_label}({first_score:.2f})"
        )

    crops: list[CropItem] = []
    segment_warnings: list[str] = []
    seen_keys: set[str] = set()
    canonical_set = set(CANONICAL_FIELDS)

    # Start strictly from strips[1:] — strips[0] (PII header) is never touched again
    for row_idx, (_, _, strip_rgb) in enumerate(strips[1:], start=1):
        spans = extract_black_label_spans(strip_rgb)
        if not spans:
            # Rows with 0 black spans (e.g., blue 【里程數資訊】 header) terminate data extraction
            break

        matched_spans: list[tuple[int, int, str | None, float]] = []
        stop_reached = False
        for sx0, sx1, smask in spans:
            lbl, score = templates.match(smask)
            if lbl in STOP_LABELS and score >= TEMPLATE_MATCH_THRESHOLD:
                stop_reached = True
                break
            matched_spans.append((sx0, sx1, lbl, score))

        if stop_reached:
            break

        strip_w = strip_rgb.shape[1]
        for idx, (sx0, sx1, lbl, score) in enumerate(matched_spans):
            if lbl is None or score < TEMPLATE_MATCH_THRESHOLD or lbl not in canonical_set:
                segment_warnings.append(f"unmatched_label:row{row_idx}_col{idx}:{lbl}({score:.2f})")
                continue

            val_x0 = sx1 + 2
            val_x1 = (matched_spans[idx + 1][0] - 2) if (idx + 1 < len(matched_spans)) else (strip_w - 4)
            if val_x1 <= val_x0:
                crops.append(CropItem(field_key=lbl, sub_images_rgb=[], is_blank=True, color_pixel_count=0))
                seen_keys.add(lbl)
                continue

            region_rgb = strip_rgb[1:-1, val_x0:val_x1, :]
            sub_imgs, is_blank, px_cnt = _extract_value_subcrops(region_rgb)
            crops.append(
                CropItem(
                    field_key=lbl,
                    sub_images_rgb=sub_imgs,
                    is_blank=is_blank,
                    color_pixel_count=px_cnt,
                )
            )
            seen_keys.add(lbl)

    return crops, segment_warnings
