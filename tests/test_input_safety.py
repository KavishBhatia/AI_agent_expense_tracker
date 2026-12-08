"""PR A: invalid input is refused at save time, duplicate checks ignore deleted rows,
and "Re-categorise all" can no longer wipe categories."""
import inspect
import math
import unittest
from unittest.mock import patch

import dash
import dash_bootstrap_components as dbc

from expense_tracker_agent import tools
from expense_tracker_agent.categoriser import ClassificationError
from expense_tracker_agent.db import (
    delete_expense,
    expense_exists,
    fetch_expenses,
    find_parent_expense,
    insert_expense,
    insert_expense_item,
    update_expense_source,
)
from pages import import_csv as import_page
from tests.test_pages_import_scan_add import BaseDbTest, _text, _walk


class TestInsertValidation(BaseDbTest):
    def test_bad_amounts_are_refused(self):
        for bad in (0, -5, -0.01, math.nan, math.inf, -math.inf, None, "abc"):
            with self.subTest(amount=bad):
                with self.assertRaises(ValueError):
                    insert_expense(bad, "Groceries", "x", "Lidl", "2026-12-01")
        self.assertEqual(fetch_expenses(), [])

    def test_bad_dates_are_refused(self):
        for bad in ("yesterday", "2026-13-45", "01.12.2026", "2026-12"):
            with self.subTest(date=bad):
                with self.assertRaises(ValueError):
                    insert_expense(5, "Groceries", "x", "Lidl", bad)

    def test_no_date_still_means_today(self):
        insert_expense(5, "Groceries", "x", "Lidl")
        self.assertEqual(len(fetch_expenses()), 1)

    def test_amount_is_rounded_to_cents(self):
        eid = insert_expense(12.345678, "Groceries", "x", "Lidl", "2026-12-01")
        self.assertEqual({r["id"]: r["amount"] for r in fetch_expenses()}[eid], 12.35)

    def test_sub_item_amount_is_validated(self):
        pid = insert_expense(5, "Groceries", "x", "Lidl", "2026-12-01")
        for bad in (-1, math.nan, math.inf):
            with self.assertRaises(ValueError):
                insert_expense_item(pid, bad, "beer", "Alcohol")
        insert_expense_item(pid, 0, "unpriced line", "Alcohol")   # receipt lines may lack a price


class TestReceiptSave(BaseDbTest):
    def test_a_receipt_without_a_positive_total_is_refused_with_a_message(self):
        from pages import scan_receipt as scan_page
        data = {"merchant": "Edeka", "date": "2026-06-10", "total": 0, "items": []}
        for total in (0, None, -3):
            result, recent, store = scan_page.save_receipt(1, {**data, "total": total}, None)
            self.assertEqual(result.color, "warning", total)
            self.assertIs(store, dash.no_update)
        self.assertEqual(fetch_expenses(), [])


class TestToolsReturnErrorsInsteadOfRaising(BaseDbTest):
    def test_add_expense(self):
        for kwargs in (dict(amount=-5), dict(amount=0), dict(amount=math.inf), dict(amount=math.nan),
                       dict(category="Bogus"), dict(date="yesterday")):
            with self.subTest(kwargs=kwargs):
                args = dict(amount=5, description="x", category="Groceries",
                            merchant="Lidl", date="2026-12-01")
                args.update(kwargs)
                out = tools.add_expense(**args)
                self.assertTrue(out.startswith("Error"), out)
        self.assertEqual(fetch_expenses(), [])

    def test_force_add_expense(self):
        self.assertTrue(tools.force_add_expense(-5, "x", "Groceries", "Lidl", "2026-12-01").startswith("Error"))
        self.assertTrue(tools.force_add_expense(5, "x", "Bogus", "Lidl", "2026-12-01").startswith("Error"))
        self.assertTrue(tools.force_add_expense(5, "x", "Groceries", "Lidl", "tomorrow").startswith("Error"))
        self.assertEqual(fetch_expenses(), [])

    def test_add_expense_item(self):
        pid = insert_expense(5, "Groceries", "x", "Lidl", "2026-12-01")
        self.assertTrue(tools.add_expense_item(pid, -1, "beer", "Alcohol").startswith("Error"))
        self.assertTrue(tools.add_expense_item(pid, 1, "beer", "Bogus").startswith("Error"))

    def test_valid_calls_still_work(self):
        self.assertTrue(tools.add_expense(4.8, "milk", "Groceries", "Edeka", "2026-12-01").startswith("Added"))
        self.assertTrue(tools.force_add_expense(4.8, "milk", "Groceries", "Edeka", "2026-12-01").startswith("Added"))

    def test_csv_import_row_reports_a_bad_row_instead_of_raising(self):
        out = tools.import_csv_row("2026-12-01", -3.0, "Lidl", "Groceries")
        self.assertTrue(out.startswith("Error"), out)
        self.assertEqual(fetch_expenses(), [])


