from datetime import datetime
import json
import logging
import math
import os
import re
import tempfile
from typing import Any, NoReturn
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


PAGE_URL = "https://index.ndc.gov.tw/n/zh_tw/data/NMI/industry#/"
API_URL = "https://index.ndc.gov.tw/n/json/data/NMI/industry"
API_PATH = "/n/json/data/NMI/industry"
TARGET_NAME = "非製造業採購經理人指數NMI產業別"
TIMEOUT_MS = 60000
MAX_ATTEMPTS = 3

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
DATE_PATTERN = re.compile(r"[0-9]{6}")

# 清理檔名
def sanitize(value: str) -> str:
    return "".join(
        character
        for character in value
        if character.isalnum() or character in " _-."
    ).strip()

# 記錄log
def _warning_and_raise(logger: logging.Logger, message: str) -> NoReturn:
    logger.warning("%s", message)
    raise ValueError(message)

# 驗證API結果
def _matches_api_url(url: str) -> bool:
    parsed = urlparse(url)
    target = urlparse(API_URL)
    return (
        parsed.scheme == target.scheme
        and parsed.hostname == target.hostname
        and parsed.path == target.path
    )

# 驗證月份。
def _month_index(period: str) -> int:
    return int(period[:4]) * 12 + int(period[4:])

# 檢查缺少月份
def _missing_months(periods: list[str]) -> list[str]:
    missing: list[str] = []
    ordered = sorted(periods)
    for earlier, later in zip(ordered, ordered[1:]):
        for month_index in range(_month_index(earlier) + 1, _month_index(later)):
            year = (month_index - 1) // 12
            month = (month_index - 1) % 12 + 1
            missing.append(f"{year:04d}{month:02d}")
    return missing

# 驗證API回應結果
def validation_data(payload: object, api_date: datetime) -> dict[str, Any]:
    logger = logging.getLogger(__name__)
    if not isinstance(payload, dict):
        _warning_and_raise(logger, "NMI industry API payload is not a dictionary")

    line = payload.get("line")
    line2 = payload.get("line2")
    if not isinstance(line, dict) or not line:
        _warning_and_raise(
            logger, "NMI industry API payload has no non-empty line dictionary"
        )
    if not isinstance(line2, list) or not line2:
        _warning_and_raise(
            logger, "NMI industry API payload has no non-empty line2 list"
        )

    indicator_ids: set[int] = set()
    observed_indicators: list[tuple[str, str]] = []
    for indicator_index, indicator in enumerate(line2):
        context = f"NMI indicator index {indicator_index}"
        if not isinstance(indicator, dict):
            _warning_and_raise(logger, f"{context} is not a dictionary")
        for field in ("name", "unit", "code"):
            value = indicator.get(field)
            if not isinstance(value, str) or not value.strip():
                _warning_and_raise(logger, f"{context} has invalid {field}")

        indicator_id = indicator.get("id")
        if isinstance(indicator_id, bool) or not isinstance(indicator_id, int):
            _warning_and_raise(logger, f"{context} has invalid integer id")
        if indicator_id in indicator_ids:
            _warning_and_raise(logger, f"{context} has duplicate id {indicator_id}")
        indicator_ids.add(indicator_id)
        observed_indicators.append((indicator["name"], indicator["code"]))

    normalized_observed_indicators = tuple(
        (re.sub(r"\s+", "", name), code) for name, code in observed_indicators
    )
    normalized_expected_indicators = tuple(
        (re.sub(r"\s+", "", name), code) for name, code in EXPECTED_INDICATORS
    )
    if normalized_observed_indicators != normalized_expected_indicators:
        logger.warning(
            "NMI indicator collection differs from the known sample: "
            "observed=%s, expected=%s",
            tuple(observed_indicators),
            EXPECTED_INDICATORS,
        )

    observed_industries: dict[str, tuple[str, str]] = {}
    all_periods: set[str] = set()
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

        industry_value_id = industry.get("id")
        if isinstance(industry_value_id, bool) or not isinstance(
            industry_value_id, int
        ):
            _warning_and_raise(logger, f"{context} has invalid integer id")
        if str(industry_value_id) != industry_id:
            _warning_and_raise(
                logger,
                f"{context} key does not match industry id {industry_value_id}",
            )

        observed_industries[industry_id] = (
            industry["name"],
            industry["code"],
        )
        data = industry.get("data")
        if not isinstance(data, list) or not data:
            _warning_and_raise(logger, f"{context} has no non-empty data list")
        if len(data) != len(line2):
            _warning_and_raise(
                logger,
                f"{context} data length {len(data)} does not match "
                f"line2 length {len(line2)}",
            )

        series_ranges: list[tuple[str, str]] = []
        for indicator_index, series in enumerate(data):
            indicator = line2[indicator_index]
            series_context = (
                f"{context}, indicator index {indicator_index} "
                f"({indicator['name']!r}/{indicator['code']})"
            )
            if not isinstance(series, list) or not series:
                _warning_and_raise(
                    logger, f"{series_context} has no non-empty time series"
                )

            periods: list[str] = []
            seen_periods: set[str] = set()
            for point_index, point in enumerate(series):
                point_context = f"{series_context}, point {point_index}"
                if not isinstance(point, dict):
                    _warning_and_raise(logger, f"{point_context} is not a dictionary")
                if not all(field in point for field in ("id", "x", "y")):
                    _warning_and_raise(
                        logger, f"{point_context} missing id, x, or y"
                    )

                point_id = point["id"]
                if isinstance(point_id, bool) or not isinstance(point_id, int):
                    _warning_and_raise(
                        logger, f"{point_context} has invalid integer id"
                    )

                period = point["x"]
                if (
                    not isinstance(period, str)
                    or DATE_PATTERN.fullmatch(period) is None
                ):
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
                        f"{point_context} period {period} is later than "
                        f"{api_date.year}{api_date.month:02d}",
                    )
                if period in seen_periods:
                    _warning_and_raise(
                        logger, f"{series_context} has duplicate period {period}"
                    )
                seen_periods.add(period)
                periods.append(period)
                all_periods.add(period)

                value = point["y"]
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                ):
                    _warning_and_raise(
                        logger, f"{point_context} has invalid finite numeric y"
                    )
                if not 0 <= value <= 100:
                    logger.warning(
                        "%s contains an observed value outside the 0 to 100 range",
                        point_context,
                    )

            missing_periods = _missing_months(periods)
            if missing_periods:
                logger.warning(
                    "%s has non-contiguous months; missing=%s",
                    series_context,
                    missing_periods,
                )
            ordered_periods = sorted(periods)
            series_ranges.append((ordered_periods[0], ordered_periods[-1]))

        start_periods = {period_range[0] for period_range in series_ranges}
        end_periods = {period_range[1] for period_range in series_ranges}
        if len(start_periods) > 1:
            logger.warning(
                "%s has inconsistent series start periods: %s",
                context,
                sorted(start_periods),
            )
        if len(end_periods) > 1:
            logger.warning(
                "%s has inconsistent series end periods: %s",
                context,
                sorted(end_periods),
            )

    if observed_industries != EXPECTED_INDUSTRIES:
        logger.warning(
            "NMI industry collection differs from the known sample: "
            "observed=%s, expected=%s",
            observed_industries,
            EXPECTED_INDUSTRIES,
        )

    if all_periods:
        latest_period = max(all_periods)
        current_period = f"{api_date.year}{api_date.month:02d}"
        if latest_period > current_period:
            logger.warning(
                "NMI latest observed month %s is behind the execution month %s",
                latest_period,
                current_period,
            )

    return payload

