"""One-time online model downloader and offline verification script (--verify-only)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.ocr.engines import OCR_ENGINE_IDS, apply_cpu_thread_env, find_tesseract_binary
from src.utils import MODELS_DIR, OUTPUTS_DIR

CHT_DICT_URL = "https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/release/2.9/ppocr/utils/dict/chinese_cht_dict.txt"

RAPIDOCR_URLS = {
    "ch_PP-OCRv4_det_infer.onnx": [
        "https://huggingface.co/SWHL/RapidOCR/resolve/main/PP-OCRv4/ch_PP-OCRv4_det_infer.onnx",
        "https://github.com/RapidAI/RapidOCR/releases/download/v1.1.0/ch_PP-OCRv4_det_infer.onnx",
    ],
    "chinese_cht_PP-OCRv3_rec_infer.onnx": [
        "https://huggingface.co/tobiichioriguchi/chinese_cht_PP-OCRv3_mobile_rec_onnx/resolve/main/inference.onnx",
    ],
    "ch_ppocr_mobile_v2.0_cls_infer.onnx": [
        "https://huggingface.co/SWHL/RapidOCR/resolve/main/PP-OCRv3/ch_ppocr_mobile_v2.0_cls_infer.onnx",
        "https://github.com/RapidAI/RapidOCR/releases/download/v1.1.0/ch_ppocr_mobile_v2.0_cls_infer.onnx",
    ],
    "chinese_cht_dict.txt": [CHT_DICT_URL],
}

PADDLEOCR_TARS = {
    "det": "https://paddleocr.bj.bcebos.com/PP-OCRv4/chinese/ch_PP-OCRv4_det_infer.tar",
    "rec": "https://paddleocr.bj.bcebos.com/PP-OCRv3/multilingual/chinese_cht_PP-OCRv3_rec_infer.tar",
    "cls": "https://paddleocr.bj.bcebos.com/dygraph_v2.0/ch/ch_ppocr_mobile_v2.0_cls_infer.tar",
}

TESSDATA_URLS = {
    "chi_tra.traineddata": "https://github.com/tesseract-ocr/tessdata_best/raw/main/chi_tra.traineddata",
    "eng.traineddata": "https://github.com/tesseract-ocr/tessdata_best/raw/main/eng.traineddata",
}

EASYOCR_ZIPS = {
    "craft_mlt_25k.pth": "https://github.com/JaidedAI/EasyOCR/releases/download/pre-v1.1.6/craft_mlt_25k.zip",
    "chinese.pth": "https://github.com/JaidedAI/EasyOCR/releases/download/pre-v1.1.6/chinese.zip",
}


def _download_file(urls: list[str] | str, dest: Path) -> None:
    label = str(dest.relative_to(PROJECT_ROOT)) if dest.is_relative_to(PROJECT_ROOT) else str(dest)
    if dest.exists() and dest.stat().st_size > 1024:
        print(f"  [SKIP] Already exists: {label}")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    url_list = [urls] if isinstance(urls, str) else urls
    last_err: Exception | None = None
    for url in url_list:
        try:
            print(f"  [GET]  {url} -> {label}")
            with requests.get(url, stream=True, timeout=120) as resp:
                resp.raise_for_status()
                tmp = dest.with_suffix(dest.suffix + ".part")
                with tmp.open("wb") as f:
                    for chunk in resp.iter_content(chunk_size=1024 * 256):
                        if chunk:
                            f.write(chunk)
                tmp.replace(dest)
            return
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            print(f"  [WARN] Failed {url}: {exc}")
    raise RuntimeError(f"All mirrors failed for {dest.name}: {last_err}")


def _setup_rapidocr() -> None:
    print("\n=== 1/4 RapidOCR (ONNX Traditional Chinese) ===")
    rdir = MODELS_DIR / "rapidocr"
    rdir.mkdir(parents=True, exist_ok=True)
    # Try copying bundled det/cls ONNX from rapidocr_onnxruntime package if available
    try:
        import rapidocr_onnxruntime

        pkg_models = Path(rapidocr_onnxruntime.__file__).resolve().parent / "models"
        for fname in ("ch_PP-OCRv4_det_infer.onnx", "ch_ppocr_mobile_v2.0_cls_infer.onnx"):
            src = pkg_models / fname
            dst = rdir / fname
            if src.exists() and not dst.exists():
                shutil.copy2(src, dst)
                print(f"  [COPY] Bundled {fname}")
    except Exception:  # noqa: BLE001
        pass

    for fname, urls in RAPIDOCR_URLS.items():
        _download_file(urls, rdir / fname)


def _setup_paddleocr() -> None:
    print("\n=== 2/4 PaddleOCR 2.9.1 (chinese_cht) ===")
    pdir = MODELS_DIR / "paddleocr"
    pdir.mkdir(parents=True, exist_ok=True)
    _download_file(CHT_DICT_URL, pdir / "chinese_cht_dict.txt")

    for sub, url in PADDLEOCR_TARS.items():
        target_dir = pdir / sub
        if (target_dir / "inference.pdmodel").exists() and (target_dir / "inference.pdiparams").exists():
            print(f"  [SKIP] Already extracted: {target_dir.relative_to(PROJECT_ROOT)}")
            continue
        target_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as td:
            tar_path = Path(td) / f"{sub}.tar"
            _download_file(url, tar_path)
            with tarfile.open(tar_path, "r") as tf:
                tf.extractall(td)
            # Find extracted folder containing inference.pdmodel
            found = list(Path(td).rglob("inference.pdmodel"))
            if not found:
                raise RuntimeError(f"inference.pdmodel not found in {url}")
            src_folder = found[0].parent
            for item in src_folder.iterdir():
                if item.is_file():
                    shutil.copy2(item, target_dir / item.name)
            print(f"  [OK]   Extracted to {target_dir.relative_to(PROJECT_ROOT)}")


def _setup_tesseract() -> None:
    print("\n=== 3/4 Tesseract (tessdata_best: chi_tra + eng) ===")
    tdir = MODELS_DIR / "tessdata"
    tdir.mkdir(parents=True, exist_ok=True)
    for fname, url in TESSDATA_URLS.items():
        _download_file(url, tdir / fname)
    try:
        bin_path = find_tesseract_binary()
        print(f"  [OK]   Found tesseract.exe: {bin_path}")
    except FileNotFoundError as exc:
        print(f"  [WARN] {exc}")


def _setup_easyocr() -> None:
    print("\n=== 4/4 EasyOCR (craft_mlt_25k.pth + chinese.pth / zh_tra_g1) ===")
    edir = MODELS_DIR / "easyocr"
    edir.mkdir(parents=True, exist_ok=True)
    for pth_name, url in EASYOCR_ZIPS.items():
        dest = edir / pth_name
        if dest.exists() and dest.stat().st_size > 1024 * 1024:
            print(f"  [SKIP] Already exists: {dest.relative_to(PROJECT_ROOT)}")
            continue
        with tempfile.TemporaryDirectory() as td:
            zpath = Path(td) / f"{pth_name}.zip"
            _download_file(url, zpath)
            with zipfile.ZipFile(zpath, "r") as zf:
                zf.extractall(td)
            found = list(Path(td).rglob("*.pth"))
            if not found:
                raise RuntimeError(f"No .pth file found in {url}")
            shutil.copy2(found[0], dest)
            print(f"  [OK]   Extracted {dest.relative_to(PROJECT_ROOT)}")


def verify_all_offline() -> int:
    print("\n=== Verifying Offline Environment & Engine Load Tests ===")
    all_ok = True

    # Check Tesseract runtime (prefer in-process tesserocr, fallback to tesseract.exe)
    try:
        import tesserocr

        print(f"  [OK] tesserocr -> {tesserocr.tesseract_version().splitlines()[0]}")
    except ImportError:
        try:
            tbin = find_tesseract_binary()
            print(f"  [OK] tesseract.exe -> {tbin}")
        except FileNotFoundError as exc:
            print(f"  [FAIL] {exc}")
            all_ok = False

    # Run isolated worker subprocess with empty task list for each engine
    tmp_dir = OUTPUTS_DIR / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(apply_cpu_thread_env(2))

    for eng in OCR_ENGINE_IDS:
        m_path = tmp_dir / f"verify_{eng}_manifest.json"
        o_path = tmp_dir / f"verify_{eng}_out.json"
        m_path.write_text(json.dumps({"engine": eng, "tasks": []}), encoding="utf-8")
        py_exe = os.environ.get(f"OCR_PYTHON_{eng.upper()}", sys.executable)
        cmd = [py_exe, "-m", "src.ocr.worker", "--manifest", str(m_path), "--output", str(o_path)]
        proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=env, capture_output=True, text=True, timeout=180)
        if proc.returncode == 0 and o_path.exists():
            data = json.loads(o_path.read_text(encoding="utf-8"))
            print(
                f"  [OK] {eng:<10} | cold_load={data['cold_load_ms']:.1f} ms | "
                f"peak_wset={data['peak_wset_mb']:.1f} MB"
            )
        else:
            print(f"  [FAIL] {eng:<10} | rc={proc.returncode} | stderr={proc.stderr.strip()[:400]}")
            all_ok = False

    return 0 if all_ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Download offline OCR models and verify environment.")
    parser.add_argument("--verify-only", action="store_true", help="Skip downloads and run offline verification.")
    args = parser.parse_args()

    if not args.verify_only:
        _setup_rapidocr()
        _setup_paddleocr()
        _setup_tesseract()
        _setup_easyocr()

    return verify_all_offline()


if __name__ == "__main__":
    sys.exit(main())