class TestDuplicateChecks(BaseDbTest):
    def test_a_deleted_expense_is_not_a_duplicate(self):
        eid = insert_expense(5, "Groceries", "x", "Lidl", "2026-12-05")
        self.assertTrue(expense_exists("2026-12-05", "Lidl", 5.0))
        delete_expense(eid)
        self.assertFalse(expense_exists("2026-12-05", "Lidl", 5.0))
        self.assertTrue(tools.add_expense(5, "x", "Groceries", "Lidl", "2026-12-05").startswith("Added"))

    def test_a_deleted_expense_is_not_a_parent(self):
        eid = insert_expense(5, "Groceries", "x", "Lidl", "2026-12-05")
        self.assertEqual(find_parent_expense("Lidl", "2026-12-05"), eid)
        delete_expense(eid)
        self.assertIsNone(find_parent_expense("Lidl", "2026-12-05"))

    def test_missing_merchant_matches_missing_merchant(self):
        insert_expense(4, "Groceries", "x", None, "2026-12-05")
        self.assertTrue(expense_exists("2026-12-05", "", 4.0))
        self.assertTrue(expense_exists("2026-12-05", None, 4.0))
        self.assertFalse(expense_exists("2026-12-05", "", 4.5))
        self.assertFalse(expense_exists("2026-12-05", "Lidl", 4.0))

    def test_reimporting_rows_without_merchant_does_not_double_them(self):
        tools.import_csv_row("2026-12-05", 4.0, "", "Groceries")
        out = tools.import_csv_row("2026-12-05", 4.0, "", "Groceries")
        self.assertIn("Skipped", out)
        self.assertEqual(len(fetch_expenses()), 1)

    def test_amount_comparison_uses_cents(self):
        insert_expense(4.0, "Groceries", "x", "Lidl", "2026-12-05")
        self.assertTrue(expense_exists("2026-12-05", "Lidl", 4.001))


class TestRecategoriseAllIsSafe(BaseDbTest):
    def _seed(self):
        a = insert_expense(5, "Groceries", "x", "Edeka", "2026-06-01")
        b = insert_expense(7, "Pharmacy", "pills", "Cafe", "2026-06-02")
        return a, b

    def test_gemini_failure_changes_nothing(self):
        self._seed()
        before = {r["id"]: r["category"] for r in fetch_expenses()}
        with patch("expense_tracker_agent.categoriser.classify_expenses",
                   side_effect=ClassificationError("down")):
            out = import_page.recategorise_all(1)
        self.assertEqual({r["id"]: r["category"] for r in fetch_expenses()}, before)
        self.assertIn(out.color, ("warning", "danger"))
        self.assertIn("Nothing was changed", _text(out))

    def test_it_asks_for_strict_mode(self):
        self._seed()
        with patch("expense_tracker_agent.categoriser.classify_expenses",
                   return_value=["Groceries", "Groceries"]) as classify:
            import_page.recategorise_all(1)
        self.assertIs(classify.call_args.kwargs.get("strict"), True)

    def test_manually_reviewed_rows_are_skipped(self):
        a, b = self._seed()
        update_expense_source(b, "chat_reviewed")
        with patch("expense_tracker_agent.categoriser.classify_expenses",
                   return_value=["Travel"]) as classify:
            out = import_page.recategorise_all(1)
        cats = {r["id"]: r["category"] for r in fetch_expenses()}
        self.assertEqual(cats[a], "Travel")
        self.assertEqual(cats[b], "Pharmacy")
        self.assertEqual(len(classify.call_args.args[0]), 1)
        self.assertIn("1 expense", _text(out))
        self.assertIn("skipped", _text(out).lower())

    def test_only_reviewed_rows_means_nothing_to_do(self):
        a, b = self._seed()
        update_expense_source(a, "chat_reviewed")
        update_expense_source(b, "chat_reviewed")
        with patch("expense_tracker_agent.categoriser.classify_expenses") as classify:
            out = import_page.recategorise_all(1)
        classify.assert_not_called()
        self.assertEqual(out.color, "info")

    def test_the_button_only_opens_a_confirm_dialog(self):
        ids = {getattr(c, "id", None): c for c in _walk(import_page.layout)}
        self.assertIsInstance(ids["recategorise-confirm-modal"], dbc.Modal)
        for needed in ("recategorise-confirm-btn", "recategorise-cancel-btn", "recategorise-btn"):
            self.assertIn(needed, ids)

    def test_the_rewrite_is_triggered_by_the_confirm_button_not_the_first_click(self):
        src = inspect.getsource(import_page)
        marker = "def recategorise_all"
        head = src[:src.index(marker)]
        callback_block = head[head.rindex("@callback"):]
        self.assertIn('Input("recategorise-confirm-btn", "n_clicks")', callback_block)
        self.assertNotIn('Input("recategorise-btn"', callback_block)

    def test_modal_callback(self):
        f = import_page.toggle_recategorise_modal
        self.assertTrue(f(1, 0, 0, False))
        self.assertFalse(f(1, 0, 1, True))
        self.assertFalse(f(1, 1, 0, True))
        self.assertIs(f(0, 0, 0, False), dash.no_update)


if __name__ == "__main__":
    unittest.main()


class TestOfflineFallbackKeepsWorking(BaseDbTest):
    def test_an_invalid_selected_date_falls_back_to_today_and_still_saves(self):
        from expense_tracker_agent import fallback
        msg, saved = fallback.save_offline("4.80 Edeka milk", "2026-13-45")
        self.assertTrue(saved, msg)
        self.assertEqual(len(fetch_expenses()), 1)

    def test_an_amount_that_cannot_be_stored_is_reported_not_raised(self):
        from expense_tracker_agent import fallback
        msg, saved = fallback.save_offline("0 Edeka milk")
        self.assertFalse(saved)
        self.assertEqual(fetch_expenses(), [])
