"""PR B: the History CSV export is safe to open in a spreadsheet; the trip CSV import
does not double rows on a re-upload and refuses negative or absurd amounts."""
import unittest
from unittest.mock import patch

from expense_tracker_agent.csv_io import csv_safe
from expense_tracker_agent.trip_db import fetch_trip_expenses
from pages.history import export_csv
from expense_tracker_agent.trip_db import create_trip
from pages import trip_detail as td
from tests.test_pages_trips import BaseTripPageTest, _csv_contents, _text


class TestCsvSafe(unittest.TestCase):
    def test_text_that_a_spreadsheet_would_run_as_a_formula_gets_a_quote_prefix(self):
        for danger in ("=1+1", "+cmd|' /C calc'!A0", "-2+3", "@SUM(1)", "\tx", "\rx", "=HYPERLINK(\"http://x\")"):
            with self.subTest(value=danger):
                self.assertEqual(csv_safe(danger), "'" + danger)

    def test_ordinary_text_and_non_text_are_left_alone(self):
        for ok in ("Lidl", "Café", "", "5 = five", "a-b"):
            self.assertEqual(csv_safe(ok), ok)
        for ok in (12.5, -3.0, 0, None):
            self.assertEqual(csv_safe(ok), ok)


class TestExportIsSafe(unittest.TestCase):
    def export(self, rows):
        with patch("pages.history.fetch_expenses", return_value=rows):
            return export_csv(1, None, None)["content"]

    def row(self, **kw):
        base = {"date": "2026-06-01", "category": "Groceries", "amount": 10.0,
                "merchant": "Lidl", "description": "milk", "id": 1}
        base.update(kw)
        return base

    def test_formula_like_merchant_and_description_are_neutralised(self):
        content = self.export([self.row(merchant="@SUM(1)", description="=cmd|' /C calc'!A0")])
        self.assertIn("'@SUM(1)", content)
        self.assertIn("'=cmd", content)
        self.assertNotIn(",@SUM(1)", content)

    def test_a_negative_amount_stays_a_plain_number(self):
        content = self.export([self.row(amount=-5.0)])
        self.assertIn(",-5.0,", content)
        self.assertNotIn("'-5.0", content)

    def test_the_file_starts_with_a_bom_so_german_excel_reads_umlauts(self):
        content = self.export([self.row(merchant="Bäckerei")])
        self.assertTrue(content.startswith("﻿"))
        self.assertIn("Bäckerei", content)

    def test_a_missing_merchant_is_exported_as_empty(self):
        content = self.export([self.row(merchant=None, description=None)])
        self.assertIn("2026-06-01,,Groceries,10.0,", content)


