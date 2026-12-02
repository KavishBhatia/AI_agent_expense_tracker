# tests/test_trip_soft_delete.py
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import expense_tracker_agent.trip_db as trip_db_module
from expense_tracker_agent.trip_db import (
    create_trip,
    delete_trip,
    delete_trip_expense,
    fetch_trip,
    fetch_trip_expense,
    fetch_trip_expenses,
    fetch_trips,
    init_trip_db,
    insert_trip_expense,
    restore_trip,
    restore_trip_expense,
    trip_expense_exists,
    update_trip_expense,
)


def _temp_db() -> Path:
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    f.close()
    os.unlink(f.name)
    return Path(f.name)


class TripCase(unittest.TestCase):
    def setUp(self):
        self.tmp_db = _temp_db()
        patcher = patch.object(trip_db_module, "TRIP_DB_PATH", self.tmp_db)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: self.tmp_db.exists() and self.tmp_db.unlink())
        init_trip_db()
        self.trip = create_trip("Rome")
        self.a = insert_trip_expense(self.trip, 10.0, "Cafe", "Food & Dining", None, "2026-05-01")
        self.b = insert_trip_expense(self.trip, 20.0, "Museum", "Entertainment", None, "2026-05-02")

    def raw(self, sql, *params):
        with sqlite3.connect(self.tmp_db) as conn:
            return conn.execute(sql, params).fetchall()


class TestSoftDeleteExpense(TripCase):
    def test_deleted_expense_disappears_from_every_read(self):
        delete_trip_expense(self.a)
        self.assertEqual([e["id"] for e in fetch_trip_expenses(self.trip)], [self.b])
        self.assertIsNone(fetch_trip_expense(self.a))
        trip = fetch_trip(self.trip)
        self.assertEqual((trip["total"], trip["count"]), (20.0, 1))
        listed = fetch_trips()[0]
        self.assertEqual((listed["total"], listed["count"]), (20.0, 1))
        self.assertEqual((listed["start_date"], listed["end_date"]), ("2026-05-02", "2026-05-02"))

    def test_the_row_is_kept_not_removed(self):
        delete_trip_expense(self.a)
        self.assertEqual(self.raw("SELECT deleted FROM trip_expenses WHERE id=?", self.a), [(1,)])

    def test_restore_brings_it_back_unchanged(self):
        delete_trip_expense(self.a)
        restore_trip_expense(self.a)
        row = fetch_trip_expense(self.a)
        self.assertEqual((row["amount"], row["merchant"], row["date"]), (10.0, "Cafe", "2026-05-01"))
        self.assertEqual(len(fetch_trip_expenses(self.trip)), 2)
        self.assertEqual(fetch_trip(self.trip)["total"], 30.0)

    def test_deleted_expense_can_still_be_fetched_on_request(self):
        delete_trip_expense(self.a)
        self.assertEqual(fetch_trip_expense(self.a, include_deleted=True)["merchant"], "Cafe")

    def test_deleted_expense_does_not_block_adding_the_same_one_again(self):
        self.assertTrue(trip_expense_exists(self.trip, "2026-05-01", "Cafe", 10.0))
        delete_trip_expense(self.a)
        self.assertFalse(trip_expense_exists(self.trip, "2026-05-01", "Cafe", 10.0))

    def test_deleting_twice_or_an_unknown_id_is_harmless(self):
        delete_trip_expense(self.a)
        delete_trip_expense(self.a)
        delete_trip_expense(9999)
        restore_trip_expense(9999)
        self.assertEqual(len(fetch_trip_expenses(self.trip)), 1)

    def test_other_trips_are_not_affected(self):
        other = create_trip("Paris")
        insert_trip_expense(other, 5.0, "Bakery", "Groceries", None, "2026-06-01")
        delete_trip_expense(self.a)
        self.assertEqual(len(fetch_trip_expenses(other)), 1)

    def test_update_still_works_on_visible_expenses(self):
        update_trip_expense(self.b, 25.0, "Museum", "Entertainment", None, "2026-05-02")
        self.assertEqual(fetch_trip_expense(self.b)["amount"], 25.0)

    def test_empty_trip_after_deleting_every_expense(self):
        delete_trip_expense(self.a)
        delete_trip_expense(self.b)
        trip = fetch_trip(self.trip)
        self.assertEqual((trip["total"], trip["count"], trip["start_date"]), (0.0, 0, None))


