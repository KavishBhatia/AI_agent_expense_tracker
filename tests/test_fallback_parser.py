# tests/test_fallback_parser.py
"""Chat fallback wiring on the Add Expense page.

The parsing itself is covered in tests/test_offline_rules.py, the backup model in
tests/test_backup_llm.py and the save logic in tests/test_fallback.py.
"""
import re
import unittest
from unittest.mock import patch

import dash

from pages.add_expense import handle_chat_response


class TestPrefixStripping(unittest.TestCase):
    """The page strips the "On YYYY-MM-DD: " prefix before handing text to the fallback."""

    def test_date_prefix_is_stripped(self):
        agent_text = "On 2026-06-17: 1.55 beer"
        stripped = re.sub(r"^On \d{4}-\d{2}-\d{2}: ", "", agent_text)
        self.assertEqual(stripped, "1.55 beer")

    def test_strip_regex_is_anchored(self):
        """Strip regex must only remove the prefix, not affect mid-string dates."""
        text = "1.55 beer On 2026-06-17"
        stripped = re.sub(r"^On \d{4}-\d{2}-\d{2}: ", "", text)
        self.assertEqual(stripped, text)


class TestHandleChatResponse(unittest.TestCase):
    def test_idle_pending_data_returns_no_update(self):
        result = handle_chat_response({"status": "idle"}, [])
        self.assertEqual(result, (dash.no_update,) * 6)

    def test_fallback_receives_the_stripped_text_and_the_selected_date(self):
        with patch("pages.add_expense.agent_bridge.chat", side_effect=RuntimeError("down")), \
             patch("pages.add_expense.fetch_expenses", return_value=[]), \
             patch("pages.add_expense.fallback.save_offline",
                   return_value=("saved msg", True)) as save:
            result = handle_chat_response(
                {"agent_text": "On 2026-06-17: 1.55 beer", "selected_date": "2026-06-17"}, [])
        save.assert_called_once_with("1.55 beer", "2026-06-17")
        self.assertEqual(result[1][-1], {"role": "agent", "text": "saved msg"})


if __name__ == "__main__":
    unittest.main()
