# tests/test_history_recheck.py
"""Flagging and re-checking expenses that were saved while Gemini was unavailable."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import dash

import expense_tracker_agent.db as db_module
from expense_tracker_agent.categoriser import ClassificationError
from expense_tracker_agent.db import (
    OFFLINE_SOURCES,
    SOURCE_AI_RECHECKED,
    SOURCE_REVIEWED,
    delete_expense,
    fetch_expense,
    init_db,
    insert_expense,
)
from pages import history

NO_UPDATE = dash.no_update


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
        if getattr(node, "id", None):
            found.append(node.id)
        _ids(getattr(node, "children", None), found)
    return found


class RecheckCase(unittest.TestCase):
    def setUp(self):
        self.tmp_db = _temp_db()
        patcher = patch.object(db_module, "DB_PATH", self.tmp_db)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: self.tmp_db.exists() and self.tmp_db.unlink())
        init_db()

    def flagged(self, description="pink dress", merchant="Aldi", category="Miscellaneous",
                source="chat_offline"):
        return insert_expense(12.5, category, description, merchant=merchant,
                              date="2026-06-10", source=source)


class TestLayout(unittest.TestCase):
    def test_layout_has_the_recheck_controls(self):
        ids = _ids(history.layout)
        for needed in ("offline-recheck-alert", "offline-recheck-text", "recheck-offline-btn",
                       "offline-recheck-feedback", "history-recheck-store"):
            self.assertIn(needed, ids)


class TestNotice(RecheckCase):
    def _call(self):
        return history.update_recheck_notice(None, None, None, None)

    def test_hidden_when_nothing_is_flagged(self):
        insert_expense(1, "Groceries", "x", date="2026-06-01", source="ai_chat")
        insert_expense(1, "Groceries", "y", date="2026-06-01", source="manual")
        self.assertEqual(self._call(), (False, ""))

    def test_shown_with_count_and_plural(self):
        self.flagged()
        self.flagged(description="beer", merchant="Edeka", source="chat_backup_ai")
        is_open, text = self._call()
        self.assertTrue(is_open)
        self.assertIn("2 expenses", text)
        self.assertIn("without Gemini", text)

    def test_singular_wording(self):
        self.flagged()
        self.assertIn("1 expense ", self._call()[1] + " ")
        self.assertNotIn("1 expenses", self._call()[1])

    def test_soft_deleted_flagged_expenses_are_not_counted(self):
        eid = self.flagged()
        delete_expense(eid)
        self.assertEqual(self._call(), (False, ""))


class TestRecheck(RecheckCase):
    def _run(self, categories=None, error=None, n_clicks=1):
        with patch.object(history, "classify_expenses") as classify:
            if error:
                classify.side_effect = error
            else:
                classify.return_value = categories
            result = history.recheck_offline_expenses(n_clicks)
        return result, classify

    def test_no_clicks_changes_nothing(self):
        self.assertEqual(self._run(n_clicks=0)[0], (NO_UPDATE, NO_UPDATE))

    def test_nothing_flagged_says_so_and_does_not_call_gemini(self):
        (alert, store), classify = self._run(categories=[])
        classify.assert_not_called()
        self.assertEqual(alert.color, "info")
        self.assertEqual(store, NO_UPDATE)

    def test_updates_category_and_clears_the_flag(self):
        a = self.flagged("pink dress", "Aldi")
        b = self.flagged("beer", "Edeka", source="chat_backup_ai")
        (alert, store), _ = self._run(categories=["Clothing & Fashion", "Alcohol"])
        self.assertEqual((fetch_expense(a)["category"], fetch_expense(a)["source"]),
                         ("Clothing & Fashion", SOURCE_AI_RECHECKED))
        self.assertEqual((fetch_expense(b)["category"], fetch_expense(b)["source"]),
                         ("Alcohol", SOURCE_AI_RECHECKED))
        self.assertEqual(alert.color, "success")
        self.assertIn("2 expenses", _text(alert))
        self.assertIn("rechecked_at", store)
        self.assertNotIn(fetch_expense(a)["source"], OFFLINE_SOURCES)

    def test_uses_strict_mode_and_sends_only_description_and_merchant_of_flagged_rows(self):
        self.flagged("pink dress", "Aldi")
        self.flagged("beer", None)
        other = insert_expense(3, "Groceries", "untouched", merchant="Lidl",
                               date="2026-06-01", source="manual")
        _, classify = self._run(categories=["Clothing & Fashion", "Alcohol"])
        args, kwargs = classify.call_args
        self.assertEqual(args[0], [{"description": "pink dress", "merchant": "Aldi"},
                                   {"description": "beer", "merchant": ""}])
        self.assertTrue(kwargs.get("strict"))
        self.assertIs(kwargs.get("use_rules"), False)  # Gemini decides, not a store rule
        self.assertEqual(fetch_expense(other)["source"], "manual")

    def test_gemini_still_down_changes_nothing_and_says_so(self):
        eid = self.flagged("pink dress", "Aldi", category="Clothing & Fashion")
        (alert, store), _ = self._run(error=ClassificationError("down"))
        row = fetch_expense(eid)
        self.assertEqual((row["category"], row["source"]), ("Clothing & Fashion", "chat_offline"))
        self.assertEqual(alert.color, "warning")
        self.assertIn("Could not re-check with Gemini", _text(alert))
        self.assertIn("Nothing was changed", _text(alert))
        self.assertNotIn("still unavailable", _text(alert))  # Gemini may have answered, just badly
        self.assertEqual(store, NO_UPDATE)

    def test_a_store_rule_does_not_override_what_was_bought(self):
        """End to end: 'pink dress' at Aldi was Clothing offline; the Aldi rule must not turn
        it into Groceries. Gemini's answer for the description decides."""
        eid = self.flagged("pink dress", "Aldi", category="Clothing & Fashion")
        genai_mock = MagicMock()
        genai_mock.Client.return_value.models.generate_content.return_value = MagicMock(
            text=json.dumps(["Clothing & Fashion"]))
        with patch("expense_tracker_agent.categoriser.genai", genai_mock):
            alert, _ = history.recheck_offline_expenses(1)
        row = fetch_expense(eid)
        self.assertEqual((row["category"], row["source"]), ("Clothing & Fashion", SOURCE_AI_RECHECKED))
        genai_mock.Client.return_value.models.generate_content.assert_called_once()
        self.assertEqual(alert.color, "success")

    def test_unknown_category_from_gemini_changes_nothing(self):
        """End to end through the real classifier: a reply with an invented category is rejected."""
        eid = self.flagged("pink dress", "Aldi", category="Clothing & Fashion")
        genai_mock = MagicMock()
        genai_mock.Client.return_value.models.generate_content.return_value = MagicMock(
            text=json.dumps(["Spaceships"]))
        with patch("expense_tracker_agent.categoriser.genai", genai_mock):
            alert, store = history.recheck_offline_expenses(1)
        row = fetch_expense(eid)
        self.assertEqual((row["category"], row["source"]), ("Clothing & Fashion", "chat_offline"))
        self.assertEqual(alert.color, "warning")
        self.assertIn("Could not re-check with Gemini", _text(alert))
        self.assertEqual(store, NO_UPDATE)

    def test_other_rows_are_never_touched(self):
        manual = insert_expense(3, "Groceries", "x", merchant="Lidl", date="2026-06-01",
                                source="manual")
        self.flagged()
        self._run(categories=["Gifts"])
        row = fetch_expense(manual)
        self.assertEqual((row["category"], row["source"]), ("Groceries", "manual"))

    def test_after_recheck_the_notice_is_hidden(self):
        self.flagged()
        self._run(categories=["Gifts"])
        self.assertEqual(history.update_recheck_notice(None, None, None, None), (False, ""))

    def test_singular_message(self):
        self.flagged()
        (alert, _), _ = self._run(categories=["Gifts"])
        self.assertIn("1 expense ", _text(alert) + " ")
        self.assertNotIn("1 expenses", _text(alert))


