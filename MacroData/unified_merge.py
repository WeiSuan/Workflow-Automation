from datetime import datetime
import json
import math
from pathlib import Path
import re
from typing import Any, Optional

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd


DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "config" / "indicators.json"
DEFAULT_DATA_DIR = Path("./data")

SHEET_DASHBOARD = "最新總覽"
SHEET_WIDE = "月度寬表"
SHEET_LONG = "標準長表"
SHEET_METADATA = "指標與更新紀錄"

FONT_NAME = "Microsoft JhengHei"
HEADER_FILL = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
HEADER_FONT = Font(name=FONT_NAME, size=10, bold=True, color="FFFFFF")
BODY_FONT = Font(name=FONT_NAME, size=10, color="1F1F1F")
BOLD_FONT = Font(name=FONT_NAME, size=10, bold=True, color="1F1F1F")
CHANGED_FILL = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
NEW_MONTH_FILL = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
NEW_INDICATOR_FILL = PatternFill(start_color="DDEBF7", end_color="DDEBF7", fill_type="solid")
ALT_CATEGORY_FILL = PatternFill(start_color="F7F9FC", end_color="F7F9FC", fill_type="solid")
THIN_SIDE = Side(style="thin", color="D9D9D9")
CELL_BORDER = Border(left=THIN_SIDE, right=THIN_SIDE, top=THIN_SIDE, bottom=THIN_SIDE)


def normalize_key(value: Any) -> str:
    if value is None or pd.isna(value):
        return ""
    return " ".join(str(value).replace("\n", " ").split())


def parse_numeric_value(value: Any) -> Optional[float]:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        return num if math.isfinite(num) else None
    text = str(value).strip().replace(",", "")
    if not text or text in {"-", "－", "--", "N/A", "nan", "None"}:
        return None
    try:
        num = float(text)
    except ValueError:
        return None
    return num if math.isfinite(num) else None


def parse_month_label(value: Any) -> Optional[str]:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, (datetime, pd.Timestamp)):
        return f"{value.year:04d}-{value.month:02d}"
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d{4}-\d{2}", text):
        year, month = int(text[:4]), int(text[5:7])
        return f"{year:04d}-{month:02d}" if 1 <= month <= 12 else None
    if re.fullmatch(r"\d{4}", text):
        year = 2000 + int(text[:2])
        month = int(text[2:4])
        return f"{year:04d}-{month:02d}" if 1 <= month <= 12 else None
    if re.fullmatch(r"\d{6}", text):
        year, month = int(text[:4]), int(text[4:6])
        return f"{year:04d}-{month:02d}" if 1 <= month <= 12 else None
    parsed = pd.to_datetime(text, errors="coerce")
    if pd.isna(parsed):
        return None
    return f"{parsed.year:04d}-{parsed.month:02d}"


