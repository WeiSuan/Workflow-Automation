import unittest
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import APIRequestContext

from scrapers import mol_average_hours_scraper, mol_reduce_hours_scraper, mol_unemployment_scraper
from scrapers.mol_query import latest_valid_month, published_query


class PublishedQueryTests(unittest.TestCase):
    def test_uses_each_tables_published_month_without_changing_other_filters(self):
        for scraper, table, month in (
            (mol_unemployment_scraper, 'a02211', 11510),
            (mol_reduce_hours_scraper, 'a01101', 11511),
            (mol_average_hours_scraper, 'a04022', 11509),
        ):
            with self.subTest(table=table):
                request = Mock(spec=APIRequestContext)
                request.get.return_value.json.return_value = {'funid': table, 'maxym': month}
                url, upper_bound = published_query(request, scraper.URL)
                metadata_url = request.get.call_args.args[0]
                self.assertEqual(
                    parse_qs(urlsplit(metadata_url).query), {'sys': ['212'], 'x': ['2100'], 'funid': [table]}
                )
                query = parse_qs(urlsplit(url).query, keep_blank_values=True)
                self.assertEqual(query.pop('ymt'), [str(month)])
                self.assertEqual(query, parse_qs(urlsplit(scraper.URL).query, keep_blank_values=True))
                self.assertEqual(upper_bound, month)

    def test_rejects_mismatched_table_and_invalid_month(self):
        request = Mock(spec=APIRequestContext)
        for metadata in ({'funid': 'a04022', 'maxym': 11509}, {'funid': 'a01101', 'maxym': 11513}):
            with self.subTest(metadata=metadata):
                request.get.return_value.json.return_value = metadata
                with self.assertRaisesRegex(RuntimeError, 'invalid published month'):
                    published_query(request, mol_reduce_hours_scraper.URL)


class LatestValidMonthTests(unittest.TestCase):
    def test_warns_when_latest_month_is_missing_but_keeps_zero(self):
        rows = [('115年 9月', '2,621'), ('115年11月', '－'), ('115年10月', '0')]
        with self.assertLogs('scrapers.mol_query', level='WARNING') as logs:
            self.assertEqual(latest_valid_month(rows, 11511, 'reduced hours'), 11510)
        self.assertIn('11510; table reports 11511', logs.output[0])

    def test_rejects_no_valid_observation_or_month_beyond_published_range(self):
        for rows in ([('115年11月', '')], [('115年12月', '9.1')]):
            with self.subTest(rows=rows), self.assertRaisesRegex(RuntimeError, 'no valid monthly result'):
                latest_valid_month(rows, 11511, 'overtime')
