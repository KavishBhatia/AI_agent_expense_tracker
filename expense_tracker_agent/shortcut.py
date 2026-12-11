"""Endpoint for an iOS Shortcut: POST /api/expense adds an expense from plain text.

It is protected by its own long token (Authorization: Bearer ...), not by the login cookie,
and the token opens nothing else. The text goes through the same pipeline as the chat:
Gemini first, then the backup AI, then the offline rules.
"""
import hmac
import logging
import time
from datetime import date as _date
from typing import Callable, Mapping, Optional

from flask import Flask, jsonify, request

from expense_tracker_agent import agent_bridge, fallback
from expense_tracker_agent.auth import LoginLimiter
from expense_tracker_agent.db import fetch_expenses, relabel_source
from expense_tracker_agent.metrics import METRICS

log = logging.getLogger(__name__)

API_PATH = "/api/expense"
SOURCE_APPLE_PAY = "apple_pay"
MIN_TOKEN_LENGTH = 32
MAX_TEXT_LENGTH = 500
_GEMINI_SOURCE = "ai_chat"


class ShortcutConfigError(RuntimeError):
    """API_TOKEN is set but too short to be safe."""


def _max_id() -> int:
    return max((r["id"] for r in fetch_expenses()), default=0)


def _gemini_rows_since(before: int) -> list[dict]:
    """Rows the agent saved since the snapshot (the agent tool marks them `ai_chat`)."""
    return [r for r in fetch_expenses() if r["id"] > before and r["source"] == _GEMINI_SOURCE]


def _fmt(row: dict) -> str:
    store = f"{row['merchant']} " if row.get("merchant") else ""
    return f"{store}€{row['amount']:.2f} [{row['category']}] on {row['date']}"


def add_from_text(text: str, date: Optional[str] = None) -> dict:
    """Save one expense described by `text`. Returns {"status": added|duplicate|error, "message": ...}.

    Runs alone with the agent (no chat message or other Shortcut call in between), so the rows
    that appear while it runs are this request's.
    """
    with agent_bridge.exclusive():
        return _add_from_text_exclusive(text, date)


def _add_from_text_exclusive(text: str, date: Optional[str]) -> dict:
    before = _max_id()
    prompt = f"On {date}: {text}" if date else text
    reply = ""
    try:
        with METRICS.count_ai_chat_as(SOURCE_APPLE_PAY):    # these rows are relabelled below
            reply = agent_bridge.chat_once(prompt)
    except agent_bridge.AgentStillRunning:
        return {"status": "error",
                "message": "Gemini is taking too long; check the app before adding it again."}
    except Exception as exc:  # includes a timeout; Gemini may have saved before failing
        log.warning("Gemini failed for the shortcut: %s", type(exc).__name__)
        if not _gemini_rows_since(before):
            message, saved = fallback.save_offline(text, date)
            if saved:
                return {"status": "added", "message": message}
            status = "duplicate" if "Possible duplicate" in message else "error"
            return {"status": status, "message": message}

    new_rows = _gemini_rows_since(before)
    if reply or new_rows:       # Gemini answered, or saved a row before failing
        METRICS.chat_reply("gemini")
    if new_rows:
        relabel_source([r["id"] for r in new_rows], _GEMINI_SOURCE, SOURCE_APPLE_PAY)
        return {"status": "added", "message": "Added: " + "; ".join(_fmt(r) for r in new_rows)}
    # Never pass the agent's own words on: they could contain data it should not reveal.
    if "Possible duplicate" in reply:
        return {"status": "duplicate",
                "message": "Possible duplicate: same date, merchant and amount already exist. Nothing was saved."}
    return {"status": "error", "message": "No expense was added. Send an amount and a description."}


def _bearer_token() -> str:
    header = request.headers.get("Authorization", "")
    scheme, _, value = header.partition(" ")
    return value.strip() if scheme.lower() == "bearer" else ""


def _error(message: str, status: int):
    return jsonify({"status": "error", "message": message}), status


def init_shortcut_api(server: Flask, env: Mapping[str, str],
                      clock: Callable[[], float] = time.monotonic) -> bool:
    """Add POST /api/expense. Off (404) unless API_TOKEN is set. Returns whether it is on."""
    token = env.get("API_TOKEN", "").strip()
    if token and len(token) < MIN_TOKEN_LENGTH:
        raise ShortcutConfigError(f"API_TOKEN must be at least {MIN_TOKEN_LENGTH} characters "
                                  "(create one with scripts/make_token.py)")
    limiter = LoginLimiter(clock)

    def view():
        if not token:
            return _error("not found", 404)
        address = request.remote_addr or "unknown"
        if limiter.is_locked(address):
            METRICS.shortcut_request("locked")
            return _error("too many failed attempts", 429)
        if not hmac.compare_digest(_bearer_token().encode(), token.encode()):
            limiter.record_failure(address)
            METRICS.shortcut_request("unauthorized")
            return _error("unauthorized", 401)
        limiter.reset(address)

        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            METRICS.shortcut_request("bad_request")
            return _error("send JSON like {\"text\": \"4.80 Edeka milk\"}", 400)
        text = body.get("text")
        if not isinstance(text, str) or not text.strip() or len(text.strip()) > MAX_TEXT_LENGTH:
            METRICS.shortcut_request("bad_request")
            return _error(f"text must be 1 to {MAX_TEXT_LENGTH} characters", 400)
        day = body.get("date")
        if day is not None:
            try:
                if not isinstance(day, str):
                    raise ValueError
                _date.fromisoformat(day)
            except ValueError:
                METRICS.shortcut_request("bad_request")
                return _error("date must look like 2026-12-01", 400)
        with METRICS.timed("api_expense"):
            result = add_from_text(text.strip(), day)
        METRICS.shortcut_request(result["status"])
        return jsonify(result), (422 if result["status"] == "error" else 200)

    server.add_url_rule(API_PATH, "api_expense", view, methods=["POST"])
    return bool(token)
