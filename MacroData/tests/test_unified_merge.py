from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import openpyxl
import pandas as pd

import unified_merge as um


class UnifiedMergeTests(unittest.TestCase):
    def test_config_has_unique_enabled_indicators(self):
        history_start, indicators = um.load_indicator_config()
        self.assertEqual(history_start, "2025-01")
        self.assertEqual(len(indicators), 28)
        keys = [um.indicator_key(item) for item in indicators]
        self.assertEqual(len(keys), len(set(keys)))

    def test_parsers_handle_commas_missing_and_month_formats(self):
        self.assertEqual(um.parse_numeric_value("2,390.88"), 2390.88)
        self.assertEqual(um.parse_numeric_value("2,806"), 2806.0)
        self.assertEqual(um.parse_numeric_value(0), 0.0)
        self.assertIsNone(um.parse_numeric_value("－"))
        self.assertIsNone(um.parse_numeric_value(""))

        self.assertEqual(um.parse_month_label("2501"), "2025-01")
        self.assertEqual(um.parse_month_label(2611), "2026-11")
        self.assertEqual(um.parse_month_label("2026-09"), "2026-09")
        self.assertEqual(um.parse_month_label("202610"), "2026-10")
        self.assertEqual(um.shift_month("2026-01", -1), "2025-12")
        self.assertEqual(um.shift_month("2026-10", -12), "2025-10")

    def test_legacy_migration_backfill_and_roundtrip_multisheet(self):
        with TemporaryDirectory(prefix="macro-merge-test-") as tmp:
            root = Path(tmp)
            # 1. Create a legacy previous workbook (with repeated header row & sparse indicator)
            prev_dir = root / "20261209"
            prev_dir.mkdir(parents=True)
            prev_wb = prev_dir / "總經資料更新_20261209.xlsx"
            legacy_rows = [
                ["SCC", "外銷訂單(USD/M)", "總計", "100,000", 110000],
                [None, None, "電子業", 80000, 90000],
                ["公司別", "指標項目", "指標類型", "2501", "2610"],
                ["SCC", "失業率", None, 3.30, 3.35],
            ]
            pd.DataFrame(
                legacy_rows, columns=["公司別", "指標項目", "指標類型", "2501", "2610"]
            ).to_excel(prev_wb, index=False)

            # 2. Create current result folder with updated existing + brand new indicator
            curr_res = root / "20261210" / "result"
            curr_res.mkdir(parents=True)
            pd.DataFrame({
                "日期": ["2026-10", "2026-11"],
                "外銷訂單_合計": ["110,000", "120,000"],
                "外銷訂單_電子業": [90500, 95000],
            }).to_excel(curr_res / "外銷訂單_20261210(修正).xlsx", index=False)
            pd.DataFrame({
                "日期": ["2025-01", "2025-10", "2026-10"],
                "購屋貸款_利率": [2.1, 2.2, 2.312],
            }).to_excel(
                curr_res / "中央銀行五大銀行新承做放款金額與利率依期間_20261210(修正).xlsx",
                index=False,
            )

            out_path = root / "20261210" / "總經資料更新_20261210.xlsx"
            _, months, status = um.build_macro_workbook(
                base_dir=root,
                date_tag="20261210",
                result_dir=curr_res,
                previous_workbook=prev_wb,
                output_path=out_path,
            )

            # Chronological oldest -> newest
            self.assertEqual(months, ["2025-01", "2025-10", "2026-10", "2026-11"])
            self.assertEqual(status[("外銷訂單", "總計")], "新月份")
            self.assertEqual(status[("五大銀行承做購屋貸款利率", "")], "新指標")
            self.assertEqual(status[("失業率", "")], "無變動")

            wb = openpyxl.load_workbook(out_path)
            self.assertEqual(
                wb.sheetnames,
                [um.SHEET_DASHBOARD, um.SHEET_WIDE, um.SHEET_LONG, um.SHEET_METADATA],
            )
            wide_df = pd.read_excel(out_path, sheet_name=um.SHEET_WIDE)
            # Legacy 2025-01 preserved even though current result only had 2026-10/11
            row_order = wide_df[(wide_df["指標項目"] == "外銷訂單") & (wide_df["細項"] == "總計")].iloc[0]
            self.assertEqual(row_order["2025-01"], 100000.0)
            self.assertEqual(row_order["2026-11"], 120000.0)
            # New indicator backfilled to 2025-01
            row_loan = wide_df[wide_df["指標項目"] == "五大銀行承做購屋貸款利率"].iloc[0]
            self.assertEqual(row_loan["2025-01"], 2.1)
            self.assertAlmostEqual(row_loan["2026-10"], 2.312)

            # 3. Round-trip: next day reads new multi-sheet workbook cleanly
            next_out = root / "20261211" / "總經資料更新_20261211.xlsx"
            _, months_next, status_next = um.build_macro_workbook(
                base_dir=root,
                date_tag="20261211",
                result_dir=curr_res,
                previous_workbook=out_path,
                output_path=next_out,
            )
            self.assertEqual(months_next, months)
            self.assertEqual(status_next[("外銷訂單", "總計")], "無變動")
            self.assertEqual(status_next[("五大銀行承做購屋貸款利率", "")], "無變動")


if __name__ == "__main__":
    unittest.main()
