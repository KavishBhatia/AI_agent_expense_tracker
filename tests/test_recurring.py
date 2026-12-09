# tests/test_recurring.py
import os
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import expense_tracker_agent.db as db_module
from expense_tracker_agent import recurring
from expense_tracker_agent.db import (
    delete_expense,
    delete_recurring,
    fetch_expenses,
    fetch_recurring,
    fetch_recurring_item,
    init_db,
    insert_expense,
    insert_recurring,
    insert_recurring_occurrence,
)
from expense_tracker_agent.recurring import (
    create_recurring,
    ensure_generated_today,
    generate_due_recurring,
    monthly_equivalent,
    next_occurrence,
    occurrence_on_or_after,
    pause_recurring,
    resume_recurring,
    start_schedule,
    status,
    summary,
    update_recurring_item,
)


def d(iso: str) -> date:
    return date.fromisoformat(iso)


def _temp_db() -> Path:
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    f.close()
    os.unlink(f.name)
    return Path(f.name)


class RecurringCase(unittest.TestCase):
    def setUp(self):
        self.tmp_db = _temp_db()
        patcher = patch.object(db_module, "DB_PATH", self.tmp_db)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: self.tmp_db.exists() and self.tmp_db.unlink())
        init_db()
        recurring._last_run = None
        self.addCleanup(setattr, recurring, "_last_run", None)

    def make(self, frequency="monthly", start="2026-12-01", today="2026-12-01", amount=800.0,
             category="Housing & Utilities", description="Rent", merchant="Landlord", end=None):
        return create_recurring(amount, category, description, merchant, frequency, start, end,
                                today=d(today))

    def rows(self):
        return fetch_expenses()


# ── Schedule math ─────────────────────────────────────────────────────────────

class TestMonthlySchedule(unittest.TestCase):
    def test_month_end_day_clamps_without_drifting(self):
        anchor = d("2026-01-31")
        feb = next_occurrence(anchor, "monthly", d("2026-01-31"))
        self.assertEqual(feb, d("2026-02-28"))
        # computed from the anchor, so March is the 31st again, not the 28th
        self.assertEqual(next_occurrence(anchor, "monthly", feb), d("2026-03-31"))
        self.assertEqual(next_occurrence(anchor, "monthly", d("2026-03-31")), d("2026-04-30"))

    def test_leap_february(self):
        self.assertEqual(next_occurrence(d("2028-01-31"), "monthly", d("2028-01-31")),
                         d("2028-02-29"))

    def test_on_or_after_includes_the_day_itself(self):
        anchor = d("2026-09-15")
        self.assertEqual(occurrence_on_or_after(anchor, "monthly", d("2026-12-15")), d("2026-12-15"))
        self.assertEqual(occurrence_on_or_after(anchor, "monthly", d("2026-12-02")), d("2026-12-15"))
        self.assertEqual(occurrence_on_or_after(anchor, "monthly", d("2026-12-16")), d("2027-01-15"))

    def test_year_rollover(self):
        self.assertEqual(next_occurrence(d("2026-01-10"), "monthly", d("2026-12-10")), d("2027-01-10"))

    def test_anchor_in_the_future_is_returned(self):
        self.assertEqual(occurrence_on_or_after(d("2027-01-01"), "monthly", d("2026-12-02")),
                         d("2027-01-01"))

    def test_anchor_day_itself(self):
        self.assertEqual(occurrence_on_or_after(d("2026-12-02"), "monthly", d("2026-12-02")),
                         d("2026-12-02"))


class TestWeeklySchedule(unittest.TestCase):
    ANCHOR = d("2026-11-02")  # a Monday

    def test_next_is_seven_days_later(self):
        self.assertEqual(next_occurrence(self.ANCHOR, "weekly", self.ANCHOR), d("2026-11-09"))

    def test_on_or_after_lands_on_the_anchor_weekday(self):
        wed = d("2026-12-02")
        self.assertEqual(occurrence_on_or_after(self.ANCHOR, "weekly", wed), d("2026-12-07"))
        self.assertEqual(d("2026-12-07").weekday(), self.ANCHOR.weekday())

    def test_on_or_after_includes_the_day_itself(self):
        self.assertEqual(occurrence_on_or_after(self.ANCHOR, "weekly", d("2026-12-07")),
                         d("2026-12-07"))
        self.assertEqual(next_occurrence(self.ANCHOR, "weekly", d("2026-12-07")), d("2026-12-14"))