class TestManualEditsMarkExpensesAsReviewed(RecheckCase):
    """A user's own edit must never be overwritten by a later re-check."""

    def _inline(self, eid, value):
        trig = {"prop_id": json.dumps({"type": "hist-cat-select", "index": eid},
                                      separators=(",", ":")) + ".value", "value": value}
        ctx = SimpleNamespace(triggered=[trig], triggered_id=None)
        with patch("dash.callback_context", ctx):
            history.update_category_inline([value])

    def _save_edit(self, eid, category="Gifts"):
        ctx = SimpleNamespace(triggered=[], triggered_id="edit-e-save")
        with patch("dash.callback_context", ctx):
            return history.save_edit_expense(1, None, eid, 20.0, "Aldi", category, "new", "2026-06-11")

    def test_inline_category_change_marks_flagged_expense_reviewed(self):
        eid = self.flagged()
        self._inline(eid, "Gifts")
        row = fetch_expense(eid)
        self.assertEqual((row["category"], row["source"]), ("Gifts", SOURCE_REVIEWED))

    def test_inline_change_on_a_normal_expense_keeps_its_source(self):
        eid = insert_expense(5, "Groceries", "x", date="2026-06-01", source="ai_chat")
        self._inline(eid, "Gifts")
        self.assertEqual(fetch_expense(eid)["source"], "ai_chat")

    def test_edit_modal_save_marks_flagged_expense_reviewed(self):
        eid = self.flagged()
        self._save_edit(eid)
        self.assertEqual(fetch_expense(eid)["source"], SOURCE_REVIEWED)

    def test_failed_validation_does_not_mark_reviewed(self):
        eid = self.flagged()
        ctx = SimpleNamespace(triggered=[], triggered_id="edit-e-save")
        with patch("dash.callback_context", ctx):
            history.save_edit_expense(1, None, eid, 0, "Aldi", "Gifts", "new", "2026-06-11")
        self.assertEqual(fetch_expense(eid)["source"], "chat_offline")

    def test_edit_modal_save_on_a_normal_expense_keeps_its_source(self):
        eid = insert_expense(5, "Groceries", "x", date="2026-06-01", source="csv_import")
        self._save_edit(eid)
        self.assertEqual(fetch_expense(eid)["source"], "csv_import")

    def test_reviewed_expense_is_skipped_by_a_later_recheck(self):
        eid = self.flagged()
        self._inline(eid, "Gifts")
        with patch.object(history, "classify_expenses") as classify:
            result = history.recheck_offline_expenses(1)
        classify.assert_not_called()
        self.assertEqual(fetch_expense(eid)["category"], "Gifts")
        self.assertEqual(result[0].color, "info")


if __name__ == "__main__":
    unittest.main()