def shift_month(month_str: str, offset: int) -> str:
    year, month = int(month_str[:4]), int(month_str[5:7])
    total = year * 12 + (month - 1) + offset
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def load_indicator_config(config_path: Path = DEFAULT_CONFIG_PATH) -> tuple[str, list[dict[str, Any]]]:
    with open(config_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    history_start = raw.get("history_start_month", "2025-01")
    indicators = [item for item in raw.get("indicators", []) if item.get("enabled", True)]
    if not indicators:
        raise ValueError(f"No enabled indicators found in {config_path}")
    return history_start, indicators


def indicator_key(item: dict[str, Any]) -> tuple[str, str]:
    return normalize_key(item["indicator"]), normalize_key(item.get("sub_type", ""))


def get_latest_result_folder(base_dir: Path = DEFAULT_DATA_DIR) -> tuple[str, Path]:
    folders = [
        p.name for p in base_dir.iterdir()
        if p.is_dir() and p.name.isdigit() and len(p.name) == 8 and (p / "result").is_dir()
    ]
    if not folders:
        raise FileNotFoundError(f"No date result folders found in {base_dir}")
    latest = sorted(folders)[-1]
    return latest, base_dir / latest / "result"


def find_previous_workbook(base_dir: Path = DEFAULT_DATA_DIR, current_date: Optional[str] = None) -> Optional[Path]:
    candidates: list[tuple[str, Path]] = []
    if not base_dir.exists():
        return None
    for p in base_dir.iterdir():
        if not p.is_dir() or not p.name.isdigit() or len(p.name) != 8:
            continue
        if current_date and p.name >= current_date:
            continue
        wb_path = p / f"總經資料更新_{p.name}.xlsx"
        if wb_path.exists():
            candidates.append((p.name, wb_path))
    if not candidates:
        return None
    return sorted(candidates)[-1][1]


def load_previous_workbook_values(
    workbook_path: Optional[Path],
    indicators: list[dict[str, Any]],
    history_start: str,
) -> dict[tuple[str, str], dict[str, float]]:
    if workbook_path is None or not workbook_path.exists():
        return {}

    result: dict[tuple[str, str], dict[str, float]] = {}
    by_current_key = {indicator_key(item): item for item in indicators}
    by_legacy_key = {
        (normalize_key(item.get("legacy_indicator", item["indicator"])),
         normalize_key(item.get("legacy_sub_type", item.get("sub_type", "")))): item
        for item in indicators
    }
    by_source_key = {
        (normalize_key(item["source_file_prefix"]), normalize_key(item["source_column"])): item
        for item in indicators
    }

    with pd.ExcelFile(workbook_path) as xl:
        if SHEET_LONG in xl.sheet_names:
            long_df = pd.read_excel(xl, sheet_name=SHEET_LONG, dtype=object)
            for _, row in long_df.iterrows():
                month = parse_month_label(row.get("日期"))
                val = parse_numeric_value(row.get("數值"))
                if month is None or val is None or month < history_start:
                    continue
                item = by_current_key.get((normalize_key(row.get("指標項目")), normalize_key(row.get("細項"))))
                if item is None:
                    item = by_source_key.get((normalize_key(row.get("資料來源")), normalize_key(row.get("來源欄位"))))
                if item is None:
                    continue
                result.setdefault(indicator_key(item), {})[month] = val
            return result

        # Legacy single-sheet format (e.g. Sheet1 with YYMM columns and repeated header rows).
        legacy_df = pd.read_excel(xl, sheet_name=xl.sheet_names[0], dtype=object)
    if len(legacy_df.columns) < 4:
        return {}

    month_columns: list[tuple[Any, str]] = []
    for col in legacy_df.columns[3:]:
        month = parse_month_label(col)
        if month is not None and month >= history_start:
            month_columns.append((col, month))

    current_indicator = ""
    for _, row in legacy_df.iterrows():
        raw_ind = normalize_key(row.iloc[1])
        if raw_ind in {"指標項目"}:
            continue
        if raw_ind:
            current_indicator = raw_ind
        sub_type = normalize_key(row.iloc[2])
        if not current_indicator:
            continue

        item = by_legacy_key.get((current_indicator, sub_type)) or by_current_key.get((current_indicator, sub_type))
        if item is None:
            continue
        key = indicator_key(item)
        for col, month in month_columns:
            val = parse_numeric_value(row[col])
            if val is not None:
                result.setdefault(key, {})[month] = val
    return result


def read_all_excels(result_dir: Path) -> dict[str, pd.DataFrame]:
    dfs: dict[str, pd.DataFrame] = {}
    for path in sorted(result_dir.glob("*.xlsx")):
        try:
            dfs[path.name] = pd.read_excel(path)
        except Exception as exc:
            print(f"Failed to read {path.name}: {exc}")
    return dfs


def preprocess_result_df(df: pd.DataFrame) -> Optional[pd.DataFrame]:
    if "日期" not in df.columns:
        return None
    out = df.copy()
    if "員工工時_行業別" in out.columns:
        out = out[out["員工工時_行業別"] == "工業及服務業"].copy()
    if "縣市別" in out.columns:
        out = out[out["縣市別"].astype(str).str.strip() == "合計"].copy()
    out["_month"] = out["日期"].apply(parse_month_label)
    out = out[out["_month"].notna()].drop_duplicates(subset=["_month"], keep="last")
    return out


def extract_current_values(
    dfs: dict[str, pd.DataFrame],
    indicators: list[dict[str, Any]],
    history_start: str,
) -> tuple[dict[tuple[str, str], dict[str, float]], dict[tuple[str, str], str]]:
    prepared_by_prefix: dict[str, pd.DataFrame] = {}
    for fname, df in dfs.items():
        prefix = normalize_key(fname.split("_")[0])
        pdf = preprocess_result_df(df)
        if pdf is not None:
            prepared_by_prefix[prefix] = pdf

    current_values: dict[tuple[str, str], dict[str, float]] = {}
    source_status: dict[tuple[str, str], str] = {}

    for item in indicators:
        key = indicator_key(item)
        prefix = normalize_key(item["source_file_prefix"])
        col_target = normalize_key(item["source_column"])
        pdf = prepared_by_prefix.get(prefix)
        if pdf is None:
            source_status[key] = "本次缺檔"
            continue

        matched_col = None
        for col in pdf.columns:
            if normalize_key(col) == col_target:
                matched_col = col
                break
        if matched_col is None:
            source_status[key] = "缺少欄位"
            continue

        series: dict[str, float] = {}
        for _, row in pdf.iterrows():
            month = row["_month"]
            if month < history_start:
                continue
            val = parse_numeric_value(row[matched_col])
            if val is not None:
                series[month] = val
        current_values[key] = series
        source_status[key] = "已讀取" if series else "無有效數值"

    return current_values, source_status


def merge_indicator_series(
    indicators: list[dict[str, Any]],
    previous_values: dict[tuple[str, str], dict[str, float]],
    current_values: dict[tuple[str, str], dict[str, float]],
) -> tuple[
    dict[tuple[str, str], dict[str, float]],
    set[tuple[tuple[str, str], str]],
    dict[tuple[str, str], str],
]:
    merged: dict[tuple[str, str], dict[str, float]] = {}
    changed_cells: set[tuple[tuple[str, str], str]] = set()
    update_status: dict[tuple[str, str], str] = {}

    for item in indicators:
        key = indicator_key(item)
        prev = previous_values.get(key, {})
        curr = current_values.get(key, {})
        combined = dict(prev)

        revised = False
        for month, val in curr.items():
            old_val = prev.get(month)
            if old_val is None or not math.isclose(old_val, val, rel_tol=1e-9, abs_tol=1e-9):
                changed_cells.add((key, month))
                if old_val is not None:
                    revised = True
            combined[month] = val

        merged[key] = combined
        if not combined:
            update_status[key] = "無資料"
        elif not prev:
            update_status[key] = "新指標"
        else:
            prev_latest = max(prev)
            new_latest = max(combined)
            if new_latest > prev_latest:
                update_status[key] = "新月份"
            elif revised:
                update_status[key] = "數值修訂"
            else:
                update_status[key] = "無變動"

    return merged, changed_cells, update_status


def _display_width(value: Any) -> int:
    if value is None:
        return 0
    text = str(value)
    width = 0
    for ch in text:
        width += 2 if ord(ch) > 127 else 1
    return width


def _signed_number_format(base_fmt: str) -> str:
    return f"+{base_fmt};-{base_fmt};{base_fmt}"


def _auto_fit_columns(ws, min_width: int = 8, max_width: int = 38) -> None:
    for col_idx in range(1, ws.max_column + 1):
        max_len = 0
        for row_idx in range(1, ws.max_row + 1):
            cell_val = ws.cell(row=row_idx, column=col_idx).value
            if isinstance(cell_val, float):
                text = f"{cell_val:,.2f}"
            else:
                text = cell_val
            max_len = max(max_len, _display_width(text))
        ws.column_dimensions[get_column_letter(col_idx)].width = max(min_width, min(max_len + 3, max_width))


def _style_header_row(ws) -> None:
    ws.row_dimensions[1].height = 24
    for col_idx in range(1, ws.max_column + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = CELL_BORDER
    ws.auto_filter.ref = ws.dimensions


def write_macro_workbook(
    output_path: Path,
    indicators: list[dict[str, Any]],
    merged: dict[tuple[str, str], dict[str, float]],
    changed_cells: set[tuple[tuple[str, str], str]],
    update_status: dict[tuple[str, str], str],
    source_status: dict[tuple[str, str], str],
    generated_at: Optional[str] = None,
) -> list[str]:
    generated_at = generated_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    all_months = sorted({m for series in merged.values() for m in series})

    wb = openpyxl.Workbook()

    # 1. Dashboard sheet
    ws_dash = wb.active
    ws_dash.title = SHEET_DASHBOARD
    dash_headers = [
        "分類", "指標項目", "細項", "單位", "最新資料月",
        "最新數值", "上月數值", "月變動", "月變動(%)",
        "去年同月", "年變動", "年變動(%)", "本次更新",
    ]
    ws_dash.append(dash_headers)

    cat_band = {}
    for item in indicators:
        if item["category"] not in cat_band:
            cat_band[item["category"]] = len(cat_band) % 2 == 1

    for row_idx, item in enumerate(indicators, start=2):
        key = indicator_key(item)
        series = merged.get(key, {})
        fmt = item.get("number_format", "#,##0.00")
        signed_fmt = _signed_number_format(fmt)
        latest_m = max(series) if series else None
        latest_v = series.get(latest_m) if latest_m else None
        prev_v = series.get(shift_month(latest_m, -1)) if latest_m else None
        yoy_v = series.get(shift_month(latest_m, -12)) if latest_m else None

        mom_diff = (latest_v - prev_v) if (latest_v is not None and prev_v is not None) else None
        mom_pct = (mom_diff / abs(prev_v)) if (mom_diff is not None and prev_v not in (None, 0)) else None
        yoy_diff = (latest_v - yoy_v) if (latest_v is not None and yoy_v is not None) else None
        yoy_pct = (yoy_diff / abs(yoy_v)) if (yoy_diff is not None and yoy_v not in (None, 0)) else None

        status = update_status.get(key, "無資料")
        row_values = [
            item["category"],
            item["indicator"],
            item.get("sub_type", ""),
            item.get("unit", ""),
            latest_m or "",
            latest_v,
            prev_v,
            mom_diff,
            mom_pct,
            yoy_v,
            yoy_diff,
            yoy_pct,
            status,
        ]
        ws_dash.append(row_values)
        ws_dash.row_dimensions[row_idx].height = 20

        is_alt = cat_band[item["category"]]
        for col_idx in range(1, len(dash_headers) + 1):
            cell = ws_dash.cell(row=row_idx, column=col_idx)
            cell.font = BOLD_FONT if col_idx in {2, 6} else BODY_FONT
            cell.border = CELL_BORDER
            if is_alt:
                cell.fill = ALT_CATEGORY_FILL
            if col_idx in {1, 4, 5, 13}:
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif col_idx in {2, 3}:
                cell.alignment = Alignment(horizontal="left", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="right", vertical="center")

        for col_idx in (6, 7, 10):
            ws_dash.cell(row=row_idx, column=col_idx).number_format = fmt
        for col_idx in (8, 11):
            ws_dash.cell(row=row_idx, column=col_idx).number_format = signed_fmt
        for col_idx in (9, 12):
            ws_dash.cell(row=row_idx, column=col_idx).number_format = "+0.00%;-0.00%;0.00%"

        status_cell = ws_dash.cell(row=row_idx, column=13)
        if status == "新月份":
            status_cell.fill = NEW_MONTH_FILL
        elif status == "新指標":
            status_cell.fill = NEW_INDICATOR_FILL
        elif status == "數值修訂":
            status_cell.fill = CHANGED_FILL

    _style_header_row(ws_dash)
    ws_dash.freeze_panes = "E2"
    _auto_fit_columns(ws_dash)

    # 2. Monthly Wide sheet (chronological: oldest -> newest)
    ws_wide = wb.create_sheet(title=SHEET_WIDE)
    wide_fixed_headers = ["公司別", "分類", "指標項目", "細項", "單位", "最新資料月"]
    ws_wide.append(wide_fixed_headers + all_months)

    for row_idx, item in enumerate(indicators, start=2):
        key = indicator_key(item)
        series = merged.get(key, {})
        fmt = item.get("number_format", "#,##0.00")
        latest_m = max(series) if series else ""
        row_values = [
            item.get("company", "SCC"),
            item["category"],
            item["indicator"],
            item.get("sub_type", ""),
            item.get("unit", ""),
            latest_m,
        ] + [series.get(m) for m in all_months]
        ws_wide.append(row_values)
        ws_wide.row_dimensions[row_idx].height = 20

        is_alt = cat_band[item["category"]]
        for col_idx in range(1, len(wide_fixed_headers) + len(all_months) + 1):
            cell = ws_wide.cell(row=row_idx, column=col_idx)
            cell.font = BODY_FONT
            cell.border = CELL_BORDER
            if is_alt:
                cell.fill = ALT_CATEGORY_FILL
            if col_idx <= 6:
                cell.alignment = Alignment(
                    horizontal="left" if col_idx in {3, 4} else "center",
                    vertical="center",
                )
            else:
                month = all_months[col_idx - 7]
                cell.alignment = Alignment(horizontal="right", vertical="center")
                cell.number_format = fmt
                if (key, month) in changed_cells:
                    cell.fill = CHANGED_FILL

    _style_header_row(ws_wide)
    ws_wide.freeze_panes = "G2"
    _auto_fit_columns(ws_wide)

    # 3. Normalized Long sheet
    ws_long = wb.create_sheet(title=SHEET_LONG)
    long_headers = ["日期", "公司別", "分類", "指標項目", "細項", "數值", "單位", "資料來源", "來源欄位"]
    ws_long.append(long_headers)

    long_row_idx = 2
    for month in all_months:
        for item in indicators:
            key = indicator_key(item)
            val = merged.get(key, {}).get(month)
            if val is None:
                continue
            ws_long.append([
                month,
                item.get("company", "SCC"),
                item["category"],
                item["indicator"],
                item.get("sub_type", ""),
                val,
                item.get("unit", ""),
                item["source_file_prefix"],
                item["source_column"],
            ])
            ws_long.cell(row=long_row_idx, column=6).number_format = item.get("number_format", "#,##0.00")
            for col_idx in range(1, len(long_headers) + 1):
                c = ws_long.cell(row=long_row_idx, column=col_idx)
                c.font = BODY_FONT
                c.border = CELL_BORDER
            long_row_idx += 1

    _style_header_row(ws_long)
    ws_long.freeze_panes = "A2"
    _auto_fit_columns(ws_long)

    # 4. Metadata & Run Audit sheet
    ws_meta = wb.create_sheet(title=SHEET_METADATA)
    meta_headers = [
        "排序", "公司別", "分類", "指標項目", "細項", "單位", "數值格式",
        "資料來源", "來源欄位", "歷史起始月", "最新資料月", "有效月數",
        "本次來源狀態", "報表產出時間",
    ]
    ws_meta.append(meta_headers)

    for order, item in enumerate(indicators, start=1):
        key = indicator_key(item)
        series = merged.get(key, {})
        src_stat = source_status.get(key, "本次缺檔")
        if src_stat != "已讀取" and series:
            src_stat = f"沿用歷史({src_stat})"
        ws_meta.append([
            order,
            item.get("company", "SCC"),
            item["category"],
            item["indicator"],
            item.get("sub_type", ""),
            item.get("unit", ""),
            item.get("number_format", "#,##0.00"),
            item["source_file_prefix"],
            item["source_column"],
            min(series) if series else "",
            max(series) if series else "",
            len(series),
            src_stat,
            generated_at,
        ])
        for col_idx in range(1, len(meta_headers) + 1):
            c = ws_meta.cell(row=order + 1, column=col_idx)
            c.font = BODY_FONT
            c.border = CELL_BORDER

    _style_header_row(ws_meta)
    ws_meta.freeze_panes = "A2"
    _auto_fit_columns(ws_meta)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)
    return all_months


def build_macro_workbook(
    base_dir: Path = DEFAULT_DATA_DIR,
    config_path: Path = DEFAULT_CONFIG_PATH,
    date_tag: Optional[str] = None,
    result_dir: Optional[Path] = None,
    previous_workbook: Optional[Path] = None,
    output_path: Optional[Path] = None,
) -> tuple[Path, list[str], dict[tuple[str, str], str]]:
    history_start, indicators = load_indicator_config(config_path)
    if result_dir is None:
        latest_tag, result_dir = get_latest_result_folder(base_dir)
    else:
        latest_tag = result_dir.parent.name
    date_tag = date_tag or datetime.now().strftime("%Y%m%d")

    if previous_workbook is None:
        previous_workbook = find_previous_workbook(base_dir, current_date=date_tag)

    previous_values = load_previous_workbook_values(previous_workbook, indicators, history_start)
    dfs = read_all_excels(result_dir)
    current_values, source_status = extract_current_values(dfs, indicators, history_start)
    merged, changed_cells, update_status = merge_indicator_series(
        indicators, previous_values, current_values
    )

    if output_path is None:
        output_path = base_dir / date_tag / f"總經資料更新_{date_tag}.xlsx"

    months = write_macro_workbook(
        output_path=output_path,
        indicators=indicators,
        merged=merged,
        changed_cells=changed_cells,
        update_status=update_status,
        source_status=source_status,
    )
    prev_label = previous_workbook.name if previous_workbook else "無前版範本"
    msg = (
        f"已依 {config_path.name} 與 {prev_label} 產出 {output_path} "
        f"（資料目錄：{latest_tag}，共 {len(indicators)} 項指標，月份：{months[0] if months else '無'}～{months[-1] if months else '無'}）"
    )
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode("ascii", errors="replace").decode("ascii"))
    return output_path, months, update_status


def main():
    build_macro_workbook()


if __name__ == "__main__":
    main()
