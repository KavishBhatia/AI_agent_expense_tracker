"""PR D: a double click saves once, and several deletions can be undone one after another."""
import pathlib
import threading
import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch

import dash

from expense_tracker_agent.db import fetch_expense, fetch_expenses, fetch_recurring, insert_expense
from expense_tracker_agent.trip_db import fetch_trips
from pages import dashboard, recurring as rec_page, scan_receipt as scan_page, trips as trips_page
from tests.test_pages_import_scan_add import BaseDbTest, _text
from tests.test_pages_trips import BaseTripPageTest

NO_UPDATE = dash.no_update
TODAY = date.today()


def _in_parallel(fn, n=2):
    barrier = threading.Barrier(n)

    def run():
        barrier.wait()
        fn()
    threads = [threading.Thread(target=run) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


class TestIsRecent(unittest.TestCase):
    NOW = datetime(2026, 12, 9, 12, 0, 10)

    def test_a_timestamp_inside_the_window_is_recent(self):
        from expense_tracker_agent.double_submit import is_recent
        self.assertTrue(is_recent("2026-12-09T12:00:07", 5, now=self.NOW))

    def test_an_older_timestamp_is_not(self):
        from expense_tracker_agent.double_submit import is_recent
        self.assertFalse(is_recent("2026-12-09T12:00:00", 5, now=self.NOW))
        self.assertFalse(is_recent("2026-12-08T12:00:10", 5, now=self.NOW))

    def test_a_timestamp_far_in_the_future_is_not(self):
        from expense_tracker_agent.double_submit import is_recent
        self.assertFalse(is_recent("2026-12-09T13:00:00", 5, now=self.NOW))

    def test_a_timestamp_even_one_second_in_the_future_is_not_recent(self):
        from expense_tracker_agent.double_submit import is_recent
        self.assertFalse(is_recent("2026-12-09T12:00:11", 5, now=self.NOW))

    def test_a_timezone_aware_stored_timestamp_does_not_raise(self):
        from expense_tracker_agent.double_submit import is_recent
        # both aware: compared correctly
        now_utc = datetime(2026, 12, 9, 12, 0, 10, tzinfo=timezone.utc)
        self.assertTrue(is_recent("2026-12-09T12:00:07+00:00", 5, now=now_utc))
        self.assertFalse(is_recent("2026-12-09T11:59:00+00:00", 5, now=now_utc))
        # aware stored value against a naive "now" (the app's default): no TypeError
        self.assertIn(is_recent("2026-12-09T12:00:07+00:00", 5, now=self.NOW), (True, False))
        self.assertIn(is_recent("2026-12-09T12:00:07+00:00", 5), (True, False))

    def test_an_aware_stored_timestamp_from_three_seconds_ago_is_recent_against_a_naive_now(self):
        from datetime import timedelta
        from expense_tracker_agent.double_submit import is_recent
        naive_now = datetime.now()
        three_s_ago_aware = (naive_now.astimezone() - timedelta(seconds=3)).isoformat()   # carries an offset
        self.assertTrue(is_recent(three_s_ago_aware, 5, now=naive_now))
        self.assertFalse(is_recent(three_s_ago_aware, 2, now=naive_now))

    def test_an_extreme_timestamp_is_simply_not_recent(self):
        from expense_tracker_agent.double_submit import is_recent
        for odd in ("0001-01-01T00:00:00", "0001-01-01T00:00:00+05:00", "9999-12-31T23:59:59+00:00"):
            self.assertFalse(is_recent(odd, 5, now=self.NOW), odd)

    def test_missing_or_unreadable_timestamps_and_a_zero_window_are_not_recent(self):
        from expense_tracker_agent.double_submit import is_recent
        for bad in (None, "", "not a date"):
            self.assertFalse(is_recent(bad, 5, now=self.NOW))
        self.assertFalse(is_recent("2026-12-09T12:00:10", 0, now=self.NOW))


class TestRecurringDoubleClick(BaseDbTest):
    def save(self, **over):
        args = dict(editing_id=None, amount=800.0, description="Rent", merchant="Landlord",
                    category="Housing & Utilities", frequency="monthly", start=TODAY.isoformat(), end=None)
        args.update(over)
        ctx = type("C", (), {"triggered_id": "rec-save", "triggered": []})()
        with patch("dash.callback_context", ctx):
            return rec_page.save_recurring(1, None, args["editing_id"], args["amount"], args["description"],
                                           args["merchant"], args["category"], args["frequency"],
                                           args["start"], args["end"])

    def test_a_second_identical_save_right_after_creates_nothing_new(self):
        first = self.save()
        second = self.save()
        self.assertEqual(len(fetch_recurring()), 1)
        self.assertEqual(len([e for e in fetch_expenses() if e["source"] == "recurring"]), 1)
        self.assertIs(first[0], False)
        self.assertEqual(first[1], "")
        self.assertIs(second[0], False)          # the modal still closes ...
        self.assertEqual(second[1].color, "info")  # ... and says why nothing new was created
        self.assertIn("Already saved a moment ago", _text(second[1]))

    def test_a_different_item_right_after_is_created(self):
        self.save()
        self.save(description="Gym", amount=30.0)
        self.assertEqual(len(fetch_recurring()), 2)

    def test_the_same_item_is_allowed_again_after_the_guard_window(self):
        self.save()
        with patch.object(rec_page, "DOUBLE_CLICK_SECONDS", 0):
            self.save()
        self.assertEqual(len(fetch_recurring()), 2)

    def test_two_clicks_in_parallel_threads_create_one_item(self):
        _in_parallel(self.save)
        self.assertEqual(len(fetch_recurring()), 1)

    def test_an_edit_is_never_blocked_by_the_guard(self):
        self.save()
        rid = fetch_recurring()[0]["id"]
        self.save(editing_id=rid, amount=900.0)
        self.save(editing_id=rid, amount=950.0)
        self.assertEqual(fetch_recurring()[0]["amount"], 950.0)


class TestTripDoubleClick(BaseTripPageTest):
    def test_a_second_create_right_after_makes_no_second_trip(self):
        first = trips_page.create_and_redirect(1, "Rome")
        second = trips_page.create_and_redirect(2, "Rome")
        self.assertEqual(len(fetch_trips()), 1)
        self.assertEqual(second, first)          # both clicks end up on the same trip page

    def test_a_different_name_is_a_new_trip(self):
        trips_page.create_and_redirect(1, "Rome")
        trips_page.create_and_redirect(2, "Paris")
        self.assertEqual(len(fetch_trips()), 2)

    def test_the_same_name_is_allowed_again_after_the_guard_window(self):
        trips_page.create_and_redirect(1, "Rome")
        with patch.object(trips_page, "DOUBLE_CLICK_SECONDS", 0):
            trips_page.create_and_redirect(2, "Rome")
        self.assertEqual(len(fetch_trips()), 2)

    def test_parallel_clicks_make_one_trip(self):
        _in_parallel(lambda: trips_page.create_and_redirect(1, "Rome"))
        self.assertEqual(len(fetch_trips()), 1)


class TestReceiptDoubleClick(BaseDbTest):
    DATA = {"merchant": "Edeka", "date": "2026-06-10", "total": 5.25,
            "items": [{"description": "milk", "amount": 5.25, "category": "Groceries"}]}

    def test_a_second_save_of_the_same_receipt_right_after_adds_nothing(self):
        first = scan_page.save_receipt(1, dict(self.DATA), None)
        second = scan_page.save_receipt(2, dict(self.DATA), None)
        self.assertEqual(len([e for e in fetch_expenses() if e["source"] == "receipt_scan"]), 1)
        self.assertEqual(first[0].color, "success")
        self.assertEqual(second[0].color, "info")
        self.assertIn("Already saved a moment ago", _text(second[0]))
        self.assertEqual(second[1:], (NO_UPDATE, NO_UPDATE))

    def test_a_different_receipt_is_saved(self):
        scan_page.save_receipt(1, dict(self.DATA), None)
        scan_page.save_receipt(2, {**self.DATA, "total": 7.0, "items": []}, None)
        self.assertEqual(len(fetch_expenses()), 2)

    def test_the_same_receipt_is_allowed_again_after_the_guard_window(self):
        scan_page.save_receipt(1, dict(self.DATA), None)
        with patch.object(scan_page, "DOUBLE_CLICK_SECONDS", 0):
            scan_page.save_receipt(2, dict(self.DATA), None)
        self.assertEqual(len(fetch_expenses()), 2)

    def test_parallel_clicks_save_one_receipt(self):
        _in_parallel(lambda: scan_page.save_receipt(1, dict(self.DATA), None))
        self.assertEqual(len(fetch_expenses()), 1)


class TestUndoStack(BaseDbTest):
    """last-deleted-store is a list of {"id", "label", "ts"}, oldest first. Only handle_delete and
    handle_restore write it. One callback (render_undo_toast) shows or hides the toast and runs
    the timer, always from the live store; the timer tick only asks it to look again."""

    def add(self, desc, amount=1.0):
        return insert_expense(amount, "Groceries", desc, date="2026-06-05")

    def delete(self, n, expense_id, store, at):
        with patch.object(dashboard, "_now", return_value=at):
            return dashboard.handle_delete(n, expense_id, store)

    def restore(self, store, at, n=1):
        with patch.object(dashboard, "_now", return_value=at):
            return dashboard.handle_restore(n, store)

    def render(self, store, at, n=1):
        with patch.object(dashboard, "_now", return_value=at):
            return dashboard.render_undo_toast(store, n)

    # -- deleting and undoing
    def test_deleting_two_expenses_lets_you_undo_both_latest_first(self):
        a, b = self.add("A", 1.0), self.add("B", 2.0)
        r1 = self.delete(1, a, None, 100.0)
        r2 = self.delete(2, b, r1[1], 101.0)
        self.assertEqual([e["id"] for e in r2[1]], [a, b])
        u1 = self.restore(r2[1], 102.0)
        self.assertEqual(u1[0], {"action": "restore", "id": b})
        self.assertEqual([e["id"] for e in u1[1]], [a])        # A is still undoable
        u2 = self.restore(u1[1], 103.0)
        self.assertEqual(u2[0], {"action": "restore", "id": a})
        self.assertIsNone(u2[1])
        self.assertEqual(sorted(e["id"] for e in fetch_expenses()), [a, b])

    def test_delete_and_restore_only_write_the_data_not_the_toast(self):
        a = self.add("A")
        self.assertEqual(len(self.delete(1, a, None, 100.0)), 3)    # action, store, modal
        self.assertEqual(len(self.restore([{"id": a, "label": "A", "ts": 100.0}], 101.0)), 2)

    def test_each_entry_gets_a_timestamp(self):
        a = self.add("A")
        r = self.delete(1, a, None, 100.0)
        self.assertEqual(r[1], [{"id": a, "label": r[1][0]["label"], "ts": 100.0}])
        self.assertIs(r[2], False)                                  # the delete dialog closes

    def test_a_new_delete_drops_entries_that_have_already_expired(self):
        a, b = self.add("A"), self.add("B", 2.0)
        r1 = self.delete(1, a, None, 100.0)
        r2 = self.delete(2, b, r1[1], 100.0 + dashboard.UNDO_SECONDS + 5)
        self.assertEqual([e["id"] for e in r2[1]], [b])

    def test_a_repeat_delete_of_an_already_deleted_expense_changes_nothing(self):
        a = self.add("A")
        r1 = self.delete(1, a, None, 100.0)
        r2 = self.delete(2, a, r1[1], 101.0)
        self.assertEqual(r2[:2], (NO_UPDATE, NO_UPDATE))             # store untouched
        self.assertIs(r2[2], False)                                  # the dialog still closes
        self.assertEqual(len(r1[1]), 1)

    def test_an_unknown_id_is_a_no_op(self):
        r = self.delete(1, 99, None, 100.0)
        self.assertEqual(r[:2], (NO_UPDATE, NO_UPDATE))

    def test_no_click_or_no_id_does_nothing(self):
        self.assertEqual(self.delete(0, 1, None, 100.0), (NO_UPDATE,) * 3)
        self.assertEqual(self.delete(1, None, None, 100.0), (NO_UPDATE,) * 3)
        self.assertEqual(self.restore([{"id": 1, "label": "x", "ts": 100.0}], 100.0, n=0), (NO_UPDATE,) * 2)

    # -- undo ignores expired entries
    def test_restore_ignores_entries_that_have_expired(self):
        a = self.add("A")
        r = self.delete(1, a, None, 100.0)
        out = self.restore(r[1], 100.0 + dashboard.UNDO_SECONDS + 1)
        self.assertEqual(out[0], NO_UPDATE)                          # nothing restored
        self.assertIsNone(out[1])                                    # the expired entry is cleared
        self.assertEqual(fetch_expenses(), [])                       # still deleted

    def test_restore_takes_the_latest_live_entry_and_skips_expired_ones(self):
        a, b = self.add("A"), self.add("B", 2.0)
        r1 = self.delete(1, a, None, 100.0)
        store = r1[1] + [{"id": b, "label": "B", "ts": 109.0}]       # B is newer, A is older
        self.delete(2, b, None, 109.0)
        out = self.restore(store, 112.0)                             # A is 12 s old: expired
        self.assertEqual(out[0], {"action": "restore", "id": b})
        self.assertIsNone(out[1])                                    # A was expired, so nothing remains
        self.assertEqual([e["id"] for e in fetch_expenses()], [b])

    def test_restoring_leaves_only_the_live_earlier_entries(self):
        ids = [self.add(f"item{k}", 1.0 + k) for k in range(3)]
        store = [{"id": ids[0], "label": "old", "ts": 100.0},
                 {"id": ids[1], "label": "mid", "ts": 106.0},
                 {"id": ids[2], "label": "new", "ts": 108.0}]
        for k, eid in enumerate(ids):
            self.delete(k + 1, eid, None, 100.0)
        out = self.restore(store, 112.0)                             # the first is 12 s old
        self.assertEqual(out[0], {"action": "restore", "id": ids[2]})
        self.assertEqual([e["id"] for e in out[1]], [ids[1]])

    def test_an_old_single_item_store_value_without_a_timestamp_is_expired(self):
        a = self.add("A")
        self.delete(1, a, None, 100.0)
        out = self.restore({"id": a, "label": "A"}, 100.0)
        self.assertEqual(out[0], NO_UPDATE)
        self.assertEqual(fetch_expense(a)["deleted"], 1)

    # -- the toast and the timer come from the live store
    def test_the_toast_is_shown_with_the_live_count_and_the_timer_runs(self):
        a, b = self.add("A"), self.add("B", 2.0)
        r1 = self.delete(1, a, None, 100.0)
        style, text, disabled = self.render(r1[1], 100.0)
        self.assertEqual((style, disabled), (dashboard._TOAST_VISIBLE, False))
        self.assertNotIn("earlier", text)
        r2 = self.delete(2, b, r1[1], 101.0)
        style, text, disabled = self.render(r2[1], 101.0)
        self.assertIn("Deleted: B", text)
        self.assertIn("1 earlier", text)

    def test_the_earlier_count_only_counts_entries_that_can_still_be_undone(self):
        store = [{"id": 1, "label": "A", "ts": 100.0}, {"id": 2, "label": "B", "ts": 109.0}]
        _style, text, _disabled = self.render(store, 112.0)          # A expired
        self.assertEqual(text, "Deleted: B")

    def test_an_older_entry_expiring_does_not_remove_a_newer_one(self):
        store = [{"id": 1, "label": "A", "ts": 100.0}, {"id": 2, "label": "B", "ts": 109.0}]
        style, _text, disabled = self.render(store, 112.0)
        self.assertEqual((style, disabled), (dashboard._TOAST_VISIBLE, False))
        style, _text, disabled = self.render(store, 118.0)           # B is 9 s old: still there
        self.assertEqual((style, disabled), (dashboard._TOAST_VISIBLE, False))
        style, _text, disabled = self.render(store, 119.5)           # B is 10.5 s old: gone
        self.assertEqual((style, disabled), (dashboard._TOAST_HIDDEN, True))

    def test_an_empty_or_missing_store_hides_the_toast_and_stops_the_timer(self):
        for empty in (None, []):
            style, _text, disabled = self.render(empty, 100.0)
            self.assertEqual((style, disabled), (dashboard._TOAST_HIDDEN, True))

    def test_a_restore_with_an_empty_store_does_nothing(self):
        for empty in (None, []):
            self.assertEqual(self.restore(empty, 100.0), (NO_UPDATE,) * 2)

    # -- the race: a stale tick must not hide a fresh deletion
    def test_a_stale_tick_followed_by_a_delete_leaves_the_new_entry_and_an_open_toast(self):
        a, b = self.add("A"), self.add("B", 2.0)
        r1 = self.delete(1, a, None, 100.0)
        stale_store = r1[1]
        # the tick fires at 111 s with the old store (A has expired) ...
        stale_tick = self.render(stale_store, 111.0)
        self.assertEqual(stale_tick[0], dashboard._TOAST_HIDDEN)
        self.assertEqual(len(stale_tick), 3)                         # ... and it returns no store at all
        # ... while a delete lands first
        r2 = self.delete(2, b, stale_store, 111.0)
        self.assertEqual([e["id"] for e in r2[1]], [b])              # the new entry is in the store
        # the callback runs again for the new store and the toast opens
        style, text, disabled = self.render(r2[1], 111.0)
        self.assertEqual((style, disabled), (dashboard._TOAST_VISIBLE, False))
        self.assertIn("Deleted: B", text)

    def test_only_one_callback_writes_the_toast_and_the_tick_never_writes_the_store(self):
        import ast
        tree = ast.parse(pathlib.Path("pages/dashboard.py").read_text())
        writers = {}
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call) and getattr(dec.func, "id", "") == "callback":
                        for arg in dec.args:
                            if isinstance(arg, ast.Call) and getattr(arg.func, "id", "") == "Output":
                                target = ast.literal_eval(arg.args[0])
                                writers.setdefault(target, set()).add(node.name)
        for target in ("undo-toast-container", "undo-toast-text", "undo-toast-timer"):
            self.assertEqual(writers[target], {"render_undo_toast"}, target)
        self.assertEqual(writers["last-deleted-store"], {"handle_delete", "handle_restore"})

    def test_the_toast_is_recomputed_from_the_live_store_and_the_tick_only_asks_it_to_look_again(self):
        import ast
        tree = ast.parse(pathlib.Path("pages/dashboard.py").read_text())
        func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "render_undo_toast")
        dec = next(d for d in func.decorator_list if isinstance(d, ast.Call))
        inputs = {ast.literal_eval(a.args[0]) + "." + ast.literal_eval(a.args[1]) for a in dec.args
                  if isinstance(a, ast.Call) and a.func.id == "Input"}
        self.assertEqual(inputs, {"last-deleted-store.data", "undo-toast-timer.n_intervals"})
        # sole writer of the toast: no allow_duplicate, so Dash itself refuses a second writer
        for a in dec.args:
            if isinstance(a, ast.Call) and a.func.id == "Output":
                self.assertFalse(any(k.arg == "allow_duplicate" for k in a.keywords), ast.unparse(a))

    def test_the_timer_ticks_every_second_and_starts_switched_off_in_the_app_shell(self):
        src = pathlib.Path("app.py").read_text()
        self.assertIn('id="undo-toast-timer"', src)
        self.assertIn("interval=1_000", src)
        self.assertIn("disabled=True", src)


if __name__ == "__main__":
    unittest.main()
