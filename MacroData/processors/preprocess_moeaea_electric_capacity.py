from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
import logging
import math
import os
from pathlib import Path
import re
from typing import Any, Optional

import pandas as pd


TARGET_NAME = "全國太陽光電發電裝置容量"
INPUT_PREFIX = f"{TARGET_NAME}_"
DATE_SERIES_NAME = "日期"
CAPACITY_SERIES_NAME = "全國-太陽光電"
OUTPUT_COLUMNS = ["日期", "全國-太陽光電"]
ROC_MONTH_PATTERN = re.compile(r"(?P<year>\d{1,3})年(?P<month>\d{2})月")
logger = logging.getLogger(__name__)


def _month_offset(year: int, month: int, offset: int) -> tuple[int, int]:
    month_index = year * 12 + month - 1 + offset
    return month_index // 12, month_index % 12 + 1


def _parse_roc_month(value: Any, position: int) -> tuple[str, tuple[int, int]]:
    if not isinstance(value, str):
        raise ValueError(
            f"Date value at position {position} must be a string; got {value!r}."
        )

    match = ROC_MONTH_PATTERN.fullmatch(value.strip())
    if match is None:
        raise ValueError(
            f"Date value at position {position} has invalid format {value!r}; "
            "expected 民國年MM月, for example 114年01月."
        )

    roc_year = int(match.group("year"))
    month = int(match.group("month"))
    if roc_year < 1:
        raise ValueError(
            f"Date value at position {position} has an invalid ROC year: {value!r}."
        )
    if not 1 <= month <= 12:
        raise ValueError(
            f"Date value at position {position} has an invalid month: {value!r}."
        )

    ad_year = roc_year + 1911
    return f"{ad_year:04d}-{month:02d}", (ad_year, month)


def _parse_number(value: Any, position: int) -> Any:
    if value is None:
        return pd.NA
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return pd.NA
        text = text.replace(",", "")
    elif isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"Capacity value at position {position} must be a number or numeric "
            f"string, got {value!r}."
        )
    else:
        text = str(value)

    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(
            f"Capacity value at position {position} is not numeric: {value!r}."
        ) from exc
    if not number.is_finite():
        raise ValueError(
            f"Capacity value at position {position} is not finite: {value!r}."
        )

    if number == number.to_integral_value():
        return int(number)
    float_number = float(number)
    if not math.isfinite(float_number):
        raise ValueError(
            f"Capacity value at position {position} is outside the supported "
            f"numeric range: {value!r}."
        )
    return float_number


def validation_data(payload: object) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("JSON root must contain an object.")
    if "success" not in payload or "data" not in payload:
        raise ValueError("JSON root must contain both 'success' and 'data'.")
    if payload["success"] is not True:
        raise ValueError("The API response success value must be boolean true.")

    data = payload["data"]
    if not isinstance(data, list) or not data:
        raise ValueError("JSON key 'data' must contain a non-empty array.")

    series: dict[str, dict[str, Any]] = {}
    allowed_names = {DATE_SERIES_NAME, CAPACITY_SERIES_NAME}
    for position, row in enumerate(data, start=1):
        if not isinstance(row, dict):
            raise ValueError(f"Data row {position} must be an object.")

        name = row.get("name")
        unit = row.get("unit")
        values = row.get("values")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"Data row {position} has an invalid or missing 'name'.")
        if name not in allowed_names:
            raise ValueError(
                f"Unexpected data series name {name!r} at row {position}; "
                f"only {sorted(allowed_names)!r} are supported."
            )
        if name in series:
            raise ValueError(f"Duplicate data series name {name!r}.")
        if not isinstance(unit, str) or not unit.strip():
            raise ValueError(f"Data row {position} ({name!r}) has an invalid 'unit'.")
        if not isinstance(values, list) or not values:
            raise ValueError(
                f"Data row {position} ({name!r}) must contain a non-empty 'values' array."
            )

        series[name] = row

    missing = sorted(allowed_names - set(series))
    if missing:
        raise ValueError(f"Missing required data series: {missing}.")

    date_series = series[DATE_SERIES_NAME]
    capacity_series = series[CAPACITY_SERIES_NAME]
    if date_series["unit"] != "民國日期":
        raise ValueError(
            f"Unexpected unit for {DATE_SERIES_NAME!r}: "
            f"{date_series['unit']!r}; expected '民國日期'."
        )
    if capacity_series["unit"] != "千瓩(MW)":
        raise ValueError(
            f"Unexpected unit for {CAPACITY_SERIES_NAME!r}: "
            f"{capacity_series['unit']!r}; expected '千瓩(MW)'."
        )

    date_values = date_series["values"]
    capacity_values = capacity_series["values"]
    if len(date_values) != len(capacity_values):
        raise ValueError(
            "Date and capacity series lengths differ: "
            f"日期={len(date_values)}, 全國-太陽光電={len(capacity_values)}."
        )

    return payload


