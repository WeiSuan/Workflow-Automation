from playwright.sync_api import sync_playwright
from datetime import datetime
import os
import logging
import pandas as pd

if __package__:
    from .mol_query import latest_valid_month, published_query
else:
    from mol_query import latest_valid_month, published_query

URL = ('https://statdb.mol.gov.tw/statiscla/webMain.aspx?sys=100&funid=singleqryout'
       '&funid2=a02211&outmode=8&outkind=3&ymf=11305&fldspc=6,1'
       '&codspc0=0,1&codspc1=0,1&cycle=41&cmp0=1&cmp1=0&cmp2=0&compmode=0'
       '&title=%E5%8B%9E%E5%8B%95%E5%8A%9B%E3%80%81%E5%B0%B1%E5%A4%B1%E6%A5%AD%E7%B8%BD%E8%A6%BD%EF%BC%8D'
       '%E6%8C%89%E6%80%A7%E5%88%A5%E5%8F%8A%E6%95%99%E8%82%B2%E7%A8%8B%E5%BA%A6%E5%88%86')
DEFAULT_WAIT = 60

OUTPUT_PREFIX = '失業率'

TABLE_HEADERS = ['統計期', '性別', '教育程度', '失業率']


def extract_table(page):
    """Extract the rendered result grid while keeping the legacy XLSX layout."""
    page.wait_for_selector('[role="columnheader"]', timeout=DEFAULT_WAIT * 1000)
    headers = [text.strip() for text in page.locator('[role="columnheader"]').all_inner_texts()]
    if headers != TABLE_HEADERS:
        raise RuntimeError(f'unexpected unemployment headers: {headers!r}')

    base_rows = []
    for row in page.locator('[role="row"]').all():
        values = [text.strip() for text in row.locator('[role="gridcell"]').all_inner_texts()]
        if len(values) == len(TABLE_HEADERS) - 1:
            base_rows.append(values)

    rate_grid = page.locator('[role="grid"]').nth(1)
    rates = []
    for row in rate_grid.locator('[role="row"]').all():
        values = [text.strip() for text in row.locator('[role="gridcell"]').all_inner_texts()]
        if len(values) == 1:
            rates.append(values[0])

    if not base_rows or len(base_rows) != len(rates):
        raise RuntimeError('unemployment result rows not found')
    rows = [base + [rate] for base, rate in zip(base_rows, rates) if base[1:] == ['總計', '總計']]
    if not rows:
        raise RuntimeError('unemployment totals for sex and education not found')

    title = page.locator('h1').inner_text().strip()
    period = page.locator('main').locator('text=/年至.*月/').first.inner_text().strip()
    unit = page.locator('main').locator('text=/單位：/').first.inner_text().strip()
    return pd.DataFrame([[title], [f'{period} {unit}'], TABLE_HEADERS] + rows)


def run(output_dir='.', keep_browser_open=False):
    os.makedirs(output_dir, exist_ok=True)
    today = datetime.now().strftime('%Y%m%d')

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(accept_downloads=True, locale='zh-TW')
        page = context.new_page()
        url, published_month = published_query(context.request, URL)
        page.goto(url, wait_until='domcontentloaded')
        page.wait_for_load_state('networkidle')

        try:
            data = extract_table(page)
            latest = latest_valid_month(zip(data.iloc[3:, 0], data.iloc[3:, 3]), published_month, OUTPUT_PREFIX)
            path = os.path.join(output_dir, f'{OUTPUT_PREFIX}_{today}.xlsx')
            data.to_excel(path, index=False, header=False)
            logging.getLogger(__name__).info('saved %s (%d data rows, latest %s)', path, len(data) - 3, latest)
        except Exception as e:
            logging.getLogger(__name__).exception('table extraction error')
            raise

        if not keep_browser_open:
            browser.close()


if __name__ == '__main__':
    run('.')
