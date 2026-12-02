# tests/test_backup_llm.py
import json
import logging
import os
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

import httpx

from expense_tracker_agent import backup_llm
from expense_tracker_agent.offline_rules import ParsedExpense
from expense_tracker_agent.tools import CATEGORIES

TODAY = date(2026, 6, 17)
KEY = "test-groq-key-123"


def _response(content, status=200):
    """A fake httpx response whose chat-completions content is `content` (str or dict)."""
    if not isinstance(content, str):
        content = json.dumps(content)
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = {"choices": [{"message": {"content": content}}]}
    if status >= 400:
        resp.raise_for_status.side_effect = httpx.HTTPStatusError(
            "boom", request=MagicMock(), response=resp)
    return resp


GOOD = {"amount": 9.49, "merchant": "Edeka", "description": "milk",
        "category": "Groceries", "date": "2026-06-17"}


class BackupLlmCase(unittest.TestCase):
    def setUp(self):
        patcher = patch.dict(os.environ, {"GROQ_API_KEY": KEY}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("GROQ_MODEL", None)

    def extract(self, content, text="€9.49 at Edeka for milk", status=200):
        with patch.object(backup_llm.httpx, "post", return_value=_response(content, status)) as post:
            result = backup_llm.extract_expense(text, today=TODAY)
        return result, post


class TestSuccess(BackupLlmCase):
    def test_returns_parsed_expense(self):
        result, _ = self.extract(GOOD)
        self.assertEqual(result, ParsedExpense(
            amount=9.49, description="milk", merchant="Edeka", category="Groceries",
            date="2026-06-17"))

    def test_reply_wrapped_in_code_fences_is_accepted(self):
        result, _ = self.extract("```json\n" + json.dumps(GOOD) + "\n```")
        self.assertEqual(result.amount, 9.49)

    def test_merchant_is_normalised_to_canonical_name(self):
        result, _ = self.extract({**GOOD, "merchant": "EDEKA"})
        self.assertEqual(result.merchant, "Edeka")

    def test_blank_or_missing_merchant_becomes_none(self):
        for merchant in ("", "   ", None):
            result, _ = self.extract({**GOOD, "merchant": merchant})
            self.assertIsNone(result.merchant, repr(merchant))

    def test_numeric_string_amount_is_accepted(self):
        result, _ = self.extract({**GOOD, "amount": "9,49"})
        self.assertEqual(result.amount, 9.49)


class TestValidation(BackupLlmCase):
    def test_unknown_category_is_replaced_by_the_offline_rules(self):
        result, _ = self.extract({**GOOD, "category": "Snacks!", "description": "beer"})
        self.assertEqual(result.category, "Alcohol")
        self.assertIn(result.category, CATEGORIES)

    def test_missing_category_is_inferred_offline(self):
        data = {k: v for k, v in GOOD.items() if k != "category"}
        result, _ = self.extract(data)
        self.assertIn(result.category, CATEGORIES)

    def test_invalid_amount_returns_none(self):
        for amount in (0, -5, None, "abc", True, float("inf"), "", [1]):
            result, _ = self.extract({**GOOD, "amount": amount})
            self.assertIsNone(result, repr(amount))

    def test_invalid_date_falls_back_to_today(self):
        for bad in ("not-a-date", "2026-13-45", None, "", 20260617):
            result, _ = self.extract({**GOOD, "date": bad})
            self.assertEqual(result.date, "2026-06-17", repr(bad))

    def test_implausible_date_far_from_today_falls_back_to_today(self):
        result, _ = self.extract({**GOOD, "date": "1999-01-01"})
        self.assertEqual(result.date, "2026-06-17")

    def test_nearby_past_date_is_kept(self):
        result, _ = self.extract({**GOOD, "date": "2026-06-10"})
        self.assertEqual(result.date, "2026-06-10")

    def test_date_with_time_is_trimmed(self):
        result, _ = self.extract({**GOOD, "date": "2026-06-10T12:00:00"})
        self.assertEqual(result.date, "2026-06-10")

    def test_empty_description_falls_back_to_merchant_then_expense(self):
        result, _ = self.extract({**GOOD, "description": ""})
        self.assertEqual(result.description, "Edeka")
        result, _ = self.extract({**GOOD, "description": "", "merchant": None})
        self.assertEqual(result.description, "Expense")

    def test_overlong_description_is_truncated(self):
        result, _ = self.extract({**GOOD, "description": "x" * 1000})
        self.assertLessEqual(len(result.description), 200)

    def test_non_object_json_returns_none(self):
        for content in ('[1, 2]', '"text"', "42", "null"):
            result, _ = self.extract(content)
            self.assertIsNone(result, content)

    def test_invalid_json_returns_none(self):
        result, _ = self.extract("Sorry, I cannot help with that.")
        self.assertIsNone(result)

    def test_unexpected_response_shape_returns_none(self):
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"error": "weird"}
        with patch.object(backup_llm.httpx, "post", return_value=resp):
            self.assertIsNone(backup_llm.extract_expense("5 beer", today=TODAY))