class TestSoftDeleteTrip(TripCase):
    def test_deleted_trip_disappears(self):
        delete_trip(self.trip)
        self.assertIsNone(fetch_trip(self.trip))
        self.assertEqual(fetch_trips(), [])

    def test_its_expenses_are_hidden_with_it(self):
        delete_trip(self.trip)
        self.assertEqual(fetch_trip_expenses(self.trip), [])

    def test_nothing_is_physically_removed(self):
        delete_trip(self.trip)
        self.assertEqual(self.raw("SELECT deleted FROM trips WHERE id=?", self.trip), [(1,)])
        self.assertEqual(self.raw("SELECT COUNT(*) FROM trip_expenses WHERE trip_id=?", self.trip), [(2,)])

    def test_restore_brings_back_the_trip_with_all_its_expenses(self):
        delete_trip(self.trip)
        restore_trip(self.trip)
        trip = fetch_trip(self.trip)
        self.assertEqual((trip["name"], trip["total"], trip["count"]), ("Rome", 30.0, 2))
        self.assertEqual(len(fetch_trip_expenses(self.trip)), 2)

    def test_an_expense_deleted_earlier_stays_deleted_after_restoring_the_trip(self):
        delete_trip_expense(self.a)
        delete_trip(self.trip)
        restore_trip(self.trip)
        self.assertEqual([e["id"] for e in fetch_trip_expenses(self.trip)], [self.b])

    def test_only_the_deleted_trip_is_hidden(self):
        other = create_trip("Paris")
        delete_trip(self.trip)
        self.assertEqual([t["name"] for t in fetch_trips()], ["Paris"])
        self.assertIsNotNone(fetch_trip(other))

    def test_deleting_twice_or_an_unknown_id_is_harmless(self):
        delete_trip(self.trip)
        delete_trip(self.trip)
        delete_trip(9999)
        restore_trip(9999)
        self.assertEqual(fetch_trips(), [])

    def test_a_deleted_trips_expense_does_not_count_as_a_duplicate_hit_via_fetches(self):
        delete_trip(self.trip)
        self.assertEqual(fetch_trip_expenses(self.trip), [])

    def test_a_single_expense_of_a_deleted_trip_is_hidden_unless_asked_for(self):
        delete_trip(self.trip)
        self.assertIsNone(fetch_trip_expense(self.a))
        self.assertEqual(fetch_trip_expense(self.a, include_deleted=True)["merchant"], "Cafe")
        restore_trip(self.trip)
        self.assertEqual(fetch_trip_expense(self.a)["merchant"], "Cafe")

    def test_an_expense_of_a_deleted_trip_does_not_block_a_duplicate(self):
        self.assertTrue(trip_expense_exists(self.trip, "2026-05-01", "Cafe", 10.0))
        delete_trip(self.trip)
        self.assertFalse(trip_expense_exists(self.trip, "2026-05-01", "Cafe", 10.0))
        restore_trip(self.trip)
        self.assertTrue(trip_expense_exists(self.trip, "2026-05-01", "Cafe", 10.0))


class TestMigration(unittest.TestCase):
    def test_legacy_database_gets_the_deleted_columns_and_keeps_its_data(self):
        path = _temp_db()
        self.addCleanup(lambda: path.exists() and path.unlink())
        with sqlite3.connect(path) as conn:
            conn.executescript("""
                CREATE TABLE trips (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
                                    created_at TEXT NOT NULL);
                CREATE TABLE trip_expenses (id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
                    amount REAL NOT NULL, merchant TEXT, category TEXT NOT NULL,
                    description TEXT, date TEXT NOT NULL);
                INSERT INTO trips (name, created_at) VALUES ('Old trip', '2026-01-01T00:00:00');
                INSERT INTO trip_expenses (trip_id, amount, merchant, category, date)
                    VALUES (1, 7.5, 'Kiosk', 'Groceries', '2026-01-02');
            """)
        with patch.object(trip_db_module, "TRIP_DB_PATH", path):
            init_trip_db()
            init_trip_db()  # idempotent
            self.assertEqual([t["name"] for t in fetch_trips()], ["Old trip"])
            self.assertEqual(fetch_trips()[0]["total"], 7.5)
            self.assertEqual(len(fetch_trip_expenses(1)), 1)
            delete_trip_expense(1)
            self.assertEqual(fetch_trip_expenses(1), [])
        with sqlite3.connect(path) as conn:
            for table in ("trips", "trip_expenses"):
                cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
                self.assertIn("deleted", cols, table)


if __name__ == "__main__":
    unittest.main()
