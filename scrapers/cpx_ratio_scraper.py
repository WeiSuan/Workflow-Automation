from datetime import date, datetime
import json
import logging
import os
import re
import ssl
from urllib.request import Request, urlopen


API_URL = "https://cpx.cbc.gov.tw/api/DataAPI/Get?FileName=EH45M01"
TARGET_NAME = "中央銀行五大銀行新承做放款金額與利率依期間"


def sanitize(value: str) -> str:
    return "".join(
        character
        for character in value
        if character.isalnum() or character in " _-."
    ).strip()


def validation_data(payload: object, api_date: date) -> dict:
    logger = logging.getLogger(__name__)

    if not isinstance(payload, dict) or not {"meta", "data"}.issubset(payload):
        logger.warning("CPX Ratio API response is missing the expected meta/data fields")
        raise ValueError("The Central Bank API response is missing the expected meta/data fields.")

    data = payload["data"]
    if not isinstance(data, dict) or not data:
        logger.warning("CPX Ratio API response contains empty or invalid data")
        raise ValueError("The Central Bank API response contains empty or invalid data.")

    data_sets = data.get("dataSets")
    if not isinstance(data_sets, list) or not data_sets:
        logger.warning("CPX Ratio API response contains no dataSets")
        raise ValueError("The Central Bank API response contains no dataSets.")

    for row_number, row in enumerate(data_sets, start=1):
        if not isinstance(row, (list, tuple)) or not row:
            logger.warning("CPX Ratio API data row %s is empty or invalid", row_number)
            raise ValueError(f"Data row {row_number} is empty or invalid.")

        period = row[0]
        if not isinstance(period, str) or re.fullmatch(r"\d{4}M\d{2}", period) is None:
            logger.warning("CPX Ratio API data row %s has an invalid period: %r", row_number, period)
            raise ValueError(f"Data row {row_number} has an invalid period: {period!r}.")

        year = int(period[:4])
        month = int(period[-2:])
        if year < 1 or not 1 <= month <= 12:
            logger.warning("CPX Ratio API data row %s has an invalid calendar period: %s", row_number, period)
            raise ValueError(f"Data row {row_number} has an invalid year or month: {period}.")

        if (year, month) > (api_date.year, api_date.month):
            logger.warning("CPX Ratio API data row %s is later than the API request date: %s", row_number, period)
            raise ValueError(f"Data row {row_number} is later than the API request date: {period}.")

    return payload


def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
    return ctx


def fetch_data() -> dict:
    api_date = datetime.now().date()
    request = Request(
        API_URL,
        headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0"},
    )
    with urlopen(request, timeout=30, context=_ssl_context()) as response:
        payload = json.loads(response.read().decode("utf-8-sig"))

    return validation_data(payload, api_date)

def run(output_dir: str = ".", keep_browser_open: bool = False) -> str:
    """Fetch the dataset and save it under output_dir; browser flag is accepted for runner compatibility."""
    del keep_browser_open

    payload = fetch_data()
    date_tag = datetime.now().strftime("%Y%m%d")
    filename = f"{sanitize(TARGET_NAME)}_{date_tag}.json"
    destination = os.path.join(output_dir, filename)

    with open(destination, "w", encoding="utf-8") as output_file:
        json.dump(payload, output_file, ensure_ascii=False, indent=2)
        output_file.write("\n")
    print('downloaded', destination)

    logging.getLogger(__name__).info("saved %s", destination)
    return destination


if __name__ == "__main__":
    run(".", keep_browser_open=False)