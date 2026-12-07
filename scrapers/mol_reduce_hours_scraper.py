from playwright.sync_api import sync_playwright
from datetime import datetime
import os
import logging
import re
import pandas as pd

if __package__:
    from .mol_query import latest_valid_month, published_query
else:
    from mol_query import latest_valid_month, published_query

URL = ('https://statdb.mol.gov.tw/statiscla/webMain.aspx?sys=100&funid=singleqryout'
       '&funid2=a01101&outmode=8&outkind=3&ymf=11307&fldspc=6,1'
       '&codspc0=&codspc1=&cycle=41&cmp0=1&cmp1=0&cmp2=0&compmode=0'
       '&title=%E5%85%B6%E4%BB%96%E4%B8%BB%E8%A6%81%E5%8B%9E%E5%8B%95%E6%8C%87%E6%A8%99')
OUTPUT_PREFIX = '勞雇雙方協商減少工時概況'


def extract_table(page):
    page.wait_for_selector('[role="columnheader"]', timeout=60000)
    headers = [text.strip() for text in page.locator('[role="columnheader"]').all_inner_texts()]
    if len(headers) != 2 or headers[0] != '統計期' or '月底實施人數' not in headers[1]:
        raise RuntimeError(f'unexpected reduced-hours headers: {headers!r}')
    headers[1] = re.sub(r'\s+', ' ', headers[1])

    periods = []
    for row in page.locator('[role="row"]').all():
        values = [text.strip() for text in row.locator('[role="gridcell"]').all_inner_texts()]
        if len(values) == 1 and '月' in values[0]:
            periods.append(values[0])

    value_grid = page.locator('[role="grid"]:has([role="gridcell"])').last
    values = []
    for row in value_grid.locator('[role="row"]').all():
        cells = [text.strip() for text in row.locator('[role="gridcell"]').all_inner_texts()]
        if len(cells) == 1:
            values.append(cells[0])

    monthly_values = values[-len(periods):] if periods else []
    if not periods or len(periods) != len(monthly_values):
        raise RuntimeError('reduced-hours result rows not found')

    title = page.locator('h1').inner_text().strip()
    period = page.locator('main').locator('text=/年至.*月/').first.inner_text().strip()
    unit = page.locator('main').locator('text=/單位：/').first.inner_text().strip()
    rows = [[period_value, value] for period_value, value in zip(periods, monthly_values)]
    return pd.DataFrame([[title], [f'{period} {unit}'], headers] + rows)


def run(output_dir='.', keep_browser_open=False):
    os.makedirs(output_dir, exist_ok=True)
    today = datetime.now().strftime('%Y%m%d')

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(locale="zh-TW", accept_downloads=True)
        page = context.new_page()
        url, published_month = published_query(context.request, URL)
        page.goto(url, wait_until='domcontentloaded')
        page.wait_for_load_state('networkidle')

        try:
            data = extract_table(page)
            latest = latest_valid_month(zip(data.iloc[3:, 0], data.iloc[3:, 1]), published_month, OUTPUT_PREFIX)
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
