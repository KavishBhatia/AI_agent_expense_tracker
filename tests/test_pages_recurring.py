# tests/test_pages_recurring.py
import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import dash
import dash_bootstrap_components as dbc

import expense_tracker_agent.db as db_module
from expense_tracker_agent import recurring
from expense_tracker_agent.db import fetch_expenses, fetch_recurring, fetch_recurring_item, init_db, insert_expense
from expense_tracker_agent.recurring import create_recurring, pause_recurring
from expense_tracker_agent.tools import CATEGORIES
from pages import recurring as page

NO_UPDATE = dash.no_update
TODAY = date.today()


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


def _ids(node, found=None):
    found = [] if found is None else found
    if isinstance(node, (list, tuple)):
        for n in node:
            _ids(n, found)
    elif node is not None and not isinstance(node, (str, int, float)):
        if getattr(node, "id", None) is not None:
            found.append(node.id)
        _ids(getattr(node, "children", None), found)
    return found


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


def _pattern(kind, index, value=1):
    prop = json.dumps({"index": index, "type": kind}, separators=(",", ":"))
    return {"prop_id": f"{prop}.n_clicks", "value": value}


def _ctx(triggered=None, triggered_id=None):
    return SimpleNamespace(triggered=triggered or [], triggered_id=triggered_id)


class PageCase(unittest.TestCase):
    def setUp(self):
        self.tmp_db = _temp_db()
        patcher = patch.object(db_module, "DB_PATH", self.tmp_db)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: self.tmp_db.exists() and self.tmp_db.unlink())
        init_db()
        recurring._last_run = None
        self.addCleanup(setattr, recurring, "_last_run", None)

    def make(self, frequency="monthly", start=None, amount=800.0, description="Rent",
             category="Housing & Utilities", merchant="Landlord", end=None):
        return create_recurring(amount, category, description, merchant, frequency,
                                start or TODAY.isoformat(), end, today=TODAY)


# ── Rendering ─────────────────────────────────────────────────────────────────

class TestLayout(PageCase):
    def test_layout_has_all_controls(self):
        ids = _ids(page.layout())
        for needed in ("recurring-summary", "recurring-table", "recurring-add-btn", "recurring-modal",
                       "rec-amount", "rec-description", "rec-merchant", "rec-category",
                       "rec-frequency", "rec-start", "rec-end", "rec-feedback", "rec-save",
                       "rec-cancel", "recurring-delete-modal", "recurring-delete-body",
                       "recurring-delete-confirm", "recurring-delete-cancel",
                       "recurring-editing-id", "recurring-pending-delete-id", "recurring-refresh"):
            self.assertIn(needed, ids)

    def test_layout_renders_current_data(self):
        self.make()
        text = _text(page.layout())
        self.assertIn("Rent", text)
        self.assertIn("€800.00", text)

    def test_category_and_frequency_options(self):
        layout = page.layout()
        (category,) = _find(layout, lambda n: getattr(n, "id", None) == "rec-category")
        self.assertEqual([o["value"] for o in category.options], CATEGORIES)
        (frequency,) = _find(layout, lambda n: getattr(n, "id", None) == "rec-frequency")
        self.assertEqual([o["value"] for o in frequency.options], ["weekly", "monthly", "yearly"])


class TestSummaryCards(PageCase):
    def test_shows_normalised_monthly_total_spend_and_recurring_part(self):
        self.make("monthly", start="2099-01-01", amount=10.0, description="Streaming",
                  category="Subscriptions")
        self.make("weekly", start="2099-01-01", amount=12.0, description="Delivery",
                  category="Groceries")
        self.make("yearly", start="2099-01-01", amount=600.0, description="Insurance")
        insert_expense(30.0, "Groceries", "one-off", date=TODAY.isoformat())
        text = _text(page.render_summary(TODAY))
        self.assertIn("€112.00", text)                  # 10 + 52 + 50
        self.assertIn("Recurring per month", text)
        self.assertIn("3 active", text)
        self.assertIn("Spent this month so far", text)
        self.assertIn("€30.00", text)
        self.assertIn("of which recurring", text)
        self.assertIn("€0.00", text)

    def test_recurring_part_includes_generated_expenses(self):
        self.make(amount=800.0)
        text = _text(page.render_summary(TODAY))
        self.assertGreaterEqual(text.count("€800.00"), 3)  # monthly cost, spent, of which recurring

    def test_category_breakdown_is_listed_largest_first(self):
        self.make("monthly", start="2099-01-01", amount=10.0, description="Streaming",
                  category="Subscriptions")
        self.make("monthly", start="2099-01-01", amount=800.0, category="Housing & Utilities")
        text = _text(page.render_summary(TODAY))
        self.assertIn("Housing & Utilities €800.00", text)
        self.assertLess(text.index("Housing & Utilities €800.00"), text.index("Subscriptions €10.00"))

    def test_empty_state_shows_zeros(self):
        text = _text(page.render_summary(TODAY))
        self.assertIn("€0.00", text)
        self.assertIn("0 active", text)


