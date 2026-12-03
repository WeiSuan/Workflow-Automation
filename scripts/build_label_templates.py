"""One-time script to extract closed-vocabulary 35 binary label templates from CarData samples."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

from ocr_pipeline.image_io import load_rgb_image
from ocr_pipeline.segmenter import (
    DEFAULT_TEMPLATE_DIR,
    extract_black_label_spans,
    normalize_binary_mask,
    slice_table_rows,
)

# Ground-truth row-to-label layout for the two bootstrap samples
SAMPLE_17_ROW_LAYOUT: list[list[str]] = [
    ["查詢車號", "目前車號"],
    ["上次車號", "行照有效日"],
    ["牌照狀態", "狀態日期"],
    ["車種", "燃料"],
    ["廠牌", "型式"],
    ["出廠年月", "顏色"],
    ["式樣", "排氣量"],
    ["目前管轄單位", "發牌日期"],
    ["原發照日期", "補換照日期"],
    ["下次定檢日", "延檢申請"],
    ["動保迄日", "動保次數"],
    ["吊扣迄日", "禁止異動"],
    ["環保違規", "違反強制責任險"],
    ["違反公路法第75條", "未結案交通違規"],
    ["欠繳牌照稅", "違反牌照稅法"],
    ["欠繳公路養管費"],
    ["欠繳公路養管費期別"],
    ["注意："],
]

SAMPLE_16_ROW_LAYOUT: list[list[str]] = [
    ["查詢車號", "目前車號"],
    ["上次車號", "行照有效日"],
    ["牌照狀態", "狀態日期"],
    ["車種", "燃料"],
    ["廠牌", "型式"],
    ["出廠年月", "顏色"],
    ["式樣", "排氣量"],
    ["目前管轄單位", "發牌日期"],
    ["原發照日期", "補換照日期"],
    ["下次定檢日", "延檢申請"],
    ["動保迄日", "動保次數"],
    ["吊扣迄日", "禁止異動"],
    ["環保違規", "違反強制責任險"],
    ["違反公路法第75條", "未結案交通違規"],
    ["欠繳牌照稅", "違反牌照稅法"],
    ["欠繳燃料費"],
    ["注意："],
]


def build_templates(
    sample_17_path: Path,
    sample_16_path: Path,
    out_dir: Path = DEFAULT_TEMPLATE_DIR,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, list[str]] = {}

    sources = [
        (sample_17_path, SAMPLE_17_ROW_LAYOUT, "17row"),
        (sample_16_path, SAMPLE_16_ROW_LAYOUT, "16row"),
    ]

    file_counter = 0
    for img_path, layout, tag in sources:
        rgb = load_rgb_image(img_path)
        strips = slice_table_rows(rgb)
        assert len(strips) > len(layout), f"Unexpected strip count {len(strips)} for {img_path.name}"

        for row_idx, expected_labels in enumerate(layout, start=1):
            spans = extract_black_label_spans(strips[row_idx][2])
            if len(spans) < len(expected_labels):
                raise RuntimeError(
                    f"{img_path.name} row {row_idx}: expected {len(expected_labels)} black spans "
                    f"({expected_labels}), got {len(spans)}"
                )
            for col_idx, label in enumerate(expected_labels):
                norm = normalize_binary_mask(spans[col_idx][2])
                file_counter += 1
                fname = f"tmpl_{file_counter:03d}_{tag}.png"
                Image.fromarray((norm * 255).astype("uint8"), mode="L").save(out_dir / fname)
                manifest.setdefault(label, []).append(fname)

    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Built {len(manifest)} label templates ({sum(len(v) for v in manifest.values())} variants) in {out_dir}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Build closed-vocabulary binary label templates")
    parser.add_argument("--sample-17", required=True, type=Path, help="Path to a 17-row sample image")
    parser.add_argument("--sample-16", required=True, type=Path, help="Path to a 16-row sample image")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_TEMPLATE_DIR)
    args = parser.parse_args()
    build_templates(args.sample_17, args.sample_16, args.out_dir)
