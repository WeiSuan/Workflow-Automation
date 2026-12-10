from datetime import datetime
import json
import logging
import math
import os
import re
import tempfile
from urllib.parse import urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


PAGE_URL = "https://index.ndc.gov.tw/n/zh_tw/data/PMI/industry#/"
API_URL = "https://index.ndc.gov.tw/n/json/data/PMI/industry"
API_PATH = "/n/json/data/PMI/industry"
TARGET_NAME = "製造業採購經理人指數PMI產業別"
TIMEOUT_MS = 60000
MAX_ATTEMPTS = 3

EXPECTED_INDUSTRIES = {
    "70": ("化學暨生技醫療產業", "PMI0101"),
    "85": ("電子暨光學產業", "PMI0201"),
    "100": ("食品暨紡織產業", "PMI0301"),
    "115": ("基礎原物料產業", "PMI0401"),
    "130": ("交通工具產業", "PMI0501"),
    "145": ("電力暨機械設備產業", "PMI0601"),
}
EXPECTED_INDICATORS = (
    ("產業別PMI", "PMI0101"),
    ("新增訂單數量", "PMI0102"),
    ("生產數量", "PMI0103"),
    ("人力僱用數量", "PMI0104"),
    ("供應商交貨時間", "PMI0105"),
    ("存貨", "PMI0106"),
    ("客戶存貨", "PMI0107"),
    ("原物料價格", "PMI0108"),
    ("未完成訂單", "PMI0109"),
    ("新增出口訂單", "PMI0110"),
    ("進口原物料數量", "PMI0111"),
    ("未來六個月展望", "PMI0112"),
)

# 清理檔名
def sanitize(value: str) -> str:
    return "".join(
        character
        for character in value
        if character.isalnum() or character in " _-."
    ).strip()

# 記錄log
def _warning_and_raise(logger, message: str) -> None:
    logger.warning("%s", message)
    raise ValueError(message)