class TestTable(PageCase):
    def test_empty_state(self):
        self.assertIn("No recurring expenses yet", _text(page.render_table()))

    def test_row_shows_item_details_and_monthly_equivalent(self):
        self.make("weekly", start="2099-01-04", amount=12.0, description="Delivery",
                  category="Groceries", merchant="Edeka")
        text = _text(page.render_table())
        for part in ("Delivery", "Edeka", "Groceries", "Weekly", "€12.00", "€52.00",
                     "04/01/2099", "Active"):
            self.assertIn(part, text)

    def test_status_badges_and_next_due(self):
        paused = self.make(description="Paused one", start="2099-01-01")
        pause_recurring(paused)
        self.make(description="Ended one", start=TODAY.isoformat(), end=TODAY.isoformat())
        self.make(description="Live one", start="2099-02-01")
        text = _text(page.render_table())
        self.assertIn("Paused", text)
        self.assertIn("Ended", text)
        self.assertIn("Active", text)

    def test_row_buttons_use_pattern_ids(self):
        rid = self.make(start="2099-01-01")
        ids = _ids(page.render_table())
        for kind in ("rec-edit", "rec-toggle", "rec-delete"):
            self.assertIn({"type": kind, "index": rid}, ids)

    def test_toggle_button_label_follows_status(self):
        def label():
            (button,) = _find(page.render_table(), lambda n: isinstance(n, dbc.Button)
                              and isinstance(n.id, dict) and n.id.get("type") == "rec-toggle")
            return button.children

        rid = self.make(start="2099-01-01")
        self.assertEqual(label(), "Pause")
        pause_recurring(rid)
        self.assertEqual(label(), "Resume")

    def test_ended_item_toggle_is_disabled(self):
        self.make(start=TODAY.isoformat(), end=TODAY.isoformat())
        buttons = _find(page.render_table(), lambda n: isinstance(n, dbc.Button)
                        and isinstance(n.id, dict) and n.id.get("type") == "rec-toggle")
        self.assertEqual(len(buttons), 1)
        self.assertTrue(buttons[0].disabled)


# ── Opening the modal ─────────────────────────────────────────────────────────

class TestOpenModal(PageCase):
    def call(self, triggered, triggered_id=None):
        with patch("dash.callback_context", _ctx(triggered, triggered_id)):
            return page.open_recurring_modal(1, [None])

    def test_add_opens_an_empty_form_with_defaults(self):
        result = self.call([{"prop_id": "recurring-add-btn.n_clicks", "value": 1}], "recurring-add-btn")
        is_open, editing, amount, description, merchant, category, frequency, start, end, feedback = result
        self.assertTrue(is_open)
        self.assertIsNone(editing)
        self.assertIsNone(amount)
        self.assertEqual((description, merchant, frequency, start, end, feedback),
                         ("", "", "monthly", TODAY.isoformat(), None, ""))
        self.assertIn(category, CATEGORIES)

    def test_edit_prefills_the_item(self):
        rid = self.make("weekly", start="2099-01-04", amount=12.5, description="Delivery",
                        category="Groceries", merchant="Edeka", end="2099-12-31")
        result = self.call([_pattern("rec-edit", rid)])
        self.assertEqual(result, (True, rid, 12.5, "Delivery", "Edeka", "Groceries", "weekly",
                                  "2099-01-04", "2099-12-31", ""))

    def test_edit_of_item_without_merchant_or_end_date(self):
        rid = self.make(start="2099-01-04", merchant="")
        result = self.call([_pattern("rec-edit", rid)])
        self.assertEqual((result[4], result[8]), ("", None))

    def test_unknown_item_or_falsy_click_changes_nothing(self):
        self.assertEqual(self.call([_pattern("rec-edit", 999)]), (NO_UPDATE,) * 10)
        rid = self.make(start="2099-01-04")
        self.assertEqual(self.call([_pattern("rec-edit", rid, value=0)]), (NO_UPDATE,) * 10)
        self.assertEqual(self.call([]), (NO_UPDATE,) * 10)


