
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
import logging
import math
import os
from pathlib import Path
import re
from typing import Any, Optional

import pandas as pd


TARGET_NAME = "中央銀行五大銀行新承做放款金額與利率依期間"
INPUT_PREFIX = f"{TARGET_NAME}_"
EXPECTED_CATEGORIES = (
    "購屋貸款",
    "資本支出貸款",
    "週轉金貸款",
    "消費性貸款",
    "合計",
)
EXPECTED_MEASURES = ("金額", "利率")
OUTPUT_COLUMNS = ["日期"] + [
    f"{category}_{measure}"
    for category in EXPECTED_CATEGORIES
    for measure in EXPECTED_MEASURES
]
EXPECTED_FILENAME = "EH45M01.px"
EXPECTED_MATRIX = "EH45"
EXPECTED_LINK = "FileName=EH45M01"
PERIOD_PATTERN = re.compile(r"(\d{4})M(\d{2})")
logger = logging.getLogger(__name__)


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Metadata field {field!r} must be a non-empty string.")
    return value.strip()


def _validate_metadata(payload: dict[str, Any], today: date) -> date:
    metadata = payload.get("meta")
    if not isinstance(metadata, dict):
        raise ValueError("JSON key 'meta' must contain an object.")

    filename = _require_text(metadata.get("filename"), "filename")
    matrix = _require_text(metadata.get("matrix"), "matrix")
    link = _require_text(metadata.get("links"), "links")
    _require_text(metadata.get("title"), "title")
    _require_text(metadata.get("sender"), "sender")
    _require_text(metadata.get("units"), "units")

    if filename != EXPECTED_FILENAME:
        raise ValueError(
            f"Unexpected indicator filename {filename!r}; expected {EXPECTED_FILENAME!r}."
        )
    if matrix != EXPECTED_MATRIX or EXPECTED_LINK not in link:
        raise ValueError(
            "Metadata does not identify the expected EH45M01 indicator "
            f"(matrix={matrix!r}, links={link!r})."
        )

    updated_text = _require_text(metadata.get("last_updated"), "last_updated")
    try:
        updated_date = date.fromisoformat(updated_text)
    except ValueError as exc:
        raise ValueError(
            f"Metadata field 'last_updated' must use YYYY-MM-DD: {updated_text!r}."
        ) from exc
    if updated_date > today:
        raise ValueError(
            f"Metadata last_updated {updated_date} is later than today {today}."
        )
    return updated_date


def _schema_labels(structure: dict[str, Any], key: str) -> list[str]:
    entries = structure.get(key)
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"JSON key 'data.structure.{key}' must be a non-empty list.")

    labels = []
    for position, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise ValueError(
                f"Schema entry data.structure.{key}[{position - 1}] must be an object."
            )
        label = _require_text(entry.get("data"), f"data.structure.{key}[{position - 1}].data")
        labels.append(label)
    if len(labels) != len(set(labels)):
        raise ValueError(f"Schema dimension data.structure.{key} contains duplicate labels.")
    return labels


def _validate_schema(payload: dict[str, Any]) -> dict[tuple[str, str], int]:
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ValueError("JSON key 'data' must contain an object.")
    structure = data.get("structure")
    if not isinstance(structure, dict):
        raise ValueError("JSON key 'data.structure' must contain an object.")

    categories = _schema_labels(structure, "Table1")
    measures = _schema_labels(structure, "Table2")
    if set(categories) != set(EXPECTED_CATEGORIES):
        missing = sorted(set(EXPECTED_CATEGORIES) - set(categories))
        unexpected = sorted(set(categories) - set(EXPECTED_CATEGORIES))
        raise ValueError(
            f"Category schema drift; missing={missing}, unexpected={unexpected}."
        )
    if set(measures) != set(EXPECTED_MEASURES):
        missing = sorted(set(EXPECTED_MEASURES) - set(measures))
        unexpected = sorted(set(measures) - set(EXPECTED_MEASURES))
        raise ValueError(
            f"Measure schema drift; missing={missing}, unexpected={unexpected}."
        )

    # The source array is category-major, with Table2 measures within each category.
    column_positions = {}
    position = 1
    for category in categories:
        for measure in measures:
            column_positions[(category, measure)] = position
            position += 1
    return column_positions


