from datetime import date, datetime
import json
import logging
import math
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Optional

import pandas as pd


TARGET_NAME = "非製造業採購經理人指數NMI產業別"
INPUT_PREFIX = f"{TARGET_NAME}_"
NMI_INDICATOR_NAME = "產業別NMI"
NMI_INDICATOR_CODE = "NMI0101"
EXPECTED_UNIT = "(%)"
DATE_PATTERN = re.compile(r"[0-9]{6}")
NMI_SHEET_NAME = "NMI值"
DETAIL_SHEET_NAME = "產業別明細"

EXPECTED_INDUSTRIES = {
    "173": ("住宿餐飲業", "NMI0101"),
    "186": ("營造暨不動產業", "NMI0201"),
    "199": ("教育暨專業科學業", "NMI0301"),
    "212": ("金融保險業", "NMI0401"),
    "225": ("資訊暨通訊傳播業", "NMI0501"),
    "238": ("零售業", "NMI0601"),
    "251": ("運輸倉儲業", "NMI0701"),
    "264": ("批發業", "NMI0801"),
}
EXPECTED_INDICATORS = (
    ("產業別NMI", "NMI0101"),
    ("商業活動", "NMI0102"),
    ("新增訂單", "NMI0103"),
    ("人力僱用", "NMI0104"),
    ("供應商交貨時間", "NMI0105"),
    ("存貨", "NMI0106"),
    ("採購價格", "NMI0107"),
    ("未完成訂單", "NMI0108"),
    ("服務輸出/出口", "NMI0109"),
    ("服務輸入/進口", "NMI0110"),
    ("服務收費價格", "NMI0111"),
    ("存貨觀感", "NMI0112"),
    ("未來六個月展望", "NMI0113"),
)

# Order and labels follow the NMI output contract.
NMI_COLUMNS_BY_INDUSTRY = {
    "264": "NMI_批發業",
    "238": "NMI_零售業",
    "173": "NMI_住宿餐飲業",
    "186": "NMI_營造暨不動產業",
    "199": "NMI_教育暨專業科學業",
    "212": "NMI_金融保險業",
    "225": "NMI_資訊暨通訊傳播業",
    "251": "NMI_運輸倉儲業",
}
NMI_COLUMNS = ["日期", *NMI_COLUMNS_BY_INDUSTRY.values()]
DETAIL_COLUMNS = [
    "日期",
    "產業代碼",
    "產業名稱",
    "產業指標代碼",
    "細項代碼",
    "細項名稱",
    "觀測值",
    "單位",
]
logger = logging.getLogger(__name__)


def _warn_and_raise(message: str) -> None:
    logger.warning("%s", message)
    raise ValueError(message)

def _month_index(period: str) -> int:
    return int(period[:4]) * 12 + int(period[4:])


def _missing_months(periods: list[str]) -> list[str]:
    missing: list[str] = []
    ordered = sorted(periods)
    for earlier, later in zip(ordered, ordered[1:]):
        for month_index in range(_month_index(earlier) + 1, _month_index(later)):
            year = (month_index - 1) // 12
            month = (month_index - 1) % 12 + 1
            missing.append(f"{year:04d}{month:02d}")
    return missing


def _normalize_indicator_name(name: str) -> str:
    return re.sub(r"\s+", "", name)


