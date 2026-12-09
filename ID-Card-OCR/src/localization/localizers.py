"""Stage 1: 4 zero-training / pretrained boundary & field localization methods."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from src.localization.roi_templates import (
    _find_label_anchors,
    crop_normalized_roi,
    get_label_expected_for_side,
    get_rois_for_side,
    map_textboxes_to_fields,
)
from src.utils import (
    CANONICAL_HEIGHT,
    CANONICAL_WIDTH,
    MODELS_DIR,
    OUTPUTS_DIR,
    TextBox,
    load_image_bgr,
    resize_max_side,
)

LOCALIZER_METHODS = [
    "contour_roi",
    "feature_homography_roi",
    "dbnet_anchor",
    "hybrid_rectify_anchor",
]


@dataclass
class LocalizationResult:
    method: str
    localized: bool
    rectified_bgr: np.ndarray
    crops: dict[str, np.ndarray] = field(default_factory=dict)
    boxes: list[TextBox] | None = None
    mapped_fields: dict[str, tuple[str | None, float | None]] | None = None
    corners: list[list[float]] | None = None  # [[x_tl,y_tl],[x_tr,y_tr],[x_br,y_br],[x_bl,y_bl]]
    elapsed_ms: float = 0.0
    warnings: list[str] = field(default_factory=list)


def order_quad_points(pts: np.ndarray) -> np.ndarray:
    """Order 4 corner points clockwise: TL, TR, BR, BL."""
    pts = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    s = pts.sum(axis=1)
    diff = np.diff(pts, axis=1).reshape(-1)
    tl = pts[np.argmin(s)]
    br = pts[np.argmax(s)]
    tr = pts[np.argmin(diff)]
    bl = pts[np.argmax(diff)]
    return np.array([tl, tr, br, bl], dtype=np.float32)


def warp_card_from_corners(image_bgr: np.ndarray, corners: np.ndarray) -> np.ndarray:
    src = order_quad_points(corners)
    dst = np.array(
        [
            [0, 0],
            [CANONICAL_WIDTH - 1, 0],
            [CANONICAL_WIDTH - 1, CANONICAL_HEIGHT - 1],
            [0, CANONICAL_HEIGHT - 1],
        ],
        dtype=np.float32,
    )
    M = cv2.getPerspectiveTransform(src, dst)
    return cv2.warpPerspective(image_bgr, M, (CANONICAL_WIDTH, CANONICAL_HEIGHT))


def _crop_all_rois(rectified_bgr: np.ndarray, side: str) -> dict[str, np.ndarray]:
    rois = get_rois_for_side(side)
    return {fname: crop_normalized_roi(rectified_bgr, box) for fname, box in rois.items()}


def _detect_inner_card_quad(image_bgr: np.ndarray) -> tuple[np.ndarray | None, str]:
    """Sleeve-aware inner-card quad detector.

    Separates the bright warm-white inner Taiwan ID card from dark/cluttered backgrounds
    and transparent laminate sleeve margins using HSV value/saturation masking + contour filtering.
    """
    h, w = image_bgr.shape[:2]
    img_area = float(h * w)

    hsv = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2HSV)
    _, s_ch, v_ch = cv2.split(hsv)

    # Inner card has high brightness (V) and relatively low-to-moderate saturation compared to background/sleeve
    blur_v = cv2.GaussianBlur(v_ch, (5, 5), 0)
    otsu_t, _ = cv2.threshold(blur_v, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    v_thresh = max(int(otsu_t), 135)
    card_mask = ((blur_v >= v_thresh) & (s_ch <= 110)).astype(np.uint8) * 255

    # Run OPEN first to strip thin bright laminate-sleeve glare edges BEFORE closing internal text/photo holes
    k_open = cv2.getStructuringElement(cv2.MORPH_RECT, (max(15, w // 70), max(15, h // 55)))
    k_close = cv2.getStructuringElement(cv2.MORPH_RECT, (max(25, w // 40), max(25, h // 32)))
    card_mask = cv2.morphologyEx(card_mask, cv2.MORPH_OPEN, k_open)
    card_mask = cv2.morphologyEx(card_mask, cv2.MORPH_CLOSE, k_close)

    contours, _ = cv2.findContours(card_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = sorted(contours, key=cv2.contourArea, reverse=True)

    for cnt in contours[:5]:
        area = cv2.contourArea(cnt)
        if area < 0.15 * img_area or area > 0.96 * img_area:
            continue
        # Check minAreaRect rectangularity first (robust against rounded corners and minor sleeve glare)
        rect = cv2.minAreaRect(cnt)
        box = cv2.boxPoints(rect)
        ordered_rect = order_quad_points(box)
        rect_area = float(rect[1][0] * rect[1][1])
        w_r = np.linalg.norm(ordered_rect[1] - ordered_rect[0])
        h_r = np.linalg.norm(ordered_rect[3] - ordered_rect[0])

        peri = cv2.arcLength(cnt, True)
        for eps in (0.02, 0.03, 0.04):
            approx = cv2.approxPolyDP(cnt, eps * peri, True)
            if len(approx) == 4 and cv2.isContourConvex(approx):
                ordered = order_quad_points(approx)
                w_top = np.linalg.norm(ordered[1] - ordered[0])
                w_bot = np.linalg.norm(ordered[2] - ordered[3])
                h_l = np.linalg.norm(ordered[3] - ordered[0])
                h_r2 = np.linalg.norm(ordered[2] - ordered[1])
                avg_w = (w_top + w_bot) / 2.0
                avg_h = (h_l + h_r2) / 2.0
                # Ensure near-rectangular symmetry (top/bottom widths and left/right heights within 15%)
                if (
                    avg_h > 0
                    and 1.42 <= (avg_w / avg_h) <= 1.75
                    and min(w_top, w_bot) / max(w_top, w_bot, 1e-5) >= 0.85
                    and min(h_l, h_r2) / max(h_l, h_r2, 1e-5) >= 0.85
                ):
                    return ordered, "quad_hsv"

        if h_r > 0 and rect_area > 0 and (area / rect_area) >= 0.80 and 1.38 <= (w_r / h_r) <= 1.78:
            return ordered_rect, "min_area_rect_hsv"

    # Secondary fallback: Canny edge contour search (handles light-on-light backgrounds)
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 40, 140)
    edges = cv2.dilate(edges, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)), iterations=1)
    edge_cnts, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    edge_cnts = sorted(edge_cnts, key=cv2.contourArea, reverse=True)
    for cnt in edge_cnts[:5]:
        area = cv2.contourArea(cnt)
        if area < 0.15 * img_area or area > 0.96 * img_area:
            continue
        peri = cv2.arcLength(cnt, True)
        approx = cv2.approxPolyDP(cnt, 0.03 * peri, True)
        if len(approx) == 4:
            ordered = order_quad_points(approx)
            w_top = np.linalg.norm(ordered[1] - ordered[0])
            h_l = np.linalg.norm(ordered[3] - ordered[0])
            if h_l > 0 and 1.38 <= (w_top / h_l) <= 1.78:
                return ordered, "quad_canny"

    return None, "failed"


class BaseLocalizer(ABC):
    method_name: str = ""

    @abstractmethod
    def localize(self, image_bgr: np.ndarray, side: str) -> LocalizationResult:
        raise NotImplementedError


class ContourROILocalizer(BaseLocalizer):
    """Method A: Sleeve-aware OpenCV contour + perspective warp (1028x648) + fixed ID-1 ROI."""

    method_name = "contour_roi"

    def localize(self, image_bgr: np.ndarray, side: str) -> LocalizationResult:
        t0 = time.perf_counter()
        quad, mode = _detect_inner_card_quad(image_bgr)
        warnings: list[str] = []
        if quad is not None:
            rectified = warp_card_from_corners(image_bgr, quad)
            localized = True
            corners_list = quad.tolist()
        else:
            rectified = cv2.resize(image_bgr, (CANONICAL_WIDTH, CANONICAL_HEIGHT), interpolation=cv2.INTER_AREA)
            localized = False
            corners_list = None
            warnings.append(f"contour_roi_fallback: {mode}")

        crops = _crop_all_rois(rectified, side)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return LocalizationResult(
            method=self.method_name,
            localized=localized,
            rectified_bgr=rectified,
            crops=crops,
            corners=corners_list,
            elapsed_ms=elapsed_ms,
            warnings=warnings,
        )


class FeatureHomographyLocalizer(BaseLocalizer):
    """Method B: AKAZE feature matching + Lowe's ratio test + RANSAC Homography + fixed ROI."""

    method_name = "feature_homography_roi"

    def __init__(self, template_path: str | Path | None = None) -> None:
        self.template_path = Path(template_path) if template_path else None

    def _resolve_template_path(self, side: str) -> Path:
        if self.template_path is not None:
            p = self.template_path
        else:
            p = OUTPUTS_DIR / "cache" / "templates" / f"{side}.png"
        if not p.exists():
            raise FileNotFoundError(
                f"Method B template not found at {p}. "
                f"Run benchmark or pass --template <path> to provide a rectified reference template."
            )
        return p

    def localize(self, image_bgr: np.ndarray, side: str) -> LocalizationResult:
        t0 = time.perf_counter()
        tpl_path = self._resolve_template_path(side)
        tpl_bgr = load_image_bgr(tpl_path)
        tpl_gray = cv2.cvtColor(tpl_bgr, cv2.COLOR_BGR2GRAY)
        img_gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)

        akaze = cv2.AKAZE_create()
        kp_tpl, des_tpl = akaze.detectAndCompute(tpl_gray, None)
        kp_img, des_img = akaze.detectAndCompute(img_gray, None)

        warnings: list[str] = []
        localized = False
        corners_list: list[list[float]] | None = None
        rectified: np.ndarray

        if des_tpl is not None and des_img is not None and len(kp_tpl) >= 12 and len(kp_img) >= 12:
            bf = cv2.BFMatcher(cv2.NORM_HAMMING)
            raw_matches = bf.knnMatch(des_tpl, des_img, k=2)
            good = []
            for pair in raw_matches:
                if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance:
                    good.append(pair[0])

            if len(good) >= 10:
                src_pts = np.float32([kp_img[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
                dst_pts = np.float32([kp_tpl[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
                H, mask = cv2.findHomography(src_pts, dst_pts, cv2.RANSAC, 5.0)
                if H is not None and mask is not None and int(mask.sum()) >= 8:
                    th, tw = tpl_bgr.shape[:2]
                    rectified = cv2.warpPerspective(image_bgr, H, (tw, th))
                    if (tw, th) != (CANONICAL_WIDTH, CANONICAL_HEIGHT):
                        rectified = cv2.resize(rectified, (CANONICAL_WIDTH, CANONICAL_HEIGHT))
                    # Project template corners back to input image coordinates
                    H_inv = np.linalg.inv(H)
                    tpl_corners = np.float32([[[0, 0]], [[tw - 1, 0]], [[tw - 1, th - 1]], [[0, th - 1]]])
                    proj = cv2.perspectiveTransform(tpl_corners, H_inv).reshape(4, 2)
                    corners_list = order_quad_points(proj).tolist()
                    localized = True
                else:
                    warnings.append("homography_ransac_failed")
                    rectified = cv2.resize(image_bgr, (CANONICAL_WIDTH, CANONICAL_HEIGHT))
            else:
                warnings.append(f"insufficient_good_matches: {len(good)}")
                rectified = cv2.resize(image_bgr, (CANONICAL_WIDTH, CANONICAL_HEIGHT))
        else:
            warnings.append("insufficient_keypoints")
            rectified = cv2.resize(image_bgr, (CANONICAL_WIDTH, CANONICAL_HEIGHT))

        crops = _crop_all_rois(rectified, side)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return LocalizationResult(
            method=self.method_name,
            localized=localized,
            rectified_bgr=rectified,
            crops=crops,
            corners=corners_list,
            elapsed_ms=elapsed_ms,
            warnings=warnings,
        )


_SHARED_RAPIDOCR_ANCHOR: Any = None


def _get_rapidocr_anchor_detector() -> Any:
    """Lazy-load local offline RapidOCR ONNX (det+rec) with capped ORT threads for Method C/D."""
    global _SHARED_RAPIDOCR_ANCHOR
    if _SHARED_RAPIDOCR_ANCHOR is not None:
        return _SHARED_RAPIDOCR_ANCHOR

    from rapidocr_onnxruntime import RapidOCR

    rdir = MODELS_DIR / "rapidocr"
    det_path = rdir / "ch_PP-OCRv4_det_infer.onnx"
    rec_path = rdir / "chinese_cht_PP-OCRv3_rec_infer.onnx"
    keys_path = rdir / "chinese_cht_dict.txt"
    cls_path = rdir / "ch_ppocr_mobile_v2.0_cls_infer.onnx"

    kwargs: dict[str, Any] = {
        "intra_op_num_threads": 2,
        "inter_op_num_threads": 1,
    }
    if det_path.exists():
        kwargs["det_model_path"] = str(det_path.resolve())
    if rec_path.exists() and keys_path.exists():
        kwargs["rec_model_path"] = str(rec_path.resolve())
        kwargs["rec_keys_path"] = str(keys_path.resolve())
    if cls_path.exists():
        kwargs["cls_model_path"] = str(cls_path.resolve())

    _SHARED_RAPIDOCR_ANCHOR = RapidOCR(**kwargs)
    return _SHARED_RAPIDOCR_ANCHOR


def _run_rapidocr_boxes(image_bgr: np.ndarray, max_side: int = 1600) -> list[TextBox]:
    resized, scale = resize_max_side(image_bgr, max_side=max_side)
    engine = _get_rapidocr_anchor_detector()
    result, _ = engine(resized, use_det=True, use_cls=False, use_rec=True)
    boxes: list[TextBox] = []
    if not result:
        return boxes
    inv_scale = 1.0 / scale
    for item in result:
        poly, text, conf = item[0], item[1], float(item[2])
        scaled_poly = [[float(p[0]) * inv_scale, float(p[1]) * inv_scale] for p in poly]
        boxes.append(TextBox(polygon=scaled_poly, text=str(text), confidence=conf))
    return boxes


class DBNetAnchorLocalizer(BaseLocalizer):
    """Method C: Full-image RapidOCR ONNX det+rec (max_side=1600) + stateless label anchor mapper."""

    method_name = "dbnet_anchor"

    def localize(self, image_bgr: np.ndarray, side: str) -> LocalizationResult:
        t0 = time.perf_counter()
        boxes = _run_rapidocr_boxes(image_bgr, max_side=1600)
        mapped = map_textboxes_to_fields(boxes, side, image_bgr.shape[:2])
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return LocalizationResult(
            method=self.method_name,
            localized=len(boxes) > 0,
            rectified_bgr=image_bgr.copy(),
            crops={},
            boxes=boxes,
            mapped_fields=mapped,
            corners=None,  # Method C does not detect card boundary quad
            elapsed_ms=elapsed_ms,
            warnings=[] if boxes else ["dbnet_no_textboxes_detected"],
        )


class HybridRectifyAnchorLocalizer(BaseLocalizer):
    """Method D: Contour perspective warp (1028x648) + RapidOCR det+rec printed label anchor snapping."""

    method_name = "hybrid_rectify_anchor"

    def localize(self, image_bgr: np.ndarray, side: str) -> LocalizationResult:
        t0 = time.perf_counter()
        quad, mode = _detect_inner_card_quad(image_bgr)
        warnings: list[str] = []
        if quad is not None:
            rectified = warp_card_from_corners(image_bgr, quad)
            localized = True
            corners_list = quad.tolist()
        else:
            rectified = cv2.resize(image_bgr, (CANONICAL_WIDTH, CANONICAL_HEIGHT), interpolation=cv2.INTER_AREA)
            localized = False
            corners_list = None
            warnings.append(f"hybrid_rectify_fallback: {mode}")

        # Run RapidOCR det+rec on the upright 1028x648 plane to locate printed label anchors
        boxes = _run_rapidocr_boxes(rectified, max_side=1200)
        anchors = _find_label_anchors(boxes, side, CANONICAL_WIDTH, CANONICAL_HEIGHT)

        rois = get_rois_for_side(side)
        expected_labels = get_label_expected_for_side(side)

        # Compute median global shift from all detected anchors as fallback for occluded labels
        dxs, dys = [], []
        for fname, abox in anchors.items():
            lx1, ly1, _, _ = expected_labels[fname]
            dxs.append(abox.bbox[0] - lx1 * CANONICAL_WIDTH)
            dys.append(abox.bbox[1] - ly1 * CANONICAL_HEIGHT)
        med_dx = float(np.median(dxs)) if dxs else 0.0
        med_dy = float(np.median(dys)) if dys else 0.0
        # Clamp global shift to sensible range (+/- 45 px)
        med_dx = max(-45.0, min(45.0, med_dx))
        med_dy = max(-35.0, min(35.0, med_dy))

        crops: dict[str, np.ndarray] = {}
        for fname, (rx1, ry1, rx2, ry2) in rois.items():
            if fname in anchors:
                lx1, ly1, _, _ = expected_labels[fname]
                dx = max(-45.0, min(45.0, anchors[fname].bbox[0] - lx1 * CANONICAL_WIDTH))
                dy = max(-35.0, min(35.0, anchors[fname].bbox[1] - ly1 * CANONICAL_HEIGHT))
            else:
                dx, dy = med_dx, med_dy

            nx1 = max(0.0, (rx1 * CANONICAL_WIDTH + dx) / CANONICAL_WIDTH)
            ny1 = max(0.0, (ry1 * CANONICAL_HEIGHT + dy) / CANONICAL_HEIGHT)
            nx2 = min(1.0, (rx2 * CANONICAL_WIDTH + dx) / CANONICAL_WIDTH)
            ny2 = min(1.0, (ry2 * CANONICAL_HEIGHT + dy) / CANONICAL_HEIGHT)

            # Respect adjacent label anchor boundary on back side
            if side == "back" and fname == "father" and "mother" in anchors:
                nx2 = min(nx2, max(nx1 + 0.1, (anchors["mother"].bbox[0] - 4.0) / CANONICAL_WIDTH))
            elif side == "back" and fname == "spouse" and "military_service" in anchors:
                nx2 = min(nx2, max(nx1 + 0.1, (anchors["military_service"].bbox[0] - 4.0) / CANONICAL_WIDTH))

            crops[fname] = crop_normalized_roi(rectified, (nx1, ny1, nx2, ny2))

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return LocalizationResult(
            method=self.method_name,
            localized=localized,
            rectified_bgr=rectified,
            crops=crops,
            boxes=boxes,
            corners=corners_list,
            elapsed_ms=elapsed_ms,
            warnings=warnings,
        )


def build_localizer(method: str, template_path: str | Path | None = None) -> BaseLocalizer:
    if method == "contour_roi":
        return ContourROILocalizer()
    if method == "feature_homography_roi":
        return FeatureHomographyLocalizer(template_path=template_path)
    if method == "dbnet_anchor":
        return DBNetAnchorLocalizer()
    if method == "hybrid_rectify_anchor":
        return HybridRectifyAnchorLocalizer()
    raise ValueError(f"Unknown localization method: {method}")