# ── Saving ────────────────────────────────────────────────────────────────────

class TestSave(PageCase):
    def save(self, editing_id=None, amount=800.0, description="Rent", merchant="Landlord",
             category="Housing & Utilities", frequency="monthly", start=None, end=None,
             save_clicks=1, trigger="rec-save"):
        with patch("dash.callback_context", _ctx([], trigger)):
            return page.save_recurring(save_clicks, None, editing_id, amount, description, merchant,
                                       category, frequency, start or TODAY.isoformat(), end)

    def test_creates_an_item_closes_the_modal_and_signals_refresh(self):
        is_open, feedback, refresh, global_store = self.save()
        self.assertFalse(is_open)
        self.assertEqual(feedback, "")
        self.assertIn("saved_at", refresh)
        self.assertIsNotNone(global_store)
        (item,) = fetch_recurring()
        self.assertEqual((item["amount"], item["description"], item["merchant"]),
                         (800.0, "Rent", "Landlord"))

    def test_an_item_starting_today_adds_todays_expense(self):
        self.save()
        (row,) = fetch_expenses()
        self.assertEqual((row["date"], row["source"]), (TODAY.isoformat(), "recurring"))

    def test_start_date_with_a_time_part_is_accepted(self):
        self.save(start=TODAY.isoformat() + "T00:00:00")
        self.assertEqual(len(fetch_recurring()), 1)

    def test_validation_errors_keep_the_modal_open_and_show_the_message(self):
        cases = [
            (dict(amount=0), "greater than 0"),
            (dict(amount=None), "number"),
            (dict(description="  "), "Description is required"),
            (dict(category="Spaceships"), "valid category"),
            (dict(frequency="daily"), "Frequency"),
            (dict(start=None), "Start date"),
            (dict(end="2000-01-01"), "End date"),
        ]
        for overrides, message in cases:
            with self.subTest(overrides=overrides):
                kwargs = dict(overrides)
                if "start" in kwargs and kwargs["start"] is None:
                    with patch("dash.callback_context", _ctx([], "rec-save")):
                        result = page.save_recurring(1, None, None, 800.0, "Rent", "", "Housing & Utilities",
                                                     "monthly", None, None)
                else:
                    result = self.save(**kwargs)
                is_open, feedback, refresh, global_store = result
                self.assertTrue(is_open)
                self.assertIsInstance(feedback, dbc.Alert)
                self.assertEqual(feedback.color, "danger")
                self.assertIn(message, _text(feedback))
                self.assertEqual((refresh, global_store), (NO_UPDATE, NO_UPDATE))
        self.assertEqual(fetch_recurring(), [])

    def test_editing_updates_the_existing_item(self):
        rid = self.make(start="2099-01-01")
        is_open, _, refresh, _ = self.save(editing_id=rid, amount=900.0, description="Rent 2",
                                           start="2099-01-01")
        self.assertFalse(is_open)
        self.assertEqual(len(fetch_recurring()), 1)
        item = fetch_recurring_item(rid)
        self.assertEqual((item["amount"], item["description"]), (900.0, "Rent 2"))

    def test_editing_a_deleted_item_closes_and_refreshes_without_error(self):
        is_open, feedback, refresh, _ = self.save(editing_id=999)
        self.assertFalse(is_open)
        self.assertEqual(feedback, "")
        self.assertIn("saved_at", refresh)

    def test_cancel_closes_without_saving(self):
        with patch("dash.callback_context", _ctx([], "rec-cancel")):
            result = page.save_recurring(None, 1, None, 800.0, "Rent", "", "Housing & Utilities",
                                         "monthly", TODAY.isoformat(), None)
        self.assertEqual(result, (False, "", NO_UPDATE, NO_UPDATE))
        self.assertEqual(fetch_recurring(), [])

    def test_no_click_changes_nothing(self):
        self.assertEqual(self.save(save_clicks=None), (NO_UPDATE,) * 4)