class TestYearlySchedule(unittest.TestCase):
    def test_leap_day_anchor_clamps_in_normal_years_and_returns_in_leap_years(self):
        anchor = d("2024-02-29")
        self.assertEqual(next_occurrence(anchor, "yearly", d("2024-02-29")), d("2025-02-28"))
        self.assertEqual(next_occurrence(anchor, "yearly", d("2025-02-28")), d("2026-02-28"))
        self.assertEqual(next_occurrence(anchor, "yearly", d("2027-02-28")), d("2028-02-29"))

    def test_on_or_after(self):
        anchor = d("2026-03-15")
        self.assertEqual(occurrence_on_or_after(anchor, "yearly", d("2026-03-15")), d("2026-03-15"))
        self.assertEqual(occurrence_on_or_after(anchor, "yearly", d("2026-12-02")), d("2027-03-15"))
        self.assertEqual(occurrence_on_or_after(anchor, "yearly", d("2025-01-01")), d("2026-03-15"))


class TestScheduleHelpers(unittest.TestCase):
    def test_start_schedule_never_backfills(self):
        # rent from 1 September, added on 2 December: first expense is 1 January
        self.assertEqual(start_schedule(d("2026-09-01"), "monthly", d("2026-12-02")), d("2027-01-01"))

    def test_start_schedule_future_start_is_kept(self):
        self.assertEqual(start_schedule(d("2027-02-01"), "weekly", d("2026-12-02")), d("2027-02-01"))

    def test_start_schedule_today_is_due_today(self):
        self.assertEqual(start_schedule(d("2026-12-02"), "yearly", d("2026-12-02")), d("2026-12-02"))

    def test_invalid_frequency_raises(self):
        for func in (occurrence_on_or_after, next_occurrence):
            with self.assertRaises(ValueError):
                func(d("2026-01-01"), "daily", d("2026-01-02"))

    def test_monthly_equivalent(self):
        self.assertEqual(monthly_equivalent(10.0, "monthly"), 10.0)
        self.assertAlmostEqual(monthly_equivalent(12.0, "weekly"), 52.0)
        self.assertAlmostEqual(monthly_equivalent(600.0, "yearly"), 50.0)
        with self.assertRaises(ValueError):
            monthly_equivalent(1.0, "daily")


# ── Creating items ────────────────────────────────────────────────────────────

class TestCreate(RecurringCase):
    def test_item_starting_today_creates_todays_expense_immediately(self):
        rid = self.make()
        item = fetch_recurring_item(rid)
        self.assertEqual((item["amount"], item["merchant"], item["frequency"], item["active"]),
                         (800.0, "Landlord", "monthly", 1))
        self.assertEqual(item["next_due"], "2027-01-01")  # today's was generated, next is a month on
        (row,) = self.rows()
        self.assertEqual((row["date"], row["amount"], row["category"], row["description"],
                          row["merchant"], row["source"]),
                         ("2026-12-01", 800.0, "Housing & Utilities", "Rent", "Landlord", "recurring"))

    def test_generated_rows_link_back_to_the_item(self):
        rid = self.make()
        with sqlite3.connect(self.tmp_db) as conn:
            self.assertEqual(conn.execute("SELECT recurring_id FROM expenses").fetchone()[0], rid)

    def test_past_start_date_is_not_backfilled(self):
        rid = self.make(start="2026-09-01", today="2026-12-02")
        self.assertEqual(self.rows(), [])
        self.assertEqual(fetch_recurring_item(rid)["next_due"], "2027-01-01")

    def test_future_start_date_waits(self):
        rid = self.make(start="2027-02-10", today="2026-12-02")
        self.assertEqual(self.rows(), [])
        self.assertEqual(fetch_recurring_item(rid)["next_due"], "2027-02-10")

    def test_merchant_is_normalised_and_blank_merchant_becomes_none(self):
        rid = self.make(merchant="  edeka ")
        self.assertEqual(fetch_recurring_item(rid)["merchant"], "Edeka")
        rid2 = self.make(merchant="   ", description="Other")
        self.assertIsNone(fetch_recurring_item(rid2)["merchant"])

    def test_text_fields_are_trimmed(self):
        rid = self.make(description="  Rent  ")
        self.assertEqual(fetch_recurring_item(rid)["description"], "Rent")

    def test_validation_errors(self):
        bad = [
            dict(amount=0), dict(amount=-5), dict(amount="abc"), dict(amount=None),
            dict(description=""), dict(description="   "),
            dict(category="Spaceships"),
            dict(frequency="daily"),
            dict(start="not-a-date"), dict(start=""),
            dict(end="2026-11-30"),                     # before the start date
            dict(end="garbage"),
        ]
        for overrides in bad:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    self.make(**overrides)
        self.assertEqual(fetch_recurring(), [])

    def test_end_date_equal_to_start_is_allowed(self):
        self.make(end="2026-12-01")  # a single occurrence


