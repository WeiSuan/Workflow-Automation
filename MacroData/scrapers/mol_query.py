import logging
import re
from collections.abc import Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit

from playwright.sync_api import APIRequestContext


def published_query(request: APIRequestContext, url: str) -> tuple[str, int]:
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    table = query['funid2']
    metadata_query = urlencode({'sys': 212, 'x': 2100, 'funid': table})
    metadata_url = parts._replace(query=metadata_query).geturl()
    response = request.get(metadata_url, timeout=30_000)
    if not response.ok:
        raise RuntimeError(f'{table}: metadata request failed (HTTP {response.status})')
    metadata = response.json()
    maxym = metadata.get('maxym') if isinstance(metadata, dict) and metadata.get('funid') == table else None
    if type(maxym) is not int or not re.fullmatch(r'[1-9][0-9]{2}(?:0[1-9]|1[0-2])', str(maxym)):
        raise RuntimeError(f'{table}: invalid published month: {maxym!r}')
    if maxym < int(query['ymf']):
        raise RuntimeError(f'{table}: published month {maxym} precedes query start {query["ymf"]}')
    query['ymt'] = str(maxym)
    return parts._replace(query=urlencode(query, safe=',')).geturl(), maxym


def latest_valid_month(rows: Iterable[tuple[str, str]], published_month: int, indicator: str) -> int:
    latest = 0
    for period, value in rows:
        month = re.fullmatch(r'([1-9][0-9]{2})\s*年\s*(0?[1-9]|1[0-2])\s*月', period.strip())
        if month and re.fullmatch(r'(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?', value.strip()):
            latest = max(latest, int(month[1]) * 100 + int(month[2]))
    if not latest or latest > published_month:
        raise RuntimeError(f'{indicator}: no valid monthly result within published range ending {published_month}'
                           f' (latest result: {latest or "none"})')
    if latest < published_month:
        logging.getLogger(__name__).warning(
            '%s: latest month with a value is %s; table reports %s', indicator, latest, published_month
        )
    return latest
