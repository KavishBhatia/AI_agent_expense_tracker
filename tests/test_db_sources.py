# tests/test_db_sources.py
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import expense_tracker_agent.db as db_module
from expense_tracker_agent.db import (
    OFFLINE_SOURCES,
    count_expenses_by_source,
    delete_expense,
    fetch_expense,
    fetch_expenses_by_source,
    init_db,
    insert_expense,
    update_expense_source,
)


def _temp_db() -> Path:
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    f.close()
    os.unlink(f.name)
    return Path(f.name)


class SourceCase(unittest.TestCase):
    def setUp(self):
        self.tmp_db = _temp_db()
        patcher = patch.object(db_module, "DB_PATH", self.tmp_db)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: self.tmp_db.exists() and self.tmp_db.unlink())
        init_db()


class TestOfflineSources(unittest.TestCase):
    def test_offline_sources_are_the_two_fallback_values(self):
        self.assertEqual(set(OFFLINE_SOURCES), {"chat_offline", "chat_backup_ai"})


class TestFetchAndCountBySource(SourceCase):
    def setUp(self):
        super().setUp()
        self.a = insert_expense(1, "Groceries", "a", date="2026-06-02", source="chat_offline")
        self.b = insert_expense(2, "Groceries", "b", date="2026-06-01", source="chat_backup_ai")
        self.c = insert_expense(3, "Groceries", "c", date="2026-06-03", source="ai_chat")
        self.d = insert_expense(4, "Groceries", "d", date="2026-06-04", source="manual")

    def test_fetch_returns_only_matching_sources_oldest_first(self):
        rows = fetch_expenses_by_source(OFFLINE_SOURCES)
        self.assertEqual([r["id"] for r in rows], [self.b, self.a])

    def test_fetch_single_source(self):
        self.assertEqual([r["id"] for r in fetch_expenses_by_source(("ai_chat",))], [self.c])

    def test_count_matches_fetch(self):
        self.assertEqual(count_expenses_by_source(OFFLINE_SOURCES), 2)
        self.assertEqual(count_expenses_by_source(("manual",)), 1)
        self.assertEqual(count_expenses_by_source(("csv_import",)), 0)

    def test_empty_source_list_is_safe(self):
        self.assertEqual(fetch_expenses_by_source(()), [])
        self.assertEqual(count_expenses_by_source(()), 0)

    def test_soft_deleted_expenses_are_excluded(self):
        delete_expense(self.a)
        self.assertEqual([r["id"] for r in fetch_expenses_by_source(OFFLINE_SOURCES)], [self.b])
        self.assertEqual(count_expenses_by_source(OFFLINE_SOURCES), 1)

    def test_source_values_are_bound_not_interpolated(self):
        self.assertEqual(count_expenses_by_source(("x') OR ('1'='1",)), 0)


class TestUpdateExpenseSource(SourceCase):
    def test_updates_only_the_source_of_that_expense(self):
        eid = insert_expense(5, "Alcohol", "beer", merchant="Edeka", date="2026-06-01",
                             source="chat_offline")
        other = insert_expense(6, "Groceries", "x", date="2026-06-01", source="chat_offline")
        update_expense_source(eid, "ai_chat")
        row = fetch_expense(eid)
        self.assertEqual(row["source"], "ai_chat")
        self.assertEqual((row["amount"], row["category"], row["description"], row["merchant"]),
                         (5.0, "Alcohol", "beer", "Edeka"))
        self.assertEqual(fetch_expense(other)["source"], "chat_offline")

    def test_unknown_id_changes_nothing(self):
        update_expense_source(9999, "ai_chat")  # must not raise


if __name__ == "__main__":
    unittest.main()