def validation_data(
    payload: object, as_of: Optional[date] = None
) -> dict[str, Any]:
    if as_of is None:
        as_of = date.today()
    if not isinstance(payload, dict):
        _warn_and_raise("JSON root must be an object.")

    line = payload.get("line")
    line2 = payload.get("line2")
    if not isinstance(line, dict) or not line:
        _warn_and_raise("JSON key 'line' must be a non-empty object.")
    if not isinstance(line2, list) or not line2:
        _warn_and_raise("JSON key 'line2' must be a non-empty array.")

    indicator_ids: set[int] = set()
    observed_indicators: list[tuple[str, str]] = []
    nmi_indicator_indexes: list[int] = []
    for index, indicator in enumerate(line2):
        context = f"line2 indicator index {index}"
        if not isinstance(indicator, dict):
            _warn_and_raise(f"{context} must be an object.")
        for field in ("name", "unit", "code"):
            value = indicator.get(field)
            if not isinstance(value, str) or not value.strip():
                _warn_and_raise(f"{context} has an invalid or missing {field!r}.")

        indicator_id = indicator.get("id")
        if isinstance(indicator_id, bool) or not isinstance(indicator_id, int):
            _warn_and_raise(f"{context} has an invalid integer id.")
        if indicator_id in indicator_ids:
            _warn_and_raise(f"{context} duplicates indicator id {indicator_id}.")
        indicator_ids.add(indicator_id)

        sort_value = indicator.get("sort")
        if isinstance(sort_value, bool) or not isinstance(sort_value, int):
            _warn_and_raise(f"{context} has an invalid integer sort.")
        observed_indicators.append((indicator["name"], indicator["code"]))
        if (
            indicator["name"] == NMI_INDICATOR_NAME
            and indicator["code"] == NMI_INDICATOR_CODE
        ):
            nmi_indicator_indexes.append(index)
        if indicator["unit"] != EXPECTED_UNIT:
            logger.warning(
                "%s has unit %r; the documented source unit is %r. "
                "The source value will not be converted.",
                context,
                indicator["unit"],
                EXPECTED_UNIT,
            )

    if len(nmi_indicator_indexes) != 1:
        _warn_and_raise(
            "Expected exactly one line2 indicator matching "
            f"name={NMI_INDICATOR_NAME!r} and code={NMI_INDICATOR_CODE!r}; "
            f"found {len(nmi_indicator_indexes)}."
        )

    normalized_observed_indicators = tuple(
        (_normalize_indicator_name(name), code)
        for name, code in observed_indicators
    )
    normalized_expected_indicators = tuple(
        (_normalize_indicator_name(name), code)
        for name, code in EXPECTED_INDICATORS
    )
    if set(normalized_observed_indicators) != set(normalized_expected_indicators):
        logger.warning(
            "NMI indicator collection differs from the known definition: "
            "observed=%s, expected=%s",
            observed_indicators,
            EXPECTED_INDICATORS,
        )

    observed_industries: dict[str, tuple[str, str]] = {}
    all_periods: set[str] = set()
    for industry_id, industry in line.items():
        context = f"industry ID {industry_id!r}"
        if not isinstance(industry_id, str):
            _warn_and_raise(f"{context} key must be a string.")
        if not isinstance(industry, dict):
            _warn_and_raise(f"{context} must be an object.")

        for field in ("name", "unit", "code"):
            value = industry.get(field)
            if not isinstance(value, str) or not value.strip():
                _warn_and_raise(f"{context} has an invalid or missing {field!r}.")
        industry_value_id = industry.get("id")
        if isinstance(industry_value_id, bool) or not isinstance(
            industry_value_id, int
        ):
            _warn_and_raise(f"{context} has an invalid integer id.")
        if str(industry_value_id) != industry_id:
            _warn_and_raise(
                f"{context} key does not match industry id {industry_value_id}."
            )

        observed_industries[industry_id] = (industry["name"], industry["code"])
        if industry["unit"] != EXPECTED_UNIT:
            logger.warning(
                "%s has unit %r; the documented source unit is %r. "
                "The source value will not be converted.",
                context,
                industry["unit"],
                EXPECTED_UNIT,
            )

        data = industry.get("data")
        if not isinstance(data, list) or not data:
            _warn_and_raise(f"{context} has no non-empty 'data' array.")
        if len(data) != len(line2):
            _warn_and_raise(
                f"{context} data length {len(data)} does not match "
                f"line2 length {len(line2)}."
            )

        series_ranges: list[tuple[str, str]] = []
        for indicator_index, series in enumerate(data):
            indicator = line2[indicator_index]
            series_context = (
                f"{context}, indicator index {indicator_index} "
                f"({indicator['name']!r}/{indicator['code']})"
            )
            if not isinstance(series, list) or not series:
                _warn_and_raise(f"{series_context} has no non-empty time series.")

            periods: list[str] = []
            seen_periods: set[str] = set()
            previous_period: Optional[str] = None
            for point_index, point in enumerate(series):
                point_context = f"{series_context}, point {point_index}"
                if not isinstance(point, dict):
                    _warn_and_raise(f"{point_context} must be an object.")
                if not all(field in point for field in ("id", "x", "y")):
                    _warn_and_raise(f"{point_context} must contain id, x, and y.")

                point_id = point["id"]
                if isinstance(point_id, bool) or not isinstance(point_id, int):
                    _warn_and_raise(f"{point_context} has an invalid integer id.")

                period = point["x"]
                if not isinstance(period, str) or DATE_PATTERN.fullmatch(period) is None:
                    _warn_and_raise(
                        f"{point_context} has invalid YYYYMM period {period!r}."
                    )
                year = int(period[:4])
                month = int(period[4:])
                if year < 1 or not 1 <= month <= 12:
                    _warn_and_raise(
                        f"{point_context} has invalid calendar period {period!r}."
                    )
                if (year, month) > (as_of.year, as_of.month):
                    _warn_and_raise(
                        f"{point_context} period {period} is later than "
                        f"{as_of.year:04d}{as_of.month:02d}."
                    )
                if period in seen_periods:
                    _warn_and_raise(f"{series_context} has duplicate period {period}.")
                if previous_period is not None and period <= previous_period:
                    _warn_and_raise(
                        f"{series_context} is not strictly increasing: "
                        f"{period} follows {previous_period}."
                    )
                seen_periods.add(period)
                periods.append(period)
                previous_period = period
                all_periods.add(period)

                value = point["y"]
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                ):
                    _warn_and_raise(
                        f"{point_context} has invalid finite numeric y={value!r}."
                    )
                if not 0 <= value <= 100:
                    logger.warning(
                        "%s has value %r outside the observed 0 to 100 range.",
                        point_context,
                        value,
                    )

            missing = _missing_months(periods)
            if missing:
                logger.warning(
                    "%s has missing monthly observations: %s.",
                    series_context,
                    ", ".join(missing),
                )
            series_ranges.append((periods[0], periods[-1]))

        starts = {period_range[0] for period_range in series_ranges}
        ends = {period_range[1] for period_range in series_ranges}
        if len(starts) > 1:
            logger.warning(
                "%s has inconsistent series start periods: %s.",
                context,
                sorted(starts),
            )
        if len(ends) > 1:
            logger.warning(
                "%s has inconsistent series end periods: %s.",
                context,
                sorted(ends),
            )

    if observed_industries != EXPECTED_INDUSTRIES:
        logger.warning(
            "NMI industry collection differs from the known definition: "
            "observed=%s, expected=%s",
            observed_industries,
            EXPECTED_INDUSTRIES,
        )

    if all_periods:
        latest_period = max(all_periods)
        current_period = f"{as_of.year:04d}{as_of.month:02d}"
        if latest_period < current_period:
            logger.warning(
                "Latest observed NMI month %s is earlier than the execution month %s.",
                latest_period,
                current_period,
            )

    return payload


