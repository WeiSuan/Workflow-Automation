from playwright.sync_api import sync_playwright
from datetime import datetime
import os
import logging
import pandas as pd

URL = ('https://statdb.mol.gov.tw/statiscla/webMain.aspx?sys=100&funid=singleqryout'
       '&funid2=a04022&outmode=8&outkind=3&ymf=11305&ymt=11505&fldspc=2,1'
       '&codspc0=0,1&codspc1=&cycle=41&cmp0=1&cmp1=0&cmp2=0&compmode=0'
       '&title=%E5%8F%97%E5%83%B1%E5%93%A1%E5%B7%A5%E6%AF%8F%E4%BA%BA%E6%AF%8F%E6%9C%88%E5%B9%B3%E5%9D%87%E5%B7%A5%E6%99%82%EF%BC%8D'
       '%E6%8C%89%E8%A1%8C%E6%A5%AD%E5%88%86%EF%BC%88%E7%AC%AC%E5%8D%81%E4%B8%80%E6%AC%A1%E4%BF%AE%E8%A8%82%EF%BC%89')
OUTPUT_PREFIX = '僱員工每人每月平均工時'


def extract_table(page):
    page.wait_for_selector('[role="columnheader"]', timeout=60000)
    headers = [text.strip() for text in page.locator('[role="columnheader"]').all_inner_texts()]
    expected_headers = ['統計期', '行業', '加班工時']
    if headers != expected_headers:
        raise RuntimeError(f'unexpected average-hours headers: {headers!r}')

    base_rows = []
    for row in page.locator('[role="row"]').all():
        values = [text.strip() for text in row.locator('[role="gridcell"]').all_inner_texts()]
        if len(values) == 2:
            base_rows.append(values)

    value_rows = []
    for row in page.locator('[role="grid"]:has([role="gridcell"])').last.locator('[role="row"]').all():
        values = [text.strip() for text in row.locator('[role="gridcell"]').all_inner_texts()]
        if len(values) == 1:
            value_rows.append(values[0])

    if not base_rows or len(base_rows) != len(value_rows):
        raise RuntimeError('average-hours result rows not found')

    rows = [base + [value] for base, value in zip(base_rows, value_rows)]
    title = page.locator('h1').inner_text().strip()
    period = page.locator('main').locator('text=/年至.*月/').first.inner_text().strip()
    unit = page.locator('main').locator('text=/單位：/').first.inner_text().strip()
    return pd.DataFrame([[title], [f'{period} {unit}'], expected_headers] + rows)


def run(output_dir='.', keep_browser_open=False):
    os.makedirs(output_dir, exist_ok=True)
    today = datetime.now().strftime('%Y%m%d')

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(accept_downloads=True, locale="zh-TW")
        page = context.new_page()
        page.goto(URL, wait_until='domcontentloaded')
        page.wait_for_load_state('networkidle')

        try:
            data = extract_table(page)
            path = os.path.join(output_dir, f'{OUTPUT_PREFIX}_{today}.xlsx')
            data.to_excel(path, index=False, header=False)
            logging.getLogger(__name__).info('saved %s (%d data rows)', path, len(data) - 3)
        except Exception as e:
            logging.getLogger(__name__).exception('table extraction error')
            raise

        if not keep_browser_open:
            browser.close()


if __name__ == '__main__':
    run('.')