# ── Pause / resume ────────────────────────────────────────────────────────────

class TestToggle(PageCase):
    def toggle(self, rid, value=1):
        with patch("dash.callback_context", _ctx([_pattern("rec-toggle", rid, value)])):
            return page.toggle_recurring([None])

    def test_pauses_an_active_item(self):
        rid = self.make(start="2099-01-01")
        refresh, global_store = self.toggle(rid)
        self.assertEqual(fetch_recurring_item(rid)["active"], 0)
        self.assertIn("toggled_at", refresh)
        self.assertIsNotNone(global_store)

    def test_resumes_a_paused_item_without_backfilling(self):
        rid = self.make(start="2000-01-01")
        pause_recurring(rid)
        self.toggle(rid)
        item = fetch_recurring_item(rid)
        self.assertEqual(item["active"], 1)
        self.assertGreaterEqual(item["next_due"], TODAY.isoformat())

    def test_ended_item_is_left_alone(self):
        rid = self.make(start=TODAY.isoformat(), end=TODAY.isoformat())
        self.assertEqual(self.toggle(rid), (NO_UPDATE, NO_UPDATE))

    def test_unknown_item_or_falsy_click_changes_nothing(self):
        self.assertEqual(self.toggle(999), (NO_UPDATE, NO_UPDATE))
        rid = self.make(start="2099-01-01")
        self.assertEqual(self.toggle(rid, value=0), (NO_UPDATE, NO_UPDATE))
        self.assertEqual(fetch_recurring_item(rid)["active"], 1)


# ── Delete ────────────────────────────────────────────────────────────────────

class TestDelete(PageCase):
    def open(self, rid, value=1):
        with patch("dash.callback_context", _ctx([_pattern("rec-delete", rid, value)])):
            return page.open_recurring_delete_modal([None])

    def confirm(self, pending, trigger="recurring-delete-confirm", confirm_clicks=1):
        with patch("dash.callback_context", _ctx([], trigger)):
            return page.confirm_delete_recurring(confirm_clicks, None, pending)

    def test_opening_names_the_item_and_stores_its_id(self):
        rid = self.make(start="2099-01-01", description="Gym")
        is_open, body, pending = self.open(rid)
        self.assertTrue(is_open)
        self.assertIn("Gym", _text(body))
        self.assertIn("stay in your history", _text(body))
        self.assertEqual(pending, rid)

    def test_unknown_item_and_falsy_click_change_nothing(self):
        self.assertEqual(self.open(999), (NO_UPDATE,) * 3)
        rid = self.make(start="2099-01-01")
        self.assertEqual(self.open(rid, value=0), (NO_UPDATE,) * 3)

    def test_confirm_deletes_the_schedule_but_keeps_generated_expenses(self):
        rid = self.make()  # due today: one generated expense
        is_open, refresh, global_store = self.confirm(rid)
        self.assertFalse(is_open)
        self.assertIn("deleted_at", refresh)
        self.assertIsNotNone(global_store)
        self.assertIsNone(fetch_recurring_item(rid))
        self.assertEqual(len(fetch_expenses()), 1)

    def test_cancel_deletes_nothing(self):
        rid = self.make(start="2099-01-01")
        with patch("dash.callback_context", _ctx([], "recurring-delete-cancel")):
            result = page.confirm_delete_recurring(None, 1, rid)
        self.assertEqual(result, (False, NO_UPDATE, NO_UPDATE))
        self.assertIsNotNone(fetch_recurring_item(rid))

    def test_confirm_without_a_pending_id_changes_nothing(self):
        rid = self.make(start="2099-01-01")
        self.assertEqual(self.confirm(None), (False, NO_UPDATE, NO_UPDATE))
        self.assertIsNotNone(fetch_recurring_item(rid))


class TestRefresh(PageCase):
    def test_refresh_redraws_summary_and_table(self):
        self.make(start="2099-01-01", description="Gym", amount=30.0)
        summary, table = page.refresh_view({"saved_at": "now"})
        self.assertIn("€30.00", _text(summary))
        self.assertIn("Gym", _text(table))


if __name__ == "__main__":
    unittest.main()