class TestTripImportSafety(BaseTripPageTest):
    def setUp(self):
        super().setUp()
        self.tid = create_trip("Trip")
        self.search = f"?id={self.tid}"
        # never call Gemini
        self.classify_patcher = patch.object(
            td, "classify_expenses", side_effect=lambda items: ["Groceries"] * len(items))
        self.classify = self.classify_patcher.start()

    def tearDown(self):
        self.classify_patcher.stop()
        super().tearDown()

    def run_import(self, csv_text):
        return td.import_csv(_csv_contents(csv_text), "t.csv", self.tid, self.search)

    def test_uploading_the_same_file_twice_does_not_double_the_rows(self):
        text = "date,amount,name\n13/05/2026,4.50,Bakery\n14/05/2026,20,Hotel bar\n"
        self.run_import(text)
        fb, *_ = self.run_import(text)
        self.assertEqual(len(fetch_trip_expenses(self.tid)), 2)
        self.assertIn("Imported 0 expenses", _text(fb))
        self.assertIn("2 duplicates skipped", _text(fb))

    def test_identical_purchases_inside_one_file_are_both_kept(self):
        fb, *_ = self.run_import("date,amount,name\n13/05/2026,2.50,Cafe\n13/05/2026,2.50,Cafe\n")
        self.assertEqual(len(fetch_trip_expenses(self.tid)), 2)
        self.assertNotIn("duplicate", _text(fb))

    def test_negative_and_absurd_amounts_are_skipped_and_counted(self):
        fb, *_ = self.run_import(
            "date,amount,name\n13/05/2026,-5,Refund\n14/05/2026,1e30,Typo\n"
            "15/05/2026,2000000,Typo2\n16/05/2026,7,Good\n")
        self.assertEqual([r["merchant"] for r in fetch_trip_expenses(self.tid)], ["Good"])
        self.assertIn("Imported 1 expenses (3 rows skipped)", _text(fb))

    def test_rows_without_a_name_are_still_imported(self):
        self.run_import("date,amount\n13/05/2026,5\n")
        self.assertEqual(len(fetch_trip_expenses(self.tid)), 1)

    def test_the_alert_says_why_rows_were_skipped(self):
        fb, *_ = self.run_import(
            "date,amount,name\n13/05/2026,-5,Refund\n14/05/2026,0,Free\n15/05/2026,1e30,Typo\n"
            "16/05/2026,abc,Bad\n17/05/2026,7,Good\n")
        text = _text(fb)
        for reason in ("1 negative", "1 zero", "1 above", "1 unreadable"):
            self.assertIn(reason, text)

    def test_rows_without_a_merchant_are_not_doubled_by_a_second_upload(self):
        text = "date,amount\n13/05/2026,5\n14/05/2026,6\n"
        self.run_import(text)
        fb, *_ = self.run_import(text)
        self.assertEqual(len(fetch_trip_expenses(self.tid)), 2)
        self.assertIn("2 duplicates skipped", _text(fb))

    def test_identical_merchantless_purchases_inside_one_file_are_both_kept(self):
        self.run_import("date,amount\n13/05/2026,2.50\n13/05/2026,2.50\n")
        self.assertEqual(len(fetch_trip_expenses(self.tid)), 2)

    def test_manual_add_still_does_not_flag_a_merchantless_repeat(self):
        from expense_tracker_agent.trip_db import insert_trip_expense, trip_expense_exists
        insert_trip_expense(self.tid, 5.0, None, "Groceries", None, "2026-05-13")
        self.assertFalse(trip_expense_exists(self.tid, "2026-05-13", None, 5.0))
        self.assertTrue(trip_expense_exists(self.tid, "2026-05-13", None, 5.0, match_missing_merchant=True))

    def test_a_reupload_with_nothing_new_is_shown_as_info_not_success(self):
        text = "date,amount,name\n13/05/2026,4.50,Bakery\n"
        first, *_ = self.run_import(text)
        again, *_ = self.run_import(text)
        self.assertEqual(first.color, "success")
        self.assertEqual(again.color, "info")

    def test_the_import_cap_constant_sits_with_the_other_column_constants(self):
        import inspect
        src = inspect.getsource(td)
        self.assertLess(src.index("_KNOWN_COST_COLS"), src.index("MAX_IMPORT_AMOUNT"))

    def test_duplicates_are_found_whatever_the_letter_case_of_the_merchant(self):
        self.run_import("date,amount,name\n13/05/2026,12.30,Rewe\n")
        fb, *_ = self.run_import("date,amount,name\n13/05/2026,12.30,REWE\n")
        self.assertEqual(len(fetch_trip_expenses(self.tid)), 1)
        self.assertIn("1 duplicate skipped", _text(fb))

    def test_amounts_are_compared_at_cent_precision(self):
        from expense_tracker_agent.trip_db import insert_trip_expense
        insert_trip_expense(self.tid, 12.3000001, "Rewe", "Groceries", None, "2026-05-13")
        self.run_import("date,amount,name\n13/05/2026,12.30,Rewe\n")
        self.assertEqual(len(fetch_trip_expenses(self.tid)), 1)

    def test_a_reupload_sends_nothing_to_the_classifier(self):
        text = "date,amount,name\n13/05/2026,4.50,Bakery\n"
        self.run_import(text)
        self.classify.reset_mock()
        self.run_import(text)
        self.classify.assert_not_called()

    def test_only_new_rows_are_classified(self):
        self.run_import("date,amount,name\n13/05/2026,4.50,Bakery\n")
        self.classify.reset_mock()
        self.run_import("date,amount,name\n13/05/2026,4.50,Bakery\n14/05/2026,9,Museum\n")
        (items,), _ = self.classify.call_args
        self.assertEqual([i["merchant"] for i in items], ["Museum"])

    def test_a_file_with_more_than_two_decimals_is_still_recognised_on_a_reupload(self):
        text = "date,amount,name\n13/05/2026,12.345,Rewe\n"
        self.run_import(text)
        fb, *_ = self.run_import(text)
        self.assertEqual(len(fetch_trip_expenses(self.tid)), 1)
        self.assertIn("1 duplicate skipped", _text(fb))

    def test_one_existing_purchase_and_two_identical_rows_in_the_file_imports_the_second(self):
        self.run_import("date,amount,name\n13/05/2026,3.50,Coffee\n")
        fb, *_ = self.run_import("date,amount,name\n13/05/2026,3.50,Coffee\n13/05/2026,3.50,Coffee\n")
        self.assertEqual(len(fetch_trip_expenses(self.tid)), 2)
        self.assertIn("1 duplicate skipped", _text(fb))

    def test_two_existing_purchases_and_two_identical_rows_in_the_file_imports_nothing(self):
        text = "date,amount,name\n13/05/2026,3.50,Coffee\n13/05/2026,3.50,Coffee\n"
        self.run_import(text)
        fb, *_ = self.run_import(text)
        self.assertEqual(len(fetch_trip_expenses(self.tid)), 2)
        self.assertIn("2 duplicates skipped", _text(fb))

    def test_the_no_valid_rows_message_gives_the_reasons_and_the_right_hint(self):
        fb, *_ = self.run_import("date,amount,name\n13/05/2026,-5,Refund\n14/05/2026,-7,Refund2\n")
        text = _text(fb)
        self.assertIn("No valid rows", text)
        self.assertIn("2 negative", text)
        self.assertNotIn("contains numbers", text)

    def test_a_legacy_row_with_an_empty_merchant_counts_as_no_merchant(self):
        from expense_tracker_agent.trip_db import insert_trip_expense, trip_expense_exists
        insert_trip_expense(self.tid, 5.0, "", "Groceries", None, "2026-05-13")
        self.assertTrue(trip_expense_exists(self.tid, "2026-05-13", None, 5.0, match_missing_merchant=True))

    def test_rows_differing_only_in_merchant_case_share_one_count(self):
        self.run_import("date,amount,name\n13/05/2026,12.30,Rewe\n")
        fb, *_ = self.run_import("date,amount,name\n13/05/2026,12.30,Rewe\n13/05/2026,12.30,REWE\n")
        self.assertEqual(len(fetch_trip_expenses(self.tid)), 2)
        self.assertIn("1 duplicate skipped", _text(fb))


if __name__ == "__main__":
    unittest.main()