# 使用 Playwright 爬取資料
def fetch_data(keep_browser_open: bool = False) -> dict[str, Any]:
    api_date = datetime.now()
    last_error: PlaywrightError | None = None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=not keep_browser_open)
                context = None
                try:
                    context = browser.new_context(
                        locale="zh-TW",
                        user_agent=(
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/120.0.0.0 Safari/537.36"
                        ),
                    )
                    page = context.new_page()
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
                        if page_response is not None:
                            logging.getLogger(__name__).info(
                                "NMI page status: %s", page_response.status
                            )
                            if not page_response.ok:
                                raise RuntimeError(
                                    "NMI page request failed with HTTP "
                                    f"{page_response.status}: {PAGE_URL}"
                                )

                    response = response_info.value
                    logger = logging.getLogger(__name__)
                    logger.info("NMI API URL: %s", response.url)
                    logger.info("NMI API status: %s", response.status)
                    if not response.ok:
                        raise RuntimeError(
                            f"NMI API request failed with HTTP {response.status}: "
                            f"{response.url}"
                        )

                    payload = response.json()
                    payload = validation_data(payload, api_date)
                    if keep_browser_open:
                        input(
                            "Browser kept open for inspection. "
                            "Press Enter to close..."
                        )
                    return payload
                finally:
                    if context is not None:
                        context.close()
                    browser.close()
        except (RuntimeError, ValueError):
            raise
        except PlaywrightTimeoutError as error:
            last_error = error
        except PlaywrightError as error:
            message = str(error).lower()
            if any(
                token in message
                for token in ("net::", "err_", "econn", "timeout", "connection")
            ):
                last_error = error
            else:
                raise

        if attempt < MAX_ATTEMPTS:
            logging.getLogger(__name__).warning(
                "NMI industry fetch attempt %s/%s failed: %s",
                attempt,
                MAX_ATTEMPTS,
                last_error,
            )

    if last_error is None:
        raise RuntimeError("NMI data fetch failed without a captured exception")
    raise last_error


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
        print('downloaded', destination)
    finally:
        if temporary_path is not None:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass
    logging.getLogger(__name__).info("saved %s", destination)
    return destination


if __name__ == "__main__":
    run(".", keep_browser_open=False)
