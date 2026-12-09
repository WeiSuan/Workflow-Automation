"""ISO ID-1 normalized field ROI templates and stateless anchor-based TextBox field mapper."""

from __future__ import annotations

import re
from typing import Any

from src.utils import BACK_FIELDS, FRONT_FIELDS, TextBox

# Normalized [x1, y1, x2, y2] value ROIs on canonical 1028x648 Taiwan ID card plane
FRONT_ROIS: dict[str, tuple[float, float, float, float]] = {
    "name": (0.125, 0.430, 0.560, 0.595),
    "birth_date": (0.125, 0.630, 0.560, 0.775),
    "gender": (0.745, 0.630, 0.880, 0.765),
    "id_number": (0.610, 0.790, 0.970, 0.940),
    "issue_date": (0.130, 0.800, 0.570, 0.940),
}

BACK_ROIS: dict[str, tuple[float, float, float, float]] = {
    "father": (0.120, 0.020, 0.485, 0.170),
    "mother": (0.550, 0.020, 0.950, 0.170),
    "spouse": (0.175, 0.175, 0.485, 0.315),
    "military_service": (0.580, 0.175, 0.955, 0.315),
    "birthplace": (0.160, 0.315, 0.680, 0.465),
    "address": (0.155, 0.455, 0.955, 0.700),
}

# Expected printed label anchor positions (normalized [x1, y1, x2, y2]) on 1028x648 plane
FRONT_LABEL_EXPECTED: dict[str, tuple[float, float, float, float]] = {
    "name": (0.020, 0.460, 0.130, 0.565),
    "birth_date": (0.020, 0.615, 0.135, 0.770),
    "gender": (0.695, 0.645, 0.785, 0.750),
    "id_number": (0.615, 0.735, 0.775, 0.805),
    "issue_date": (0.020, 0.810, 0.140, 0.920),
}

BACK_LABEL_EXPECTED: dict[str, tuple[float, float, float, float]] = {
    "father": (0.045, 0.040, 0.115, 0.150),
    "mother": (0.485, 0.040, 0.555, 0.150),
    "spouse": (0.045, 0.190, 0.175, 0.300),
    "military_service": (0.485, 0.190, 0.615, 0.300),
    "birthplace": (0.045, 0.330, 0.175, 0.445),
    "address": (0.045, 0.500, 0.175, 0.655),
}

# Invariant printed label keyword matchers
LABEL_PATTERNS: dict[str, list[str]] = {
    "name": ["姓名", "姓"],
    "birth_date": ["出生", "年月日"],
    "gender": ["性別", "性别"],
    "id_number": ["統一編號", "统一编号", "編號"],
    "issue_date": ["發證日期", "发证日期", "發證"],
    "father": ["父"],
    "mother": ["母"],
    "spouse": ["配偶"],
    "military_service": ["役別", "役别"],
    "birthplace": ["出生地"],
    "address": ["住址"],
}

_HOLOGRAM_NOISE = re.compile(r"^[A-Za-z0-9\s\.\-_]+$")
_GREEN_SERIAL_RE = re.compile(r"^\d{8,12}$")
_ID_VALUE_RE = re.compile(r"[A-Z][12]\d{8}")


def get_rois_for_side(side: str) -> dict[str, tuple[float, float, float, float]]:
    return FRONT_ROIS if side == "front" else BACK_ROIS


def get_label_expected_for_side(side: str) -> dict[str, tuple[float, float, float, float]]:
    return FRONT_LABEL_EXPECTED if side == "front" else BACK_LABEL_EXPECTED


def crop_normalized_roi(
    image_bgr: Any,
    norm_box: tuple[float, float, float, float],
    pad_px: int = 2,
) -> Any:
    h, w = image_bgr.shape[:2]
    x1 = max(0, int(round(norm_box[0] * w)) - pad_px)
    y1 = max(0, int(round(norm_box[1] * h)) - pad_px)
    x2 = min(w, int(round(norm_box[2] * w)) + pad_px)
    y2 = min(h, int(round(norm_box[3] * h)) + pad_px)
    return image_bgr[y1:y2, x1:x2].copy()


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _find_label_anchors(
    boxes: list[TextBox],
    side: str,
    img_w: int,
    img_h: int,
) -> dict[str, TextBox]:
    """Match detected TextBoxes to invariant printed field labels."""
    active = FRONT_FIELDS if side == "front" else BACK_FIELDS
    anchors: dict[str, TextBox] = {}
    for field_name in active:
        keywords = LABEL_PATTERNS[field_name]
        best_box: TextBox | None = None
        best_score = -1.0
        for box in boxes:
            txt = _compact(box.text)
            if not txt:
                continue
            cx, cy = box.center
            nx, ny = cx / max(img_w, 1), cy / max(img_h, 1)
            # Exclude back bottom barcode/serial area
            if side == "back" and ny > 0.72:
                continue
            # Match keywords
            matched = False
            for kw in keywords:
                if field_name in {"father", "mother"}:
                    # Single-char label: must appear at start or standalone and near expected x
                    if (txt == kw or txt.startswith(kw)) and (
                        (field_name == "father" and nx < 0.30 and ny < 0.28)
                        or (field_name == "mother" and 0.35 < nx < 0.72 and ny < 0.28)
                    ):
                        matched = True
                        break
                else:
                    if kw in txt:
                        matched = True
                        break
            if matched:
                score = box.confidence + (0.2 if txt in keywords else 0.0)
                if score > best_score:
                    best_score = score
                    best_box = box
        if best_box is not None:
            anchors[field_name] = best_box
    return anchors


