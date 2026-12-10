from datetime import date, datetime
import json
import logging
import math
import os
import re
import ssl
from urllib.parse import urlencode
from urllib.request import Request, urlopen


API_BASE_URL = "https://ea01.moeaea.gov.tw/a0303/02/api/v1/electric-capacity"
FIXED_QUERY_PARAMS = (
    ("period", "m"),
    ("start_y", "114"),
    ("start_m", "1"),
    ("unit", "mw"),
    ("selection1", "to"),
    ("selection2", "s_inst"),
)
TARGET_NAME = "全國太陽光電發電裝置容量"
DATE_SERIES_NAME = "日期"
CAPACITY_SERIES_NAME = "全國-太陽光電"
ROC_MONTH_PATTERN = re.compile(r"(?P<year>\d{1,3})年(?P<month>\d{2})月")
logger = logging.getLogger(__name__)

# 清理檔名
def sanitize(value: str) -> str:
    return "".join(
        character
        for character in value
        if character.isalnum() or character in " _-."
    ).strip()

# api url
def build_api_url(end_year: int, end_month: int) -> str:
    if end_year < 1 or not 1 <= end_month <= 12:
        raise ValueError("The API end year and month must be a valid ROC date.")

    query = [
        ("period", "m"),
        ("end_y", str(end_year)),
        ("end_m", str(end_month)),
        *FIXED_QUERY_PARAMS[1:],
    ]
    return f"{API_BASE_URL}?{urlencode(query)}"

# 回傳API資料
def _series_by_name(data: list, name: str) -> dict:
    matches = [row for row in data if isinstance(row, dict) and row.get("name") == name]
    if len(matches) != 1:
        logger.warning("Electric capacity API response must contain one %r series", name)
        raise ValueError(f"The Energy Administration API response must contain one {name!r} series.")
    return matches[0]

# 解析年份
def _parse_roc_month(value: object, row_number: int) -> tuple[int, int]:
    if not isinstance(value, str):
        logger.warning("Electric capacity API date value %s is not a string", row_number)
        raise ValueError(f"Date value {row_number} is not a string.")

    match = ROC_MONTH_PATTERN.fullmatch(value)
    if match is None:
        logger.warning("Electric capacity API date value %s has invalid format: %r", row_number, value)
        raise ValueError(f"Date value {row_number} has invalid format: {value!r}.")

    year = int(match.group("year"))
    month = int(match.group("month"))
    if year < 1 or not 1 <= month <= 12:
        logger.warning("Electric capacity API date value %s is not a valid ROC month: %s", row_number, value)
        raise ValueError(f"Date value {row_number} is not a valid ROC month: {value}.")
    return year, month

#驗證API結果 
def validation_data(payload: object) -> dict:
    if not isinstance(payload, dict) or payload.get("success") is not True:
        logger.warning("Electric capacity API response indicates failure or has an invalid structure")
        raise ValueError("The Energy Administration API response indicates failure or is invalid.")

    data = payload.get("data")
    if not isinstance(data, list) or not data:
        logger.warning("Electric capacity API response contains no data")
        raise ValueError("The Energy Administration API response contains no data.")

    for row_number, row in enumerate(data, start=1):
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("name"), str)
            or not isinstance(row.get("unit"), str)
            or not isinstance(row.get("values"), list)
            or not row["values"]
        ):
            logger.warning("Electric capacity API data row %s is empty or invalid", row_number)
            raise ValueError(f"Data row {row_number} is empty or invalid.")

    date_series = _series_by_name(data, DATE_SERIES_NAME)
    capacity_series = _series_by_name(data, CAPACITY_SERIES_NAME)
    if date_series["unit"] != "民國日期" or capacity_series["unit"] != "千瓩(MW)":
        logger.warning("Electric capacity API series units do not match the expected units")
        raise ValueError("The Energy Administration API response contains unexpected series units.")

    periods = [
        _parse_roc_month(value, index)
        for index, value in enumerate(date_series["values"], start=1)
    ]
    capacities = capacity_series["values"]
    if len(periods) != len(capacities):
        logger.warning("Electric capacity API date and capacity series lengths differ")
        raise ValueError("The date and capacity series must contain the same number of values.")

    for index, value in enumerate(capacities, start=1):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            logger.warning("Electric capacity API value %s is not a finite number: %r", index, value)
            raise ValueError(f"Capacity value {index} is not a finite number: {value!r}.")

    return payload

def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
    return ctx

# 取得資料
def _request_data(url: str) -> dict:
    request = Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0"},
    )
    with urlopen(request, timeout=30, context=_ssl_context()) as response:
        payload = json.loads(response.read().decode("utf-8-sig"))
    return validation_data(payload)

# 依執行當天取得當月結束的資料
def fetch_data() -> dict:
    today = date.today()
    end_year = today.year - 1911
    url = build_api_url(end_year, today.month)
    return _request_data(url)

# 取得資料並儲存至指定資料夾
def run(output_dir: str = ".", keep_browser_open: bool = False) -> str:
    del keep_browser_open

    payload = fetch_data()
    date_tag = datetime.now().strftime("%Y%m%d")
    filename = f"{sanitize(TARGET_NAME)}_{date_tag}.json"
    destination = os.path.join(output_dir, filename)

    with open(destination, "w", encoding="utf-8") as output_file:
        json.dump(payload, output_file, ensure_ascii=False, indent=2)
        output_file.write("\n")
    print('downloaded', destination)

    logger.info("saved %s", destination)
    return destination


if __name__ == "__main__":
    run(".", keep_browser_open=False)
