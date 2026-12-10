"""Save a chat expense without Gemini: backup model (Groq) first, then offline rules."""
import logging
from datetime import date as _date
from dataclasses import replace
from typing import Optional

from expense_tracker_agent import backup_llm, offline_rules
from expense_tracker_agent.metrics import METRICS
from expense_tracker_agent.db import expense_exists, insert_expense, normalize_merchant

log = logging.getLogger(__name__)

SOURCE_BACKUP_AI = "chat_backup_ai"
SOURCE_OFFLINE = "chat_offline"

_PREFIX = "⚠️ Gemini is unavailable."
_HELP = "Try a clearer format like '€12.50 at Edeka for milk' or '€5 beer'."


def _fmt_date(iso: str) -> str:
    try:
        y, m, d = iso.split("-")
        return f"{d}/{m}/{y}"
    except ValueError:
        return iso


def _describe(parsed) -> str:
    store = f"{parsed.merchant} — " if parsed.merchant else ""
    return (f"{store}{parsed.description} €{parsed.amount:.2f} "
            f"[{parsed.category}] on {_fmt_date(parsed.date)}")


def save_offline(text: str, selected_date: Optional[str] = None) -> tuple[str, bool]:
    """Understand and save a chat message while Gemini is down.

    Returns (message_for_the_user, saved). The saved row gets a source that marks it
    for re-checking once Gemini is back (see db.OFFLINE_SOURCES).
    """
    text = (text or "").strip()
    date_override = (selected_date or "")[:10] or None
    if date_override:
        try:
            if _date.fromisoformat(date_override).isoformat() != date_override:
                raise ValueError(date_override)   # '20261201' parses but is not YYYY-MM-DD
        except ValueError:
            date_override = None        # not a real date: use the text's own date, else today

    parsed = None
    reason = None
    source = SOURCE_OFFLINE
    try:
        parsed, reason = backup_llm.extract_expense_with_reason(text)
    except Exception as exc:  # should not raise; never let it break the chat
        log.warning("Backup extraction raised unexpectedly: %s", type(exc).__name__)
        reason = "unexpected error"
    # Explain a failed backup AI; stay quiet when it is simply not set up.
    note = ""
    if parsed is None and reason and reason != backup_llm.REASON_NOT_CONFIGURED:
        note = f"Note: backup AI ({backup_llm.PROVIDER_NAME}) failed: {reason}.\n"
    if parsed is not None:
        source = SOURCE_BACKUP_AI
        if date_override:
            parsed = replace(parsed, date=date_override)
    else:
        parsed = offline_rules.parse_expense_text(text, selected_date=date_override)

    if parsed is None:
        return f"{_PREFIX} I could not understand that expense. {note}{_HELP}".replace("\n", " "), False

    if parsed.merchant and expense_exists(parsed.date, parsed.merchant, parsed.amount):
        METRICS.duplicate_blocked()
        merchant = normalize_merchant(parsed.merchant)
        return (
            f"{_PREFIX} Possible duplicate: a {merchant} expense of €{parsed.amount:.2f} "
            f"already exists on {_fmt_date(parsed.date)}. Nothing was saved.",
            False,
        )

    try:
        insert_expense(
            amount=parsed.amount,
            category=parsed.category,
            description=parsed.description,
            merchant=parsed.merchant,
            date=parsed.date,
            source=source,
        )
    except ValueError as exc:       # e.g. an amount of 0 or an impossible date in the text
        return f"{_PREFIX} I could not save that expense: {exc}. Nothing was saved.", False
    METRICS.chat_reply("groq" if source == SOURCE_BACKUP_AI else "offline")
    how = (f"the backup AI ({backup_llm.PROVIDER_NAME})" if source == SOURCE_BACKUP_AI
           else "offline rules (no AI)")
    return (
        f"{_PREFIX} Saved using {how}:\n{_describe(parsed)}\n{note}"
        "Flagged for re-check: use 'Re-check with Gemini' on the History page once Gemini is back.",
        True,
    )
