"""Magic-byte image discovery and Windows Unicode-safe RGB image loading."""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
from PIL import Image

IMAGE_MAGIC_PREFIXES: tuple[bytes, ...] = (
    b"\x89PNG\r\n\x1a\n",  # PNG (also used inside portal .gif files)
    b"GIF87a",
    b"GIF89a",
    b"\xff\xd8\xff",       # JPEG
    b"BM",                 # BMP
)


def is_supported_image(path: Path) -> bool:
    """Return True if path's leading magic bytes match a supported image format."""
    if not path.is_file():
        return False
    try:
        with path.open("rb") as fp:
            header = fp.read(8)
    except OSError:
        return False
    return any(header.startswith(sig) for sig in IMAGE_MAGIC_PREFIXES)


def discover_images(input_dir: Path, recursive: bool = False) -> list[Path]:
    """Discover supported image files sorted by POSIX relative path."""
    root = Path(input_dir)
    if not root.exists():
        raise FileNotFoundError(f"Input directory does not exist: {root}")
    candidates = root.rglob("*") if recursive else root.iterdir()
    images = [p for p in candidates if is_supported_image(p)]
    images.sort(key=lambda p: p.relative_to(root).as_posix())
    return images


def load_rgb_image(path: Path) -> np.ndarray:
    """Load an image as an HxWx3 uint8 RGB numpy array (Unicode-safe on Windows)."""
    with Image.open(path) as img:
        return np.asarray(img.convert("RGB"), dtype=np.uint8)


def compute_file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