class TestFailureModes(BackupLlmCase):
    def test_missing_key_returns_none_without_any_request(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": ""}), \
             patch.object(backup_llm.httpx, "post") as post:
            self.assertIsNone(backup_llm.extract_expense("5 beer", today=TODAY))
        post.assert_not_called()

    def test_unset_key_returns_none_without_any_request(self):
        env = {k: v for k, v in os.environ.items() if k != "GROQ_API_KEY"}
        with patch.dict(os.environ, env, clear=True), \
             patch.object(backup_llm.httpx, "post") as post:
            self.assertIsNone(backup_llm.extract_expense("5 beer", today=TODAY))
        post.assert_not_called()

    def test_http_errors_return_none(self):
        for status in (400, 401, 429, 500, 503):
            result, _ = self.extract(GOOD, status=status)
            self.assertIsNone(result, status)

    def test_transport_errors_return_none(self):
        for exc in (httpx.ConnectError("down"), httpx.ReadTimeout("slow"),
                    httpx.ConnectTimeout("slow"), RuntimeError("anything")):
            with patch.object(backup_llm.httpx, "post", side_effect=exc):
                self.assertIsNone(backup_llm.extract_expense("5 beer", today=TODAY), repr(exc))

    def test_empty_text_returns_none_without_any_request(self):
        with patch.object(backup_llm.httpx, "post") as post:
            self.assertIsNone(backup_llm.extract_expense("   ", today=TODAY))
        post.assert_not_called()

    def test_failure_log_never_contains_key_or_expense_text(self):
        with self.assertLogs(backup_llm.log, level=logging.WARNING) as logs, \
             patch.object(backup_llm.httpx, "post", side_effect=httpx.ConnectError("down")):
            backup_llm.extract_expense("secret salary 5000", today=TODAY)
        output = "\n".join(logs.output)
        self.assertNotIn(KEY, output)
        self.assertNotIn("salary", output)


class TestRequest(BackupLlmCase):
    def test_posts_to_groq_chat_completions_with_bearer_key_and_timeout(self):
        _, post = self.extract(GOOD)
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(kwargs["headers"]["Authorization"], f"Bearer {KEY}")
        self.assertLessEqual(kwargs["timeout"], 20)

    def test_default_model_is_an_open_gpt_oss_model_in_json_mode(self):
        _, post = self.extract(GOOD)
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["model"], "openai/gpt-oss-20b")
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(body["temperature"], 0)

    def test_reasoning_effort_is_low_for_gpt_oss_models_only(self):
        _, post = self.extract(GOOD)
        self.assertEqual(post.call_args.kwargs["json"]["reasoning_effort"], "low")
        with patch.dict(os.environ, {"GROQ_MODEL": "some-other/model"}):
            _, post = self.extract(GOOD)
        self.assertNotIn("reasoning_effort", post.call_args.kwargs["json"])

    def test_model_can_be_overridden_by_env(self):
        with patch.dict(os.environ, {"GROQ_MODEL": "openai/gpt-oss-120b"}):
            _, post = self.extract(GOOD)
        self.assertEqual(post.call_args.kwargs["json"]["model"], "openai/gpt-oss-120b")

    def test_system_prompt_lists_categories_and_todays_date(self):
        _, post = self.extract(GOOD)
        system = post.call_args.kwargs["json"]["messages"][0]
        self.assertEqual(system["role"], "system")
        for category in CATEGORIES:
            self.assertIn(category, system["content"])
        self.assertIn("2026-06-17", system["content"])

    def test_system_prompt_says_a_bare_number_is_the_amount_not_a_quantity(self):
        # Regression: the model read "5 beer" as 5 beers and returned amount null.
        _, post = self.extract(GOOD)
        content = post.call_args.kwargs["json"]["messages"][0]["content"]
        self.assertIn("never a quantity", content)
        self.assertIn("5 beer", content)

    def test_only_the_user_text_is_sent_as_user_content(self):
        _, post = self.extract(GOOD, text="€9.49 at Edeka for milk")
        messages = post.call_args.kwargs["json"]["messages"]
        self.assertEqual(messages[-1], {"role": "user", "content": "€9.49 at Edeka for milk"})
        self.assertEqual(len(messages), 2)  # system + user, nothing else (no database content)


