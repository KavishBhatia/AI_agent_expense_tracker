# tests/test_fallback.py
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import expense_tracker_agent.db as db_module
from expense_tracker_agent import backup_llm as backup_llm_module
from expense_tracker_agent import fallback
from expense_tracker_agent.db import fetch_expenses, init_db, insert_expense
from expense_tracker_agent.offline_rules import ParsedExpense


def _temp_db() -> Path:
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    f.close()
    os.unlink(f.name)
    return Path(f.name)


BACKUP_RESULT = ParsedExpense(amount=9.49, description="milk", merchant="Edeka",
                               category="Groceries", date="2026-06-10")


class FallbackCase(unittest.TestCase):
    def setUp(self):
        self.tmp_db = _temp_db()
        patcher = patch.object(db_module, "DB_PATH", self.tmp_db)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: self.tmp_db.exists() and self.tmp_db.unlink())
        init_db()

    def run_with_backup(self, result, text="€9.49 at Edeka for milk", selected_date=None,
                        reason=None):
        """Run save_offline with the backup AI mocked to return (result, reason)."""
        if result is None and reason is None:
            reason = backup_llm_module.REASON_NOT_CONFIGURED
        with patch.object(fallback.backup_llm, "extract_expense_with_reason",
                          return_value=(result, reason)) as extract:
            outcome = fallback.save_offline(text, selected_date)
        return outcome, extract


class TestBackupAiPath(FallbackCase):
    def test_saves_the_backup_result_with_backup_source(self):
        (message, saved), extract = self.run_with_backup(BACKUP_RESULT)
        self.assertTrue(saved)
        row = fetch_expenses()[0]
        self.assertEqual((row["amount"], row["merchant"], row["description"], row["category"],
                          row["date"], row["source"]),
                         (9.49, "Edeka", "milk", "Groceries", "2026-06-10", "chat_backup_ai"))
        extract.assert_called_once()
        self.assertEqual(extract.call_args.args[0], "€9.49 at Edeka for milk")

    def test_message_names_the_path_and_the_flag(self):
        (message, _), _ = self.run_with_backup(BACKUP_RESULT)
        self.assertIn("Gemini is unavailable", message)
        self.assertIn("Groq", message)
        self.assertIn("Edeka", message)
        self.assertIn("€9.49", message)
        self.assertIn("Groceries", message)
        self.assertIn("10/06/2026", message)
        self.assertIn("History", message)  # tells the user where to re-check

    def test_selected_date_overrides_the_date_from_the_backup_model(self):
        self.run_with_backup(BACKUP_RESULT, selected_date="2026-06-15")
        self.assertEqual(fetch_expenses()[0]["date"], "2026-06-15")

    def test_selected_date_is_trimmed_to_ten_characters(self):
        self.run_with_backup(BACKUP_RESULT, selected_date="2026-06-15T00:00:00")
        self.assertEqual(fetch_expenses()[0]["date"], "2026-06-15")


class TestOfflineRulesPath(FallbackCase):
    def test_used_when_the_backup_model_returns_nothing(self):
        (message, saved), _ = self.run_with_backup(
            None, text="Aldi for pink dress 12,50", selected_date="2026-06-17")
        self.assertTrue(saved)
        row = fetch_expenses()[0]
        self.assertEqual((row["amount"], row["merchant"], row["description"], row["category"],
                          row["date"], row["source"]),
                         (12.5, "Aldi", "pink dress", "Clothing & Fashion", "2026-06-17",
                          "chat_offline"))
        self.assertIn("offline rules", message)
        self.assertNotIn("Groq", message)

    def test_used_when_the_backup_call_raises_unexpectedly(self):
        with patch.object(fallback.backup_llm, "extract_expense_with_reason",
                          side_effect=RuntimeError("x")):
            message, saved = fallback.save_offline("5€ at Rossmann for shampoo", "2026-06-17")
        self.assertTrue(saved)
        self.assertEqual(fetch_expenses()[0]["source"], "chat_offline")

    def test_used_when_no_groq_key_is_configured_and_no_request_is_made(self):
        env = {k: v for k, v in os.environ.items() if k != "GROQ_API_KEY"}
        with patch.dict(os.environ, env, clear=True), \
             patch.object(fallback.backup_llm.httpx, "post") as post:
            message, saved = fallback.save_offline("5 beer at Edeka", "2026-06-17")
        post.assert_not_called()
        self.assertTrue(saved)
        row = fetch_expenses()[0]
        self.assertEqual((row["merchant"], row["description"], row["category"]),
                         ("Edeka", "beer", "Alcohol"))

    def test_text_date_is_used_when_no_date_is_selected(self):
        self.run_with_backup(None, text="3 beer on 03/04/2025")
        self.assertEqual(fetch_expenses()[0]["date"], "2025-04-03")

    def test_date_defaults_to_today_when_nothing_is_given(self):
        self.run_with_backup(None, text="3 beer")
        self.assertEqual(fetch_expenses()[0]["date"], date.today().isoformat())