def _parse_period(
    value: Any, row_number: int, today: date
) -> tuple[str, Optional[tuple[int, int]]]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return "", None
    if not isinstance(value, str):
        raise ValueError(f"Data row {row_number} has a non-string period: {value!r}.")
    match = PERIOD_PATTERN.fullmatch(value.strip())
    if match is None:
        raise ValueError(
            f"Data row {row_number} has an invalid period {value!r}; expected YYYYMmm."
        )
    year, month = int(match.group(1)), int(match.group(2))
    if year < 1 or not 1 <= month <= 12:
        raise ValueError(f"Data row {row_number} has an invalid calendar period {value!r}.")
    if (year, month) > (today.year, today.month):
        raise ValueError(f"Data row {row_number} is later than today: {value!r}.")
    return f"{year:04d}-{month:02d}", (year, month)


def _parse_number(value: Any) -> Any:
    if value is None or (isinstance(value, str) and not value.strip()):
        return pd.NA
    if isinstance(value, bool):
        raise InvalidOperation
    text = str(value).strip().replace(",", "")
    number = Decimal(text)
    if not number.is_finite():
        raise InvalidOperation
    if number == number.to_integral_value():
        return int(number)
    float_number = float(number)
    if not math.isfinite(float_number):
        raise InvalidOperation
    return float_number


def _month_offset(year: int, month: int, offset: int) -> tuple[int, int]:
    month_index = year * 12 + month - 1 + offset
    return month_index // 12, month_index % 12 + 1


def _scheduled_update_date(today: date) -> date:
    if today.day >= 10:
        return date(today.year, today.month, 10)
    year, month = _month_offset(today.year, today.month, -1)
    return date(year, month, 10)


def _validate_freshness(
    payload: dict[str, Any],
    updated_date: date,
    periods: list[tuple[int, int]],
    today: date,
    previous_data_sets: Optional[list[Any]] = None,
) -> None:
    due_date = _scheduled_update_date(today)
    if updated_date < due_date:
        logger.warning(
            "中央銀行五大銀行購物利率 is stale: last_updated=%s, expected update date=%s.",
            updated_date,
            due_date,
        )

    expected_period = _month_offset(due_date.year, due_date.month, -2)
    if not periods:
        logger.warning("中央銀行五大銀行購物利率 contains no valid observation periods.")
    elif max(periods) < expected_period:
        latest_period = max(periods)
        logger.warning(
            "中央銀行五大銀行購物利率 observations are behind the expected N-2 period: "
            "latest=%04d-%02d, expected at least %04d-%02d (update due %s).",
            latest_period[0],
            latest_period[1],
            expected_period[0],
            expected_period[1],
            due_date,
        )

    current_data_sets = payload["data"]["dataSets"]
    if previous_data_sets is not None and current_data_sets == previous_data_sets:
        logger.warning(
            "中央銀行五大銀行購物利率 dataSets are unchanged from the snapshot before the scheduled "
            "update date %s; the source may not have published refreshed data.",
            due_date,
        )


def transform_payload(
    payload: Any,
    today: Optional[date] = None,
    previous_data_sets: Optional[list[Any]] = None,
) -> pd.DataFrame:
    today = today or date.today()
    if not isinstance(payload, dict):
        raise ValueError("The JSON root must be an object.")

    updated_date = _validate_metadata(payload, today)
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ValueError("JSON key 'data' must contain an object.")
    data_sets = data.get("dataSets")
    if not isinstance(data_sets, list) or not data_sets:
        raise ValueError("JSON key 'data.dataSets' must be a non-empty list.")

    positions = _validate_schema(payload)
    expected_row_length = 1 + len(positions)
    rows = []
    periods: list[tuple[int, int]] = []
    seen_periods = set()
    invalid_values = []

    for row_number, source_row in enumerate(data_sets, start=1):
        if not isinstance(source_row, (list, tuple)):
            raise ValueError(f"Data row {row_number} must be a list or tuple.")
        if len(source_row) != expected_row_length:
            raise ValueError(
                f"Data row {row_number} has {len(source_row)} fields; "
                f"schema requires {expected_row_length}."
            )

        normalized_period, period = _parse_period(source_row[0], row_number, today)
        if period is not None:
            if period in seen_periods:
                raise ValueError(f"Duplicate observation period {normalized_period}.")
            seen_periods.add(period)
            periods.append(period)

        output_row = {"日期": normalized_period}
        for category in EXPECTED_CATEGORIES:
            for measure in EXPECTED_MEASURES:
                source_position = positions[(category, measure)]
                raw_value = source_row[source_position]
                column_name = f"{category}_{measure}"
                try:
                    output_row[column_name] = _parse_number(raw_value)
                except (InvalidOperation, ValueError):
                    output_row[column_name] = (
                        json.dumps(raw_value, ensure_ascii=False)
                        if isinstance(raw_value, (dict, list))
                        else raw_value
                    )
                    invalid_values.append((row_number, column_name, raw_value))
        rows.append(output_row)

    if any(left >= right for left, right in zip(periods, periods[1:])):
        logger.warning(
            "中央銀行五大銀行購物利率 periods are not in strictly ascending order; preserving source order."
        )

    missing_periods = []
    for current, following in zip(periods, periods[1:]):
        if following <= current:
            continue
        missing = _month_offset(current[0], current[1], 1)
        while missing < following:
            missing_periods.append(f"{missing[0]:04d}-{missing[1]:02d}")
            missing = _month_offset(missing[0], missing[1], 1)
    if missing_periods:
        logger.warning(
            "中央銀行五大銀行購物利率 has missing monthly observations: %s. Rows are preserved unchanged.",
            ", ".join(missing_periods[:20]),
        )
        if len(missing_periods) > 20:
            logger.warning("Additional missing months not listed: %d.", len(missing_periods) - 20)

    if invalid_values:
        logger.warning(
            "中央銀行五大銀行購物利率 contains %d non-numeric value(s); original values were preserved. "
            "Examples: %s",
            len(invalid_values),
            invalid_values[:10],
        )

    frame = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)
    _validate_totals(frame)
    if len(frame) != len(data_sets):
        raise ValueError(
            f"Input/output row count mismatch: {len(data_sets)} != {len(frame)}."
        )

    _validate_freshness(payload, updated_date, periods, today, previous_data_sets)
    return frame