# ── Generation ────────────────────────────────────────────────────────────────

class TestGenerate(RecurringCase):
    def test_catches_up_all_missed_occurrences(self):
        rid = self.make("weekly", start="2026-11-02", today="2026-11-02")
        added = generate_due_recurring(d("2026-11-30"))
        self.assertEqual(added, 4)  # Nov 9, 16, 23, 30 (Nov 2 was created with the item)
        self.assertEqual([r["date"] for r in self.rows()],
                         ["2026-11-02", "2026-11-09", "2026-11-16", "2026-11-23", "2026-11-30"])
        self.assertEqual(fetch_recurring_item(rid)["next_due"], "2026-12-07")

    def test_running_twice_never_duplicates(self):
        self.make("weekly", start="2026-11-02", today="2026-11-02")
        generate_due_recurring(d("2026-11-30"))
        self.assertEqual(generate_due_recurring(d("2026-11-30")), 0)
        self.assertEqual(len(self.rows()), 5)

    def test_nothing_due_adds_nothing(self):
        self.make()
        self.assertEqual(generate_due_recurring(d("2026-12-15")), 0)

    def test_end_date_is_respected_and_item_ends(self):
        rid = self.make(start="2026-10-01", today="2026-10-01", end="2026-12-15")
        generate_due_recurring(d("2027-03-01"))
        self.assertEqual([r["date"] for r in self.rows()],
                         ["2026-10-01", "2026-11-01", "2026-12-01"])
        item = fetch_recurring_item(rid)
        self.assertEqual(status(item), "Ended")
        self.assertEqual(generate_due_recurring(d("2027-06-01")), 0)

    def test_paused_items_are_skipped(self):
        rid = self.make("weekly", start="2026-11-02", today="2026-11-02")
        pause_recurring(rid)
        self.assertEqual(generate_due_recurring(d("2026-12-30")), 0)
        self.assertEqual(len(self.rows()), 1)

    def test_resume_does_not_backfill_the_paused_period(self):
        rid = self.make(start="2026-10-01", today="2026-10-01")
        pause_recurring(rid)
        resume_recurring(rid, today=d("2026-12-02"))
        generate_due_recurring(d("2026-12-02"))
        self.assertEqual([r["date"] for r in self.rows()], ["2026-10-01"])
        self.assertEqual(fetch_recurring_item(rid)["next_due"], "2027-01-01")

    def test_deleted_occurrence_is_not_regenerated(self):
        self.make()
        (row,) = self.rows()
        delete_expense(row["id"])
        generate_due_recurring(d("2026-12-01"))
        generate_due_recurring(d("2027-01-01"))
        self.assertEqual([r["date"] for r in self.rows()], ["2027-01-01"])  # Dec stays deleted
        with sqlite3.connect(self.tmp_db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM expenses").fetchone()[0], 2)

    def test_several_items_are_counted_together(self):
        self.make("weekly", start="2026-11-02", today="2026-11-02", description="Weekly thing")
        self.make("monthly", start="2026-11-05", today="2026-11-05", description="Monthly thing")
        # weekly: Nov 9, 16, 23, 30 (Dec 7 is not due yet); monthly: Dec 5
        self.assertEqual(generate_due_recurring(d("2026-12-05")), 4 + 1)

    def test_per_run_cap_continues_on_the_next_run(self):
        rid = self.make("weekly", start="2026-11-02", today="2026-11-02")
        with patch.object(recurring, "MAX_OCCURRENCES_PER_RUN", 2):
            self.assertEqual(generate_due_recurring(d("2026-12-30")), 2)
            item = fetch_recurring_item(rid)
            self.assertLessEqual(d(item["next_due"]), d("2026-12-30"))  # still behind
            self.assertEqual(generate_due_recurring(d("2026-12-30")), 2)
        with patch.object(recurring, "MAX_OCCURRENCES_PER_RUN", 400):
            generate_due_recurring(d("2026-12-30"))
        self.assertEqual(len(self.rows()), 9)  # Nov 2 ... Dec 28, every Monday, no gaps
        dates = [r["date"] for r in self.rows()]
        self.assertEqual(dates, sorted(set(dates)))

    def test_monthly_31st_catch_up_follows_the_anchor(self):
        self.make(start="2026-01-31", today="2026-01-31", description="Gym")
        generate_due_recurring(d("2026-04-30"))
        self.assertEqual([r["date"] for r in self.rows()],
                         ["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30"])


class TestOccurrenceInsert(RecurringCase):
    def test_second_insert_for_the_same_item_and_date_is_ignored(self):
        rid = self.make(start="2027-01-01", today="2026-12-01")
        args = (rid, 5.0, "Groceries", "x", None, "2027-01-01")
        self.assertTrue(insert_recurring_occurrence(*args))
        self.assertFalse(insert_recurring_occurrence(*args))
        self.assertEqual(len(self.rows()), 1)

    def test_same_date_for_a_different_item_is_allowed(self):
        a = self.make(start="2027-01-01", today="2026-12-01", description="A")
        b = self.make(start="2027-01-01", today="2026-12-01", description="B")
        self.assertTrue(insert_recurring_occurrence(a, 1.0, "Groceries", "A", None, "2027-01-01"))
        self.assertTrue(insert_recurring_occurrence(b, 1.0, "Groceries", "B", None, "2027-01-01"))

    def test_manual_expenses_are_not_affected_by_the_unique_index(self):
        insert_expense(1.0, "Groceries", "a", date="2027-01-01")
        insert_expense(1.0, "Groceries", "b", date="2027-01-01")
        self.assertEqual(len(self.rows()), 2)


# ── Editing, pausing, deleting ────────────────────────────────────────────────

class TestUpdate(RecurringCase):
    def setUp(self):
        super().setUp()
        self.rid = self.make(start="2026-10-01", today="2026-10-01")
        generate_due_recurring(d("2026-12-01"))  # Oct, Nov, Dec generated

    def update(self, **overrides):
        fields = dict(amount=900.0, category="Housing & Utilities", description="Rent",
                      merchant="Landlord", frequency="monthly", start_date="2026-10-01", end_date=None)
        fields.update(overrides)
        return update_recurring_item(self.rid, today=d("2026-12-02"), **fields)

    def test_changing_the_amount_only_affects_future_occurrences(self):
        self.update(amount=900.0)
        self.assertEqual([r["amount"] for r in self.rows()], [800.0, 800.0, 800.0])
        generate_due_recurring(d("2027-01-01"))
        self.assertEqual(self.rows()[-1]["amount"], 900.0)
        self.assertEqual(self.rows()[-1]["date"], "2027-01-01")

    def test_unchanged_schedule_keeps_next_due(self):
        before = fetch_recurring_item(self.rid)["next_due"]
        self.update(description="Rent (new)")
        self.assertEqual(fetch_recurring_item(self.rid)["next_due"], before)

    def test_editing_an_item_with_overdue_occurrences_does_not_lose_them(self):
        """An edit that leaves the schedule alone must keep next_due, so the catch-up still
        adds what fell due while the app was closed (recomputing from today would skip it)."""
        rid = insert_recurring(12.0, "Groceries", "Delivery", None, "weekly",
                               "2026-11-11", None, "2026-11-11")  # nothing generated yet
        self.assertTrue(update_recurring_item(
            rid, 15.0, "Groceries", "Delivery", None, "weekly", "2026-11-11", None,
            today=d("2026-12-02")))
        rows = [r for r in self.rows() if r["description"] == "Delivery"]
        self.assertEqual([r["date"] for r in rows],
                         ["2026-11-11", "2026-11-18", "2026-11-25", "2026-12-02"])
        self.assertEqual({r["amount"] for r in rows}, {15.0})

    def test_changing_the_frequency_recomputes_next_due_from_today(self):
        self.update(frequency="weekly")
        # anchor 2026-10-01 is a Thursday: first Thursday on or after 2026-12-02 is 2026-12-03
        self.assertEqual(fetch_recurring_item(self.rid)["next_due"], "2026-12-03")

    def test_changing_the_start_date_recomputes_next_due(self):
        self.update(start_date="2026-12-20")
        self.assertEqual(fetch_recurring_item(self.rid)["next_due"], "2026-12-20")

    def test_validation_errors_leave_the_item_untouched(self):
        for overrides in (dict(amount=0), dict(description=""), dict(frequency="daily"),
                          dict(end_date="2026-09-01")):
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    self.update(**overrides)
        self.assertEqual(fetch_recurring_item(self.rid)["amount"], 800.0)

    def test_unknown_item_returns_false(self):
        self.assertFalse(update_recurring_item(9999, 1.0, "Groceries", "x", None, "monthly",
                                               "2026-12-01", None, today=d("2026-12-02")))

    def test_known_item_returns_true(self):
        self.assertTrue(self.update())


class TestPauseResumeDelete(RecurringCase):
    def test_pause_and_resume_toggle_active(self):
        rid = self.make()
        pause_recurring(rid)
        self.assertEqual(fetch_recurring_item(rid)["active"], 0)
        self.assertEqual(status(fetch_recurring_item(rid)), "Paused")
        resume_recurring(rid, today=d("2026-12-15"))
        self.assertEqual(fetch_recurring_item(rid)["active"], 1)
        self.assertEqual(status(fetch_recurring_item(rid)), "Active")

    def test_delete_removes_the_item_but_keeps_generated_expenses(self):
        rid = self.make()
        delete_recurring(rid)
        self.assertIsNone(fetch_recurring_item(rid))
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(generate_due_recurring(d("2027-06-01")), 0)

    def test_status_values(self):
        active = dict(active=1, end_date=None, next_due="2027-01-01")
        self.assertEqual(status(active), "Active")
        self.assertEqual(status({**active, "active": 0}), "Paused")
        self.assertEqual(status({**active, "end_date": "2026-12-31"}), "Ended")
        self.assertEqual(status({**active, "end_date": "2027-01-01"}), "Active")
        self.assertEqual(status({**active, "active": 0, "end_date": "2026-12-31"}), "Paused")


class TestChangingTheEndDateNeverBackfills(RecurringCase):
    """Extending (or clearing) the end date of an item that had already ended must not create
    the months in between in one go; it resumes with the next future occurrence."""

    TODAY = "2026-12-08"

    def setUp(self):
        super().setUp()
        # monthly on the 31st, ended on 2026-03-31: Jan, Feb (28th) and Mar generated
        self.rid = self.make(start="2026-01-31", today="2026-01-31", end="2026-03-31")
        generate_due_recurring(d(self.TODAY))

    def update(self, end_date, **overrides):
        fields = dict(amount=800.0, category="Housing & Utilities", description="Rent",
                      merchant="Landlord", frequency="monthly", start_date="2026-01-31",
                      end_date=end_date)
        fields.update(overrides)
        return update_recurring_item(self.rid, today=d(self.TODAY), **fields)

    def item(self):
        return fetch_recurring_item(self.rid)

    def test_precondition_the_item_has_ended_with_three_expenses(self):
        self.assertEqual(status(self.item()), "Ended")
        self.assertEqual([r["date"] for r in self.rows()], ["2026-01-31", "2026-02-28", "2026-03-31"])

    def test_extending_the_end_date_does_not_create_the_months_in_between(self):
        self.update("2026-12-31")
        self.assertEqual(len(self.rows()), 3)                       # not Apr..Nov
        self.assertEqual(self.item()["next_due"], "2026-12-31")     # the next real occurrence
        self.assertEqual(status(self.item()), "Active")

    def test_the_schedule_keeps_its_day_of_month_after_the_extension(self):
        self.update("2027-12-31")
        generate_due_recurring(d("2026-12-31"))
        generate_due_recurring(d("2027-02-28"))
        self.assertEqual([r["date"] for r in self.rows()][3:], ["2026-12-31", "2027-01-31", "2027-02-28"])

    def test_clearing_the_end_date_does_not_backfill_either(self):
        self.update(None)
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual(self.item()["next_due"], "2026-12-31")

    def test_extending_to_a_date_in_the_past_still_does_not_backfill(self):
        self.update("2026-06-30")
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual(status(self.item()), "Ended")

    def test_shortening_the_end_date_of_an_ended_item_keeps_it_ended_with_no_new_rows(self):
        self.update("2026-02-28")
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual(status(self.item()), "Ended")

    def test_an_edit_that_leaves_the_end_date_alone_keeps_next_due(self):
        before = self.item()["next_due"]
        self.update("2026-03-31", description="Rent (new)")
        self.assertEqual(self.item()["next_due"], before)
        self.assertEqual(len(self.rows()), 3)

    def test_extending_an_item_that_is_still_active_keeps_its_pending_catch_up(self):
        """Only an item that had already ended is re-anchored. An active item keeps next_due,
        so occurrences that fell due while the app was closed are still added."""
        rid = self.make(start="2026-10-01", today="2026-10-01", end="2026-12-31")   # Oct due today
        update_recurring_item(rid, 800.0, "Housing & Utilities", "Rent", "Landlord", "monthly",
                              "2026-10-01", "2027-06-30", today=d("2026-12-02"))   # app was closed Nov-Dec
        dates = sorted(r["date"] for r in self.rows() if r["date"] >= "2026-10-01")
        self.assertEqual(dates, ["2026-10-01", "2026-11-01", "2026-12-01"])


# ── Once-per-day trigger ──────────────────────────────────────────────────────

class TestEnsureGeneratedToday(unittest.TestCase):
    def setUp(self):
        recurring._last_run = None
        self.addCleanup(setattr, recurring, "_last_run", None)

    def test_runs_once_per_day(self):
        with patch.object(recurring, "generate_due_recurring", return_value=3) as gen:
            self.assertEqual(ensure_generated_today(d("2026-12-02")), 3)
            self.assertEqual(ensure_generated_today(d("2026-12-02")), 0)
            self.assertEqual(ensure_generated_today(d("2026-12-02")), 0)
        gen.assert_called_once_with(d("2026-12-02"))

    def test_runs_again_on_a_new_day(self):
        with patch.object(recurring, "generate_due_recurring", return_value=1) as gen:
            ensure_generated_today(d("2026-12-02"))
            ensure_generated_today(d("2026-12-03"))
        self.assertEqual(gen.call_count, 2)

    def test_a_failure_is_swallowed_and_retried_on_the_next_call(self):
        with patch.object(recurring, "generate_due_recurring",
                          side_effect=[RuntimeError("db locked"), 2]) as gen:
            self.assertEqual(ensure_generated_today(d("2026-12-02")), 0)  # must not raise
            self.assertEqual(ensure_generated_today(d("2026-12-02")), 2)  # retried, same day
        self.assertEqual(gen.call_count, 2)

    def test_defaults_to_todays_date(self):
        with patch.object(recurring, "generate_due_recurring", return_value=0) as gen:
            ensure_generated_today()
        gen.assert_called_once_with(date.today())


# ── Summary ───────────────────────────────────────────────────────────────────

class TestSummary(RecurringCase):
    TODAY = d("2026-12-15")

    def test_normalised_monthly_total_and_breakdown(self):
        self.make("monthly", start="2027-01-01", today="2026-12-15", amount=10.0,
                  category="Subscriptions", description="Streaming")
        self.make("weekly", start="2027-01-01", today="2026-12-15", amount=12.0,
                  category="Groceries", description="Milk delivery")
        self.make("yearly", start="2027-01-01", today="2026-12-15", amount=600.0,
                  category="Housing & Utilities", description="Insurance")
        s = summary(self.TODAY)
        self.assertAlmostEqual(s["monthly_total"], 10 + 52 + 50)
        self.assertEqual(s["active_count"], 3)
        self.assertAlmostEqual(s["by_category"]["Subscriptions"], 10.0)
        self.assertAlmostEqual(s["by_category"]["Groceries"], 52.0)
        self.assertAlmostEqual(s["by_category"]["Housing & Utilities"], 50.0)

    def test_paused_and_ended_items_are_excluded(self):
        self.make("monthly", start="2027-01-01", today="2026-12-15", amount=10.0)
        b = self.make("monthly", start="2027-01-01", today="2026-12-15", amount=1000.0,
                      description="Paused one")
        self.make("monthly", start="2026-12-15", today="2026-12-15", amount=2000.0,
                  description="Ended one", end="2026-12-15")
        pause_recurring(b)
        s = summary(self.TODAY)
        self.assertAlmostEqual(s["monthly_total"], 10.0)
        self.assertEqual(s["active_count"], 1)

    def test_no_items_gives_zeros(self):
        s = summary(self.TODAY)
        self.assertEqual((s["monthly_total"], s["active_count"], s["by_category"]), (0.0, 0, {}))

    def test_spent_this_month_counts_all_expenses_up_to_today(self):
        insert_expense(30.0, "Groceries", "one-off", date="2026-12-03")
        insert_expense(70.0, "Groceries", "another", date="2026-12-15")
        insert_expense(500.0, "Groceries", "last month", date="2026-11-30")
        insert_expense(900.0, "Groceries", "future", date="2026-12-20")
        s = summary(self.TODAY)
        self.assertAlmostEqual(s["spent_this_month"], 100.0)
        self.assertEqual(s["month_start"], "2026-12-01")

    def test_deleted_expenses_do_not_count(self):
        eid = insert_expense(30.0, "Groceries", "gone", date="2026-12-03")
        delete_expense(eid)
        self.assertEqual(summary(self.TODAY)["spent_this_month"], 0.0)

    def test_recurring_part_counts_only_recurring_rows(self):
        insert_expense(30.0, "Groceries", "one-off", date="2026-12-03")
        self.make("monthly", start="2026-12-05", today="2026-12-05", amount=800.0)
        s = summary(self.TODAY)
        self.assertAlmostEqual(s["spent_this_month"], 830.0)
        self.assertAlmostEqual(s["recurring_this_month"], 800.0)


# ── Migration ─────────────────────────────────────────────────────────────────

class TestMigration(unittest.TestCase):
    def test_legacy_database_gets_the_column_table_and_index(self):
        path = _temp_db()
        self.addCleanup(lambda: path.exists() and path.unlink())
        with sqlite3.connect(path) as conn:
            conn.execute("""CREATE TABLE expenses (
                id INTEGER PRIMARY KEY AUTOINCREMENT, amount REAL NOT NULL, merchant TEXT,
                category TEXT NOT NULL, description TEXT NOT NULL, date TEXT NOT NULL,
                timestamp TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'manual',
                deleted INTEGER NOT NULL DEFAULT 0)""")
            conn.execute("INSERT INTO expenses (amount, category, description, date, timestamp) "
                         "VALUES (5, 'Groceries', 'old row', '2026-01-01', '2026-01-01T00:00:00')")
        with patch.object(db_module, "DB_PATH", path):
            init_db()
            init_db()  # idempotent
        with sqlite3.connect(path) as conn:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(expenses)")]
            self.assertIn("recurring_id", cols)
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("recurring_expenses", tables)
            indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
            self.assertIn("ux_expenses_recurring", indexes)
            self.assertEqual(conn.execute("SELECT description, recurring_id FROM expenses").fetchall(),
                             [("old row", None)])


if __name__ == "__main__":
    unittest.main()