# 檢查API 回應結果
def validation_data(payload: object, api_date: datetime) -> dict:
    logger = logging.getLogger(__name__)

    if not isinstance(payload, dict):
        _warning_and_raise(logger, "PMI industry API payload is not a dictionary")

    line = payload.get("line")
    line2 = payload.get("line2")
    if not isinstance(line, dict) or not line:
        _warning_and_raise(logger, "PMI industry API payload has no non-empty line dictionary")
    if not isinstance(line2, list) or not line2:
        _warning_and_raise(logger, "PMI industry API payload has no non-empty line2 list")

    for indicator_index, indicator in enumerate(line2):
        if not isinstance(indicator, dict):
            _warning_and_raise(
                logger,
                f"PMI indicator index {indicator_index} is not a dictionary",
            )
        for field in ("name", "unit", "code"):
            value = indicator.get(field)
            if not isinstance(value, str) or not value.strip():
                _warning_and_raise(
                    logger,
                    f"PMI indicator index {indicator_index} has invalid {field}",
                )
        indicator_id = indicator.get("id")
        if isinstance(indicator_id, bool) or not isinstance(indicator_id, int):
            _warning_and_raise(
                logger,
                f"PMI indicator index {indicator_index} has invalid integer id",
            )

    for industry_id, industry in line.items():
        context = f"industry ID {industry_id}"
        if not isinstance(industry_id, str):
            _warning_and_raise(logger, f"{context} key is not a string")
        if not isinstance(industry, dict):
            _warning_and_raise(logger, f"{context} is not a dictionary")
        for field in ("name", "unit", "code"):
            value = industry.get(field)
            if not isinstance(value, str) or not value.strip():
                _warning_and_raise(logger, f"{context} has invalid {field}")

        industry_id_value = industry.get("id")
        if isinstance(industry_id_value, bool) or not isinstance(industry_id_value, int):
            _warning_and_raise(logger, f"{context} has invalid integer id")
        elif str(industry_id_value) != industry_id:
            _warning_and_raise(
                logger,
                f"{context} key does not match industry id {industry_id_value}",
            )

        data = industry.get("data")
        if not isinstance(data, list) or not data:
            _warning_and_raise(logger, f"{context} has no non-empty data list")
        if len(data) != len(line2):
            _warning_and_raise(
                logger,
                f"{context} data length {len(data)} does not match line2 length {len(line2)}",
            )

        for indicator_index, series in enumerate(data):
            series_context = f"{context}, indicator index {indicator_index}"
            if not isinstance(series, list) or not series:
                _warning_and_raise(logger, f"{series_context} has no non-empty time series")

            seen_periods = set()
            periods = []
            for point_index, point in enumerate(series):
                point_context = f"{series_context}, point {point_index}"
                if not isinstance(point, dict):
                    _warning_and_raise(logger, f"{point_context} is not a dictionary")
                if "id" not in point or "x" not in point or "y" not in point:
                    _warning_and_raise(
                        logger,
                        f"{point_context} missing id, x, or y",
                    )

                point_id = point["id"]
                if isinstance(point_id, bool) or not isinstance(point_id, int):
                    _warning_and_raise(logger, f"{point_context} has invalid integer id")

                period = point["x"]
                if not isinstance(period, str) or re.fullmatch(r"[0-9]{6}", period) is None:
                    _warning_and_raise(
                        logger,
                        f"{point_context} has invalid YYYYMM period {period!r}",
                    )

                year = int(period[:4])
                month = int(period[4:])
                if year < 1 or not 1 <= month <= 12:
                    _warning_and_raise(
                        logger,
                        f"{point_context} has invalid calendar period {period}",
                    )
                if (year, month) > (api_date.year, api_date.month):
                    _warning_and_raise(
                        logger,
                        f"{point_context} period {period} is later than {api_date.year}{api_date.month:02d}",
                    )
                if period in seen_periods:
                    _warning_and_raise(
                        logger,
                        f"{series_context} has duplicate period {period}",
                    )
                seen_periods.add(period)
                periods.append(period)

                value = point["y"]
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                ):
                    _warning_and_raise(
                        logger,
                        f"{point_context} has invalid finite numeric y",
                    )

            if any(
                isinstance(point["y"], (int, float))
                and not 0 <= point["y"] <= 100
                for point in series
            ):
                logger.warning(
                    "%s contains an observed value outside the 0 to 100 range",
                    series_context,
                )

            if len(periods) > 1:
                logger.debug(
                    "%s period range: %s to %s",
                    series_context,
                    min(periods),
                    max(periods),
                )

    observed_industries = {
        industry_id: (industry["name"], industry["code"])
        for industry_id, industry in line.items()
    }
    if observed_industries != EXPECTED_INDUSTRIES:
        logger.warning(
            "PMI industry collection differs from the known sample: observed=%s, expected=%s",
            observed_industries,
            EXPECTED_INDUSTRIES,
        )

    observed_indicators = tuple(
        (indicator["name"], indicator["code"])
        for indicator in line2
    )
    if observed_indicators != EXPECTED_INDICATORS:
        logger.warning(
            "PMI indicator collection differs from the known sample: observed=%s, expected=%s",
            observed_indicators,
            EXPECTED_INDICATORS,
        )

    all_periods = set()
    for industry_id, industry in line.items():
        series_ranges = []
        for indicator_index, series in enumerate(industry["data"]):
            periods = [point["x"] for point in series]
            all_periods.update(periods)

            ordered_periods = sorted(periods)
            if len(ordered_periods) > 1:
                missing_periods = []
                for earlier, later in zip(ordered_periods, ordered_periods[1:]):
                    earlier_year = int(earlier[:4])
                    earlier_month = int(earlier[4:])
                    later_year = int(later[:4])
                    later_month = int(later[4:])
                    current_index = earlier_year * 12 + earlier_month
                    later_index = later_year * 12 + later_month
                    for month_index in range(current_index + 1, later_index):
                        year = (month_index - 1) // 12
                        month = (month_index - 1) % 12 + 1
                        missing_periods.append(f"{year:04d}{month:02d}")
                if missing_periods:
                    logger.warning(
                        "PMI industry ID %s indicator index %s has non-contiguous months; missing=%s",
                        industry_id,
                        indicator_index,
                        missing_periods,
                    )

            series_ranges.append((ordered_periods[0], ordered_periods[-1]))

        start_periods = {period_range[0] for period_range in series_ranges}
        end_periods = {period_range[1] for period_range in series_ranges}
        if len(start_periods) > 1:
            logger.warning(
                "PMI industry ID %s has inconsistent series start periods: %s",
                industry_id,
                sorted(start_periods),
            )
        if len(end_periods) > 1:
            logger.warning(
                "PMI industry ID %s has inconsistent series end periods: %s",
                industry_id,
                sorted(end_periods),
            )

    if all_periods:
        latest_period = max(all_periods)
        current_period = f"{api_date.year}{api_date.month:02d}"
        if latest_period > current_period:
            logger.warning(
                "PMI latest observed month %s is behind the execution month %s",
                latest_period,
                current_period,
            )

    return payload