def _validate_totals(frame: pd.DataFrame) -> None:
    detail_columns = [
        f"{category}_金額" for category in EXPECTED_CATEGORIES if category != "合計"
    ]
    total_column = "合計_金額"
    tolerance = Decimal("3")

    for row_number, row in frame.iterrows():
        values = [row[column] for column in detail_columns]
        total = row[total_column]
        if any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or (isinstance(value, float) and not math.isfinite(value))
            for value in values
        ):
            continue
        if (
            not isinstance(total, (int, float))
            or isinstance(total, bool)
            or (isinstance(total, float) and not math.isfinite(total))
        ):
            continue
        detail_sum = sum(Decimal(str(value)) for value in values)
        difference = abs(detail_sum - Decimal(str(total)))
        if difference > tolerance:
            raise ValueError(
                f"Total amount mismatch at row {row_number + 1}, date {row['日期']}: "
                f"details={detail_sum}, total={total}, tolerance={tolerance}."
            )


def _find_previous_snapshot(folder: str, due_date: date) -> Optional[list[Any]]:
    data_root = Path(folder).parent
    cutoff = due_date.strftime("%Y%m%d")
    candidates = []
    if not data_root.is_dir():
        return None

    for dated_folder in data_root.iterdir():
        if (
            not dated_folder.is_dir()
            or re.fullmatch(r"\d{8}", dated_folder.name) is None
            or dated_folder.name >= cutoff
        ):
            continue
        original_folder = dated_folder / "original"
        if not original_folder.is_dir():
            continue
        for path in original_folder.iterdir():
            if path.name.startswith(INPUT_PREFIX) and path.suffix.lower() == ".json":
                candidates.append((dated_folder.name, path))

    if not candidates:
        return None
    _, previous_path = max(candidates, key=lambda item: (item[0], item[1].name))
    with previous_path.open("r", encoding="utf-8-sig") as source_file:
        previous_payload = json.load(source_file)
    if not isinstance(previous_payload, dict):
        return None
    previous_data = previous_payload.get("data")
    if not isinstance(previous_data, dict):
        return None
    previous_data_sets = previous_data.get("dataSets")
    return previous_data_sets if isinstance(previous_data_sets, list) else None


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
        for column_number, column_name in enumerate(frame.columns, start=1):
            if column_name == "日期":
                continue
            cell_format = (
                '#,##0.000"%"'
                if column_name.endswith("_利率")
                else "#,##0"
            )
            for row_number in range(2, len(frame) + 2):
                worksheet.cell(row=row_number, column=column_number).number_format = cell_format


def process_folder(folder: str) -> str:
    folder = str(Path(folder).resolve())
    source_path = _find_input_file(folder)
    with source_path.open("r", encoding="utf-8-sig") as source_file:
        payload = json.load(source_file)

    today = date.today()
    due_date = _scheduled_update_date(today)
    previous_data_sets = _find_previous_snapshot(folder, due_date)
    frame = transform_payload(payload, today=today, previous_data_sets=previous_data_sets)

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