def transform_payload(payload: object) -> pd.DataFrame:
    validation_data(payload)
    data = payload["data"]
    series = {row["name"]: row for row in data}
    date_values = series[DATE_SERIES_NAME]["values"]
    capacity_values = series[CAPACITY_SERIES_NAME]["values"]

    rows = []
    seen_periods = set()
    periods = []
    for position, (raw_date, raw_capacity) in enumerate(
        zip(date_values, capacity_values), start=1
    ):
        normalized_date, period = _parse_roc_month(raw_date, position)
        if period in seen_periods:
            raise ValueError(
                f"Duplicate observation month {normalized_date} at position {position}."
            )
        seen_periods.add(period)
        if periods and period <= periods[-1]:
            raise ValueError(
                f"Observation months must be strictly increasing; "
                f"found {normalized_date} after {rows[-1]['日期']}."
            )
        periods.append(period)

        try:
            capacity = _parse_number(raw_capacity, position)
        except ValueError as exc:
            raise ValueError(f"{exc} (month {normalized_date}).") from exc
        rows.append(
            {
                "日期": normalized_date,
                "全國-太陽光電": capacity,
            }
        )

    missing_periods = []
    for current, following in zip(periods, periods[1:]):
        missing = _month_offset(current[0], current[1], 1)
        while missing < following:
            missing_periods.append(f"{missing[0]:04d}-{missing[1]:02d}")
            missing = _month_offset(missing[0], missing[1], 1)
    if missing_periods:
        logger.warning(
            "全國太陽光電發電裝置容量 has missing monthly observations: %s. "
            "Source rows are preserved unchanged.",
            ", ".join(missing_periods),
        )

    frame = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)
    if len(frame) != len(date_values):
        raise ValueError(
            f"Input/output row count mismatch: {len(date_values)} != {len(frame)}."
        )
    if list(frame.columns) != OUTPUT_COLUMNS:
        raise ValueError(
            f"Output columns must be {OUTPUT_COLUMNS!r}; got {list(frame.columns)!r}."
        )
    return frame


def _find_input_file(folder: str) -> Path:
    original_folder = Path(folder) / "original"
    if not original_folder.is_dir():
        raise FileNotFoundError(f"Original data folder does not exist: {original_folder}")

    candidates = sorted(
        path
        for path in original_folder.iterdir()
        if path.is_file()
        and path.name.startswith(INPUT_PREFIX)
        and path.suffix.lower() == ".json"
        and "(修正)" not in path.name
    )
    if not candidates:
        raise FileNotFoundError(
            f"No {TARGET_NAME} JSON file found in {original_folder}."
        )
    return candidates[-1]


def _write_excel(frame: pd.DataFrame, output_path: Path) -> None:
    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        frame.to_excel(writer, index=False, sheet_name="資料")
        worksheet = writer.sheets["資料"]
        for row_number in range(2, len(frame) + 2):
            worksheet.cell(
                row=row_number,
                column=2,
            ).number_format = "#,##0.000000"


def process_folder(folder: str) -> str:
    folder = str(Path(folder).resolve())
    source_path = _find_input_file(folder)
    try:
        with source_path.open("r", encoding="utf-8-sig") as source_file:
            payload = json.load(source_file)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Invalid JSON in {source_path}: line {exc.lineno}, column {exc.colno}: "
            f"{exc.msg}"
        ) from exc

    frame = transform_payload(payload)

    result_folder = Path(folder) / "result"
    result_folder.mkdir(parents=True, exist_ok=True)
    output_path = result_folder / f"{source_path.stem}(修正).xlsx"
    _write_excel(frame, output_path)
    logger.info(
        "Processed %s rows from %s into %s.",
        len(frame),
        source_path,
        output_path,
    )
    return str(output_path)


def main(date_tag: Optional[str] = None) -> str:
    if date_tag is None:
        date_tag = datetime.now().strftime("%Y%m%d")
    if re.fullmatch(r"\d{8}", date_tag) is None:
        raise ValueError(f"date_tag must use YYYYMMDD format: {date_tag!r}.")
    try:
        datetime.strptime(date_tag, "%Y%m%d")
    except ValueError as exc:
        raise ValueError(f"date_tag is not a valid calendar date: {date_tag!r}.") from exc
    return process_folder(os.path.join(".", "data", date_tag))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()