# 比對完整 URL 的 scheme
def _matches_api_url(url: str) -> bool:
    
    parsed = urlparse(url)
    target = urlparse(API_URL)
    return (
        parsed.scheme == target.scheme
        and parsed.hostname == target.hostname
        and parsed.path == target.path
    )

#  使用 Playwright 爬取資料
def fetch_data(keep_browser_open: bool = False) -> dict:
    api_date = datetime.now()
    last_error = None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=not keep_browser_open)
                context = browser.new_context(
                    locale="zh-TW",
                    accept_downloads=False,
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/120.0.0.0 Safari/537.36"
                    ),
                )
                page = context.new_page()

                try:
                    with page.expect_response(
                        lambda response: (
                            _matches_api_url(response.url)
                            and response.request.method == "POST"
                        ),
                        timeout=TIMEOUT_MS,
                    ) as response_info:
                        page_response = page.goto(
                            PAGE_URL,
                            wait_until="domcontentloaded",
                            timeout=TIMEOUT_MS,
                        )
                        if page_response:
                            logger = logging.getLogger(__name__)
                            logger.info("Page Status: %s", page_response.status)
                            if page_response.status == 403:
                                raise RuntimeError("Site rejected browser access with HTTP 403")

                    response = response_info.value
                    logging.getLogger(__name__).info("API URL: %s", response.url)
                    logging.getLogger(__name__).info("API Status: %s", response.status)

                    if response.status in (403, 429):
                        raise RuntimeError(
                            f"API Request Failed: {response.status} for {response.url}"
                        )
                    if not response.ok:
                        raise RuntimeError(
                            f"API Request Failed: {response.status} for {response.url}"
                        )

                    payload = response.json()
                    payload = validation_data(payload, api_date)

                    if keep_browser_open:
                        input("Browser kept open for inspection. Press Enter to close...")

                    return payload
                finally:
                    context.close()
                    if keep_browser_open:
                        pass
                    browser.close()
        except (RuntimeError, ValueError):
            raise
        except PlaywrightTimeoutError as error:
            last_error = error
        except Exception as error:
            message = str(error)
            if any(token in message for token in ("net::", "ERR_", "ECONN", "timeout")):
                last_error = error
            else:
                raise

        if attempt < MAX_ATTEMPTS:
            logging.getLogger(__name__).warning(
                "PMI industry fetch attempt %s/%s failed: %s",
                attempt,
                MAX_ATTEMPTS,
                last_error,
            )

    raise last_error

#  取得完整 PMI 產業別資料
def run(output_dir: str = ".", keep_browser_open: bool = False) -> str:
    payload = fetch_data(keep_browser_open)
    date_tag = datetime.now().strftime("%Y%m%d")
    filename = f"{sanitize(TARGET_NAME)}_{date_tag}.json"
    destination = os.path.join(output_dir, filename)

    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output_dir,
            prefix=f".{filename}.",
            suffix=".tmp",
            delete=False,
        ) as output_file:
            temporary_path = output_file.name
            json.dump(payload, output_file, ensure_ascii=False, indent=2)
            output_file.write("\n")
        os.replace(temporary_path, destination)
        temporary_path = None
    finally:
        if temporary_path:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass
    print('downloaded', destination)
    logging.getLogger(__name__).info("saved %s", destination)
    return destination


if __name__ == "__main__":
    run(".", keep_browser_open=False)