def transform_payload(
    payload: object, as_of: Optional[date] = None
) -> tuple[pd.DataFrame, pd.DataFrame]:
    validation_data(payload, as_of)
    line = payload["line"]
    line2 = payload["line2"]
    nmi_index = next(
        index
        for index, indicator in enumerate(line2)
        if indicator["name"] == NMI_INDICATOR_NAME
        and indicator["code"] == NMI_INDICATOR_CODE
    )

    nmi_values: dict[str, dict[str, int | float]] = {
        industry_id: {} for industry_id in NMI_COLUMNS_BY_INDUSTRY
    }
    nmi_periods: set[str] = set()
    detail_rows: list[dict[str, Any]] = []
    for industry_id, industry in line.items():
        for indicator_index, series in enumerate(industry["data"]):
            indicator = line2[indicator_index]
            for point in series:
                period = point["x"]
                normalized_period = f"{period[:4]}-{period[4:]}"
                value = point["y"]
                detail_rows.append(
                    {
                        "日期": normalized_period,
                        "產業代碼": industry_id,
                        "產業名稱": industry["name"],
                        "產業指標代碼": industry["code"],
                        "細項代碼": indicator["code"],
                        "細項名稱": indicator["name"],
                        "觀測值": value,
                        "單位": indicator["unit"],
                    }
                )

                if indicator_index == nmi_index and industry_id in nmi_values:
                    nmi_periods.add(period)
                    nmi_values[industry_id][normalized_period] = value

    if not nmi_periods:
        raise ValueError(
            "No NMI observations found for the known industries; "
            "cannot create the 'NMI值' worksheet."
        )

    nmi_rows = []
    for period in sorted(nmi_periods):
        normalized_period = f"{period[:4]}-{period[4:]}"
        row: dict[str, Any] = {"日期": normalized_period}
        for industry_id, column in NMI_COLUMNS_BY_INDUSTRY.items():
            row[column] = nmi_values[industry_id].get(normalized_period)
        nmi_rows.append(row)

    nmi_frame = pd.DataFrame(nmi_rows, columns=NMI_COLUMNS)
    detail_frame = pd.DataFrame(detail_rows, columns=DETAIL_COLUMNS)
    expected_detail_rows = sum(
        len(series)
        for industry in line.values()
        for series in industry["data"]
    )
    if len(detail_frame) != expected_detail_rows:
        raise ValueError(
            f"Detail output row count {len(detail_frame)} does not match "
            f"input observation count {expected_detail_rows}."
        )
    if list(nmi_frame.columns) != NMI_COLUMNS:
        raise ValueError("NMI output columns do not match the fixed schema.")
    if list(detail_frame.columns) != DETAIL_COLUMNS:
        raise ValueError("Detail output columns do not match the fixed schema.")
    return nmi_frame, detail_frame