def _strip_label_from_merged(field_name: str, text: str) -> str:
    compact = _compact(text)
    for kw in LABEL_PATTERNS.get(field_name, []):
        if compact.startswith(kw) and len(compact) > len(kw):
            return compact[len(kw):]
    return ""


def _sort_boxes_reading_order(boxes: list[TextBox], multiline: bool = False) -> list[TextBox]:
    if not boxes:
        return []
    if not multiline:
        return sorted(boxes, key=lambda b: b.center[0])
    # Group into lines by vertical overlap, then sort left-to-right within each line
    sorted_y = sorted(boxes, key=lambda b: b.center[1])
    lines: list[list[TextBox]] = []
    for box in sorted_y:
        _, y1, _, y2 = box.bbox
        bh = max(y2 - y1, 1.0)
        placed = False
        for line in lines:
            ref_y = sum(b.center[1] for b in line) / len(line)
            if abs(box.center[1] - ref_y) < 0.65 * bh:
                line.append(box)
                placed = True
                break
        if not placed:
            lines.append([box])
    lines.sort(key=lambda ln: sum(b.center[1] for b in ln) / len(ln))
    ordered: list[TextBox] = []
    for ln in lines:
        ordered.extend(sorted(ln, key=lambda b: b.center[0]))
    return ordered


def map_textboxes_to_fields(
    boxes: list[TextBox],
    side: str,
    image_shape: tuple[int, int],
) -> dict[str, tuple[str | None, float | None]]:
    """Stateless anchor-bounded spatial mapper from full-image TextBoxes to fixed fields.

    Shared by Stage 1 Method C (`dbnet_anchor`) and Stage 3 full-image OCR engines.
    """
    img_h, img_w = image_shape[:2]
    active_fields = FRONT_FIELDS if side == "front" else BACK_FIELDS
    anchors = _find_label_anchors(boxes, side, img_w, img_h)

    # Estimate card bounds from detected boxes / image extent as fallback
    rois = get_rois_for_side(side)
    expected_labels = get_label_expected_for_side(side)

    # Compute value zones in pixel coordinates, anchored to detected printed labels when available
    zones: dict[str, tuple[float, float, float, float]] = {}
    for fname in active_fields:
        rx1, ry1, rx2, ry2 = rois[fname]
        lx1, ly1, lx2, ly2 = expected_labels[fname]
        if fname in anchors:
            ax1, ay1, ax2, ay2 = anchors[fname].bbox
            # Shift expected ROI by anchor displacement (dx, dy)
            dx = ax1 - lx1 * img_w
            dy = ay1 - ly1 * img_h
            zx1 = max(0.0, rx1 * img_w + dx)
            zy1 = max(0.0, ry1 * img_h + dy)
            zx2 = min(float(img_w), rx2 * img_w + dx)
            zy2 = min(float(img_h), ry2 * img_h + dy)
            # Refine horizontal bounds using adjacent anchors on back side
            if side == "back" and fname == "father" and "mother" in anchors:
                zx2 = min(zx2, anchors["mother"].bbox[0] - 2.0)
            elif side == "back" and fname == "spouse" and "military_service" in anchors:
                zx2 = min(zx2, anchors["military_service"].bbox[0] - 2.0)
            zones[fname] = (zx1, zy1, zx2, zy2)
        else:
            zones[fname] = (rx1 * img_w, ry1 * img_h, rx2 * img_w, ry2 * img_h)

    anchor_ids = {id(b) for b in anchors.values()}
    mapped: dict[str, tuple[str | None, float | None]] = {}

    for fname in active_fields:
        zx1, zy1, zx2, zy2 = zones[fname]
        candidates: list[TextBox] = []

        # First check if the anchor box itself merged label + value (e.g., "性別 男", "役別 常兵備役")
        if fname in anchors:
            merged_val = _strip_label_from_merged(fname, anchors[fname].text)
            if merged_val:
                candidates.append(
                    TextBox(
                        polygon=anchors[fname].polygon,
                        text=merged_val,
                        confidence=anchors[fname].confidence,
                    )
                )

        for box in boxes:
            if id(box) in anchor_ids:
                continue
            txt = _compact(box.text)
            if not txt:
                continue
            cx, cy = box.center
            # Back exclusion zone: barcode & green serial number
            if side == "back" and (cy / max(img_h, 1)) > 0.72:
                continue
            if side == "back" and _GREEN_SERIAL_RE.match(txt):
                continue
            # Front hologram noise filter (TAIWAN / NTAIWA) on non-id fields
            if fname != "id_number" and _HOLOGRAM_NOISE.match(txt) and ("TAIW" in txt.upper() or "CHINA" in txt.upper()):
                continue

            if zx1 <= cx <= zx2 and zy1 <= cy <= zy2:
                # Special handling for id_number: prefer matching Taiwan ID token
                candidates.append(box)

        if not candidates:
            # Last resort for id_number: scan entire lower-right quadrant for regex match
            if fname == "id_number":
                for box in boxes:
                    m = _ID_VALUE_RE.search(_compact(box.text).upper())
                    if m:
                        candidates.append(TextBox(box.polygon, m.group(0), box.confidence))
                        break

        if not candidates:
            mapped[fname] = ("", None)
            continue

        ordered = _sort_boxes_reading_order(candidates, multiline=(fname == "address"))
        joined = " ".join(b.text.strip() for b in ordered if b.text.strip())
        avg_conf = sum(b.confidence for b in ordered) / len(ordered)
        mapped[fname] = (joined, round(avg_conf, 4))

    return mapped
