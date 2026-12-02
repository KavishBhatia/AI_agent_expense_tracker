# tests/test_history_recurring.py
"""History marks expenses that came from a recurring item and can filter on them."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dash_bootstrap_components as dbc

import expense_tracker_agent.db as db_module
from expense_tracker_agent.db import init_db, insert_expense
from pages import history


def _temp_db() -> Path:
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    f.close()
    os.unlink(f.name)
    return Path(f.name)


def _text(node) -> str:
    if node is None:
        return ""
    if isinstance(node, (str, int, float)):
        return str(node)
    if isinstance(node, (list, tuple)):
        return " ".join(_text(n) for n in node)
    return _text(getattr(node, "children", None))


def _find(node, predicate, found=None):
    found = [] if found is None else found
    if isinstance(node, (list, tuple)):
        for n in node:
            _find(n, predicate, found)
    elif node is not None and not isinstance(node, (str, int, float)):
        if predicate(node):
            found.append(node)
        _find(getattr(node, "children", None), predicate, found)
    return found


def _row(description, source="ai_chat", category="Housing & Utilities", merchant="X", date="2026-06-10"):
    return {"id": 1, "date": date, "category": category, "amount": 10.0, "merchant": merchant,
            "description": description, "source": source}


class TestFilterRows(unittest.TestCase):
    ROWS = [
        _row("Rent", source="recurring", date="2026-06-01"),
        _row("Repairs", source="manual", date="2026-06-05"),
        _row("Groceries", source="ai_chat", category="Groceries", date="2026-06-10"),
        _row("Gym", source="recurring", category="Health & Fitness", date="2026-06-03"),
    ]

    def names(self, **kwargs):
        args = dict(category=None, keyword=None, kind="all")
        args.update(kwargs)
        return [r["description"] for r in history.filter_rows(self.ROWS, **args)]

    def test_all_returns_everything_newest_first(self):
        self.assertEqual(self.names(), ["Groceries", "Repairs", "Gym", "Rent"])

    def test_only_recurring(self):
        self.assertEqual(self.names(kind="recurring"), ["Gym", "Rent"])

    def test_hide_recurring_keeps_every_other_source(self):
        self.assertEqual(self.names(kind="one-off"), ["Groceries", "Repairs"])

    def test_unknown_kind_is_treated_as_all(self):
        self.assertEqual(self.names(kind="whatever"), self.names())
        self.assertEqual(self.names(kind=None), self.names())

    def test_combines_with_category_and_keyword(self):
        self.assertEqual(self.names(category="Housing & Utilities", kind="recurring"), ["Rent"])
        self.assertEqual(self.names(category="Housing & Utilities", kind="one-off"), ["Repairs"])
        self.assertEqual(self.names(keyword="rent", kind="one-off"), [])  # "Rent" is recurring
        self.assertEqual(self.names(keyword="gym", kind="recurring"), ["Gym"])

    def test_keyword_matches_merchant_case_insensitively(self):
        rows = [_row("a", merchant="Landlord"), _row("b", merchant="Other")]
        self.assertEqual([r["description"] for r in
                          history.filter_rows(rows, None, "LAND", "all")], ["a"])

    def test_rows_without_a_source_count_as_not_recurring(self):
        row = {"id": 1, "date": "2026-06-01", "category": "Groceries", "amount": 1.0,
               "merchant": None, "description": "old row"}
        self.assertEqual(len(history.filter_rows([row], None, None, "one-off")), 1)
        self.assertEqual(len(history.filter_rows([row], None, None, "recurring")), 0)

    def test_does_not_modify_the_input_list(self):
        rows = list(self.ROWS)
        history.filter_rows(rows, None, None, "all")
        self.assertEqual(rows, list(self.ROWS))


class DbCase(unittest.TestCase):
    def setUp(self):
        self.tmp_db = _temp_db()
        patcher = patch.object(db_module, "DB_PATH", self.tmp_db)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: self.tmp_db.exists() and self.tmp_db.unlink())
        init_db()
        insert_expense(800.0, "Housing & Utilities", "Rent", merchant="Landlord",
                       date="2026-06-01", source="recurring")
        insert_expense(50.0, "Housing & Utilities", "Repairs", merchant="Handyman",
                       date="2026-06-05", source="ai_chat")


class TestTable(DbCase):
    def table(self, kind="all", category="Housing & Utilities", keyword=None):
        count, table, *_ = history.update_table(category, keyword, None, None, None, 1, kind)
        return count, table

    def test_recurring_rows_get_a_badge_and_one_off_rows_do_not(self):
        _, table = self.table()
        badges = _find(table, lambda n: isinstance(n, dbc.Badge))
        self.assertEqual([_text(b) for b in badges], ["recurring"])
        rows = _find(table, lambda n: type(n).__name__ == "Tr")
        by_text = {("Rent" in _text(r)): r for r in rows[1:]}
        self.assertTrue(_find(by_text[True], lambda n: isinstance(n, dbc.Badge)))
        self.assertFalse(_find(by_text[False], lambda n: isinstance(n, dbc.Badge)))

    def test_description_text_is_kept_next_to_the_badge(self):
        text = _text(self.table()[1])
        self.assertIn("Rent", text)
        self.assertIn("Repairs", text)

    def test_default_shows_both(self):
        count, table = self.table()
        self.assertEqual(count, "2 transactions found")

    def test_only_recurring(self):
        count, table = self.table(kind="recurring")
        self.assertEqual(count, "1 transaction found")
        self.assertIn("Rent", _text(table))
        self.assertNotIn("Repairs", _text(table))

    def test_hide_recurring(self):
        count, table = self.table(kind="one-off")
        self.assertEqual(count, "1 transaction found")
        self.assertIn("Repairs", _text(table))
        self.assertNotIn("Rent", _text(table))
        self.assertEqual(_find(table, lambda n: isinstance(n, dbc.Badge)), [])

    def test_no_match_shows_the_empty_message(self):
        count, table = self.table(kind="recurring", keyword="nothing like this")
        self.assertEqual(count, "0 transactions found")
        self.assertIn("No transactions match", _text(table))

    def test_kind_defaults_to_all_for_existing_callers(self):
        count, _, *_ = history.update_table("Housing & Utilities", None, None, None, None, 1)
        self.assertEqual(count, "2 transactions found")


class TestExport(DbCase):
    def export(self, kind="all"):
        return history.export_csv(1, "Housing & Utilities", None, kind)["content"]

    def test_export_follows_the_filter(self):
        self.assertIn("Rent", self.export("recurring"))
        self.assertNotIn("Repairs", self.export("recurring"))
        self.assertIn("Repairs", self.export("one-off"))
        self.assertNotIn("Rent", self.export("one-off"))
        both = self.export("all")
        self.assertIn("Rent", both)
        self.assertIn("Repairs", both)

    def test_kind_defaults_to_all(self):
        content = history.export_csv(1, "Housing & Utilities", None)["content"]
        self.assertIn("Rent", content)
        self.assertIn("Repairs", content)


class TestWiring(unittest.TestCase):
    def test_layout_has_the_filter_with_all_selected(self):
        (select,) = _find(history.layout, lambda n: getattr(n, "id", None) == "history-filter-kind")
        self.assertEqual(select.value, "all")
        self.assertEqual([o["value"] for o in select.options], ["all", "recurring", "one-off"])

    def test_changing_the_filter_resets_to_the_first_page(self):
        self.assertEqual(history.reset_page_on_filter_change("Groceries", "x", "recurring"), 1)

    def test_page_reset_still_works_for_existing_callers(self):
        self.assertEqual(history.reset_page_on_filter_change("Groceries", "x"), 1)


if __name__ == "__main__":
    unittest.main()