class TestFailureReasons(BackupLlmCase):
    """extract_expense_with_reason tells the user WHY the backup AI was not used."""

    def reason_for(self, content=GOOD, status=200, side_effect=None):
        kwargs = {"side_effect": side_effect} if side_effect else {"return_value": _response(content, status)}
        with patch.object(backup_llm.httpx, "post", **kwargs):
            return backup_llm.extract_expense_with_reason("5 beer", today=TODAY)

    def test_success_has_no_reason(self):
        result, reason = self.reason_for()
        self.assertIsNotNone(result)
        self.assertIsNone(reason)

    def test_not_configured_when_no_key(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": ""}):
            result, reason = backup_llm.extract_expense_with_reason("5 beer", today=TODAY)
        self.assertIsNone(result)
        self.assertEqual(reason, backup_llm.REASON_NOT_CONFIGURED)

    def test_blank_text_is_not_a_failure(self):
        self.assertEqual(backup_llm.extract_expense_with_reason("  ", today=TODAY), (None, None))

    def test_http_status_is_reported_with_a_hint(self):
        _, reason = self.reason_for(status=429)
        self.assertIn("429", reason)
        self.assertIn("rate limit", reason.lower())
        _, reason = self.reason_for(status=401)
        self.assertIn("401", reason)
        self.assertIn("GROQ_API_KEY", reason)
        _, reason = self.reason_for(status=503)
        self.assertEqual(reason, "HTTP 503")

    def test_timeout_and_network_errors(self):
        _, reason = self.reason_for(side_effect=httpx.ReadTimeout("slow"))
        self.assertEqual(reason, "timeout")
        _, reason = self.reason_for(side_effect=httpx.ConnectError("down"))
        self.assertEqual(reason, "network error")

    def test_unusable_replies(self):
        for content in ("not json", {**GOOD, "amount": None}, "[1]"):
            _, reason = self.reason_for(content=content)
            self.assertEqual(reason, "unusable reply", repr(content))

    def test_reason_never_contains_the_key_or_response_body(self):
        resp = _response(GOOD, status=429)
        resp.text = f"secret body {KEY}"
        with patch.object(backup_llm.httpx, "post", return_value=resp):
            _, reason = backup_llm.extract_expense_with_reason("5 beer", today=TODAY)
        self.assertNotIn(KEY, reason)
        self.assertNotIn("secret", reason)

    def test_failure_log_contains_the_status_but_never_the_key_or_text(self):
        with self.assertLogs(backup_llm.log, level=logging.WARNING) as logs:
            self.reason_for(status=429)
        output = "\n".join(logs.output)
        self.assertIn("429", output)
        self.assertNotIn(KEY, output)

    def test_extract_expense_still_returns_just_the_expense(self):
        with patch.object(backup_llm.httpx, "post", return_value=_response(GOOD)):
            self.assertEqual(backup_llm.extract_expense("5 beer", today=TODAY).amount, 9.49)


if __name__ == "__main__":
    unittest.main()