def process_file(input_path: str, output_path: str) -> str:
    try:
        with open(input_path, "r", encoding="utf-8") as source_file:
            payload = json.load(source_file)
    except json.JSONDecodeError as error:
        raise ValueError(f"Invalid JSON in {input_path}: {error}") from error
    except OSError as error:
        raise OSError(f"Could not read input file {input_path}: {error}") from error

    try:
        nmi_frame, detail_frame = transform_payload(payload)
    except ValueError as error:
        raise ValueError(f"Invalid NMI data in {input_path}: {error}") from error

    output_directory = os.path.dirname(output_path) or "."
    os.makedirs(output_directory, exist_ok=True)
    temporary_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=output_directory,
            prefix=f".{Path(output_path).stem}.",
            suffix=".xlsx",
            delete=False,
        ) as temporary_file:
            temporary_path = temporary_file.name

        try:
            with pd.ExcelWriter(temporary_path, engine="openpyxl") as writer:
                nmi_frame.to_excel(writer, sheet_name=NMI_SHEET_NAME, index=False)
                detail_frame.to_excel(
                    writer, sheet_name=DETAIL_SHEET_NAME, index=False
                )
            os.replace(temporary_path, output_path)
            temporary_path = None
        except OSError as error:
            raise OSError(
                f"Could not write Excel output {output_path}: {error}"
            ) from error
    finally:
        if temporary_path is not None:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass

    logger.info(
        "Processed %s observations into %s NMI months; saved %s",
        len(detail_frame),
        len(nmi_frame),
        output_path,
    )
    return output_path


def process_folder(folder: str) -> list[str]:
    original_directory = Path(folder) / "original"
    if not original_directory.is_dir():
        raise FileNotFoundError(
            f"Original input directory does not exist: {original_directory}"
        )

    input_files = sorted(
        path
        for path in original_directory.iterdir()
        if path.is_file()
        and path.name.startswith(INPUT_PREFIX)
        and path.suffix.lower() == ".json"
    )
    if not input_files:
        raise FileNotFoundError(
            f"No {INPUT_PREFIX}*.json input files found in {original_directory}"
        )

    result_directory = Path(folder) / "result"
    result_directory.mkdir(parents=True, exist_ok=True)
    outputs = []
    for input_path in input_files:
        output_path = result_directory / f"{input_path.stem}(修正).xlsx"
        outputs.append(process_file(str(input_path), str(output_path)))
    return outputs


def main(date_tag: Optional[str] = None) -> list[str]:
    if date_tag is None:
        date_tag = datetime.now().strftime("%Y%m%d")
    try:
        parsed_date = datetime.strptime(date_tag, "%Y%m%d")
    except ValueError as error:
        raise ValueError(
            f"date_tag must use YYYYMMDD format; received {date_tag!r}."
        ) from error
    if parsed_date.strftime("%Y%m%d") != date_tag:
        raise ValueError(f"date_tag must use YYYYMMDD format; received {date_tag!r}.")
    return process_folder(os.path.join("data", date_tag))


if __name__ == "__main__":
    main()