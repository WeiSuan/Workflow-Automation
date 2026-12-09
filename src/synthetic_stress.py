"""Deterministic (seed=42) synthetic stress-test generator for Taiwan ID card images."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from src.localization.localizers import order_quad_points, warp_card_from_corners
from src.utils import CANONICAL_HEIGHT, CANONICAL_WIDTH, OUTPUTS_DIR, load_image_bgr, save_image_bgr

STRESS_VARIANTS = [
    "rot_pos7",
    "rot_neg12",
    "perspective_tilt",
    "specular_glare",
    "blur_low_contrast",
    "cluttered_bg",
]


def _transform_points(pts: np.ndarray, M: np.ndarray) -> list[list[float]]:
    pts_arr = np.asarray(pts, dtype=np.float32).reshape(-1, 1, 2)
    if M.shape == (2, 3):
        out = cv2.transform(pts_arr, M).reshape(-1, 2)
    else:
        out = cv2.perspectiveTransform(pts_arr, M).reshape(-1, 2)
    return order_quad_points(out).tolist()


def _apply_rotation(img: np.ndarray, corners: np.ndarray, angle_deg: float) -> tuple[np.ndarray, list[list[float]]]:
    h, w = img.shape[:2]
    center = (w / 2.0, h / 2.0)
    M = cv2.getRotationMatrix2D(center, angle_deg, 0.94)
    out = cv2.warpAffine(img, M, (w, h), borderMode=cv2.BORDER_REPLICATE)
    return out, _transform_points(corners, M)


def _apply_perspective_tilt(img: np.ndarray, corners: np.ndarray) -> tuple[np.ndarray, list[list[float]]]:
    h, w = img.shape[:2]
    src = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    dst = np.float32(
        [
            [w * 0.06, h * 0.04],
            [w * 0.93, h * 0.08],
            [w * 0.96, h * 0.94],
            [w * 0.03, h * 0.91],
        ]
    )
    M = cv2.getPerspectiveTransform(src, dst)
    out = cv2.warpPerspective(img, M, (w, h), borderMode=cv2.BORDER_REPLICATE)
    return out, _transform_points(corners, M)


def _apply_specular_glare(
    img: np.ndarray, corners: np.ndarray, rng: np.random.Generator
) -> tuple[np.ndarray, list[list[float]]]:
    h, w = img.shape[:2]
    out = img.astype(np.float32)
    yy, xx = np.mgrid[0:h, 0:w]
    # Place two soft diagonal glare ellipses over laminate surface
    for _ in range(2):
        cx = rng.uniform(w * 0.25, w * 0.80)
        cy = rng.uniform(h * 0.20, h * 0.78)
        rx = rng.uniform(w * 0.09, w * 0.16)
        ry = rng.uniform(h * 0.06, h * 0.12)
        dist = ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2
        glare = np.exp(-dist * 1.4) * 115.0
        out += glare[:, :, None]
    return np.clip(out, 0, 255).astype(np.uint8), order_quad_points(corners).tolist()


def _apply_blur_low_contrast(img: np.ndarray, corners: np.ndarray) -> tuple[np.ndarray, list[list[float]]]:
    blurred = cv2.GaussianBlur(img, (3, 3), sigmaX=0.9)
    low_c = cv2.convertScaleAbs(blurred, alpha=0.80, beta=24)
    return low_c, order_quad_points(corners).tolist()


def _apply_cluttered_bg(
    img: np.ndarray, corners: np.ndarray, rng: np.random.Generator
) -> tuple[np.ndarray, list[list[float]]]:
    """Composite the ground-truth rectified card onto a bright/wood-like cluttered canvas (avoids Method A circular bias)."""
    rectified = warp_card_from_corners(img, corners)
    cw, ch = 1360, 920
    # Bright warm desk-like textured background with random subtle grain & stripes
    base = np.full((ch, cw, 3), (185, 205, 222), dtype=np.float32)
    noise = rng.normal(0, 14.0, size=(ch, cw, 3)).astype(np.float32)
    yy = np.linspace(0, 16 * np.pi, ch, dtype=np.float32)[:, None]
    wood_grain = (np.sin(yy) * 12.0)[:, :, None]
    canvas = np.clip(base + noise + wood_grain, 0, 255).astype(np.uint8)

    # Paste card with slight offset & border shadow
    ox, oy = 166, 136
    canvas[oy : oy + CANONICAL_HEIGHT, ox : ox + CANONICAL_WIDTH] = rectified
    new_corners = [
        [float(ox), float(oy)],
        [float(ox + CANONICAL_WIDTH - 1), float(oy)],
        [float(ox + CANONICAL_WIDTH - 1), float(oy + CANONICAL_HEIGHT - 1)],
        [float(ox), float(oy + CANONICAL_HEIGHT - 1)],
    ]
    return canvas, new_corners


def generate_stress_suite(
    gt_dict: dict[str, Any],
    base_dir: Path,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Generate 12 deterministic synthetic stress images (6 per side) + manifest under outputs/cache/stress/."""
    rng = np.random.default_rng(seed)
    out_dir = OUTPUTS_DIR / "cache" / "stress"
    out_dir.mkdir(parents=True, exist_ok=True)

    entries: list[dict[str, Any]] = []
    for side in ("front", "back"):
        side_cfg = gt_dict[side]
        src_path = base_dir / side_cfg["image"]
        img = load_image_bgr(src_path)
        corners = np.asarray(side_cfg["corners"], dtype=np.float32)

        generators = {
            "rot_pos7": lambda im, c: _apply_rotation(im, c, +7.0),
            "rot_neg12": lambda im, c: _apply_rotation(im, c, -12.0),
            "perspective_tilt": _apply_perspective_tilt,
            "specular_glare": lambda im, c: _apply_specular_glare(im, c, rng),
            "blur_low_contrast": _apply_blur_low_contrast,
            "cluttered_bg": lambda im, c: _apply_cluttered_bg(im, c, rng),
        }
        for variant_name, fn in generators.items():
            aug_img, aug_corners = fn(img, corners)
            out_path = out_dir / f"{side}_{variant_name}.png"
            save_image_bgr(out_path, aug_img)
            entries.append(
                {
                    "id": f"{side}_{variant_name}",
                    "side": side,
                    "variant": variant_name,
                    "split": "stress",
                    "image_path": str(out_path.resolve()),
                    "corners": aug_corners,
                }
            )

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps({"seed": seed, "entries": entries}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return entries