class TestNothingUnderstood(FallbackCase):
    def test_returns_help_message_and_saves_nothing(self):
        (message, saved), _ = self.run_with_backup(None, text="hello there")
        self.assertFalse(saved)
        self.assertEqual(fetch_expenses(), [])
        self.assertIn("Gemini is unavailable", message)
        self.assertIn("€12.50 at Edeka", message)

    def test_blank_text_saves_nothing(self):
        (_, saved), _ = self.run_with_backup(None, text="   ")
        self.assertFalse(saved)


class TestDuplicates(FallbackCase):
    def test_duplicate_with_merchant_is_not_saved_and_is_reported(self):
        insert_expense(9.49, "Groceries", "milk", merchant="Edeka", date="2026-06-10")
        (message, saved), _ = self.run_with_backup(BACKUP_RESULT)
        self.assertFalse(saved)
        self.assertEqual(len(fetch_expenses()), 1)
        self.assertIn("duplicate", message.lower())
        self.assertIn("Nothing was saved", message)

    def test_duplicate_check_uses_the_canonical_merchant_name(self):
        insert_expense(9.49, "Groceries", "milk", merchant="Edeka", date="2026-06-10")
        lowercase = ParsedExpense(9.49, "milk", "edeka", "Groceries", "2026-06-10")
        (_, saved), _ = self.run_with_backup(lowercase)
        self.assertFalse(saved)

    def test_no_duplicate_check_without_a_merchant(self):
        insert_expense(5, "Alcohol", "beer", date="2026-06-10")
        no_merchant = ParsedExpense(5.0, "beer", None, "Alcohol", "2026-06-10")
        (_, saved), _ = self.run_with_backup(no_merchant)
        self.assertTrue(saved)
        self.assertEqual(len(fetch_expenses()), 2)

    def test_same_merchant_different_amount_or_date_is_not_a_duplicate(self):
        insert_expense(9.49, "Groceries", "milk", merchant="Edeka", date="2026-06-09")
        (_, saved), _ = self.run_with_backup(BACKUP_RESULT)
        self.assertTrue(saved)


class TestBackupFailureIsExplained(FallbackCase):
    def test_note_names_the_provider_and_the_reason_when_rules_were_used(self):
        (message, saved), _ = self.run_with_backup(
            None, text="5 beer at Edeka", selected_date="2026-06-17",
            reason="HTTP 429 (rate limit)")
        self.assertTrue(saved)
        self.assertIn("offline rules", message)
        self.assertIn("backup AI (Groq) failed", message)
        self.assertIn("HTTP 429 (rate limit)", message)

    def test_no_note_when_the_backup_ai_is_simply_not_configured(self):
        (message, _), _ = self.run_with_backup(None, text="5 beer at Edeka",
                                                selected_date="2026-06-17")
        self.assertNotIn("failed", message)
        self.assertNotIn("Groq", message)

    def test_no_note_when_the_backup_ai_succeeded(self):
        (message, _), _ = self.run_with_backup(BACKUP_RESULT)
        self.assertNotIn("failed", message)

    def test_note_is_also_shown_when_nothing_could_be_understood(self):
        (message, saved), _ = self.run_with_backup(None, text="hello there", reason="timeout")
        self.assertFalse(saved)
        self.assertIn("backup AI (Groq) failed: timeout", message)

    def test_unexpected_exception_from_the_backup_is_reported_as_a_failure(self):
        with patch.object(fallback.backup_llm, "extract_expense_with_reason",
                          side_effect=RuntimeError("x")):
            message, saved = fallback.save_offline("5 beer at Edeka", "2026-06-17")
        self.assertTrue(saved)
        self.assertIn("backup AI (Groq) failed", message)


if __name__ == "__main__":
    unittest.main()
