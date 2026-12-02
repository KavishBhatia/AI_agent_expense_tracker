"""Backup expense extraction through Groq (open-weight models), used when Gemini is unavailable.

Only the user's chat message and today's date are sent. Never raises: any failure
(no key, network, HTTP error, bad reply) returns None plus a short, safe reason so
the caller can fall back to the offline rules and tell the user why.
"""
import json
import logging
import math
import os
import re
from datetime import date as _date
from typing import Optional

import httpx

from expense_tracker_agent.db import normalize_merchant
from expense_tracker_agent.offline_rules import ParsedExpense, infer_category
from expense_tracker_agent.tools import CATEGORIES

log = logging.getLogger(__name__)

PROVIDER_NAME = "Groq"
REASON_NOT_CONFIGURED = "not configured"

_URL = "https://api.groq.com/openai/v1/chat/completions"
_DEFAULT_MODEL = "openai/gpt-oss-20b"  # open-weight model; override with GROQ_MODEL
_TIMEOUT_SECONDS = 15
_MAX_DESCRIPTION = 200
_MAX_DATE_DISTANCE_DAYS = 366


def _system_prompt(today: str) -> str:
    return (
        "You extract one expense from a short user message.\n"
        f"Today's date is {today}.\n"
        "Reply with ONLY a JSON object with these keys:\n"
        '  "amount": number (required, in euros)\n'
        '  "merchant": string or null (the store or company, if any)\n'
        '  "description": string (what was bought or the purpose, short)\n'
        f'  "category": exactly one of {json.dumps(CATEGORIES)}\n'
        '  "date": "YYYY-MM-DD" (resolve words like yesterday using today\'s date; '
        "default to today)\n"
        "A number with no unit is the total amount in euros, never a quantity "
        '("5 beer" means amount 5, description "beer"; "3 coffee at Starbucks" means amount 3). '
        "Choose the category from what was bought, not from the store. "
        'If there is no amount, return {"amount": null}. No explanation, no markdown.'
    )


def _parse_amount(value) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        amount = float(value)
    elif isinstance(value, str):
        try:
            amount = float(value.strip().replace(",", "."))
        except ValueError:
            return None
    else:
        return None
    return amount if math.isfinite(amount) and amount > 0 else None


def _parse_date(value, today: _date) -> str:
    if isinstance(value, str):
        try:
            parsed = _date.fromisoformat(value.strip()[:10])
        except ValueError:
            return today.isoformat()
        if abs((parsed - today).days) <= _MAX_DATE_DISTANCE_DAYS:
            return parsed.isoformat()
    return today.isoformat()


def _validate(data, today: _date) -> Optional[ParsedExpense]:
    if not isinstance(data, dict):
        return None
    amount = _parse_amount(data.get("amount"))
    if amount is None:
        return None

    merchant = data.get("merchant")
    merchant = normalize_merchant(merchant) if isinstance(merchant, str) else None

    description = data.get("description")
    description = description.strip() if isinstance(description, str) else ""
    description = (description or merchant or "Expense")[:_MAX_DESCRIPTION]

    category = data.get("category")
    if category not in CATEGORIES:
        category = infer_category(description, merchant)

    return ParsedExpense(
        amount=amount,
        description=description,
        merchant=merchant,
        category=category,
        date=_parse_date(data.get("date"), today),
    )


def _load_json(content: str):
    content = re.sub(r"^```(?:json)?\s*", "", content.strip())
    content = re.sub(r"\s*```$", "", content)
    return json.loads(content)


def _status_reason(status: int) -> str:
    if status in (401, 403):
        return f"HTTP {status} (check GROQ_API_KEY)"
    if status == 429:
        return "HTTP 429 (rate limit)"
    return f"HTTP {status}"


def extract_expense_with_reason(
    text: str, today: Optional[_date] = None
) -> tuple[Optional[ParsedExpense], Optional[str]]:
    """Ask the backup model to extract the expense.

    Returns (expense, None) on success, or (None, reason) where reason is a short string
    that is safe to show to the user (never the key, the request or the response body).
    Blank text returns (None, None): nothing was asked, so nothing failed.
    """
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        return None, REASON_NOT_CONFIGURED
    if not (text or "").strip():
        return None, None
    today = today or _date.today()

    model = os.environ.get("GROQ_MODEL", "").strip() or _DEFAULT_MODEL
    body = {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": _system_prompt(today.isoformat())},
            {"role": "user", "content": text.strip()},
        ],
    }
    if model.startswith("openai/gpt-oss"):
        body["reasoning_effort"] = "low"  # keep the answer fast and cheap

    try:
        response = httpx.post(
            _URL,
            headers={"Authorization": f"Bearer {key}"},
            json=body,
            timeout=_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        parsed = _validate(_load_json(content), today)
        reason = None if parsed else "unusable reply"
    except httpx.HTTPStatusError as exc:
        parsed, reason = None, _status_reason(exc.response.status_code)
    except httpx.TimeoutException:
        parsed, reason = None, "timeout"
    except httpx.HTTPError:
        parsed, reason = None, "network error"
    except (ValueError, KeyError, IndexError, TypeError):
        parsed, reason = None, "unusable reply"
    except Exception:  # never let the backup path break the chat
        parsed, reason = None, "unexpected error"

    if reason:
        # Log only the reason: never the key, the request or the user's text.
        log.warning("%s backup extraction failed: %s", PROVIDER_NAME, reason)
    return parsed, reason


def extract_expense(text: str, today: Optional[_date] = None) -> Optional[ParsedExpense]:
    """Like extract_expense_with_reason but returns only the expense (None on any failure)."""
    return extract_expense_with_reason(text, today)[0]
