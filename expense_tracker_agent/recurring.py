"""Recurring expenses: schedule math, catch-up generation and the monthly cost summary.

A recurring item has an anchor (`start_date`) that defines its schedule: the weekday
(weekly), the day of the month (monthly, clamped to the last day of shorter months) or
the month and day (yearly). Occurrences are always computed from the anchor, never by
adding to the previous date, so a monthly item on the 31st goes Jan 31 -> Feb 28 -> Mar 31
without drifting to the 28th.

An item never back-fills: its first expense is the first occurrence on or after the day it
is created, edited or resumed. Occurrences that fall due while the app is not running are
generated on the next start (catch-up). Generation is idempotent (see the unique index in
db.init_db), and a deleted occurrence is never regenerated.
"""
import calendar
import logging
import math
import threading
from datetime import date, timedelta
from typing import Optional

from expense_tracker_agent.db import (
    fetch_expenses,
    fetch_recurring,
    fetch_recurring_item,
    insert_recurring,
    insert_recurring_occurrence,
    set_recurring_active,
    set_recurring_next_due,
    update_recurring,
)
from expense_tracker_agent.tools import CATEGORIES

log = logging.getLogger(__name__)

FREQUENCIES = ("weekly", "monthly", "yearly")
MAX_OCCURRENCES_PER_RUN = 400  # safety cap per item per run; the next run continues

_lock = threading.Lock()
_last_run: Optional[date] = None


# ── Schedule math ─────────────────────────────────────────────────────────────

def _check_frequency(frequency: str) -> None:
    if frequency not in FREQUENCIES:
        raise ValueError(f"Frequency must be one of {', '.join(FREQUENCIES)}.")


def _clamped(year: int, month: int, day: int) -> date:
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _add_months(anchor: date, months: int) -> date:
    year, month0 = divmod(anchor.year * 12 + anchor.month - 1 + months, 12)
    return _clamped(year, month0 + 1, anchor.day)


def occurrence_on_or_after(anchor: date, frequency: str, day: date) -> date:
    """First scheduled date that is `day` or later (never earlier than the anchor)."""
    _check_frequency(frequency)
    if day <= anchor:
        return anchor
    if frequency == "weekly":
        weeks = math.ceil((day - anchor).days / 7)
        return anchor + timedelta(days=7 * weeks)
    if frequency == "monthly":
        months = (day.year - anchor.year) * 12 + day.month - anchor.month
        candidate = _add_months(anchor, months)
        return candidate if candidate >= day else _add_months(anchor, months + 1)
    years = day.year - anchor.year
    candidate = _clamped(anchor.year + years, anchor.month, anchor.day)
    return candidate if candidate >= day else _clamped(anchor.year + years + 1, anchor.month, anchor.day)


def next_occurrence(anchor: date, frequency: str, after: date) -> date:
    """First scheduled date strictly after `after`."""
    return occurrence_on_or_after(anchor, frequency, after + timedelta(days=1))


def start_schedule(start: date, frequency: str, today: date) -> date:
    """First due date for an item created, edited or resumed today: never in the past."""
    return occurrence_on_or_after(start, frequency, today)


def monthly_equivalent(amount: float, frequency: str) -> float:
    """What the item costs per month: weekly x 52/12, yearly / 12."""
    _check_frequency(frequency)
    if frequency == "weekly":
        return amount * 52 / 12
    if frequency == "yearly":
        return amount / 12
    return amount


def status(item: dict) -> str:
    """'Paused', 'Ended' (nothing left to generate) or 'Active'."""
    if not item["active"]:
        return "Paused"
    if item.get("end_date") and item["next_due"] > item["end_date"]:
        return "Ended"
    return "Active"


# ── Validation ────────────────────────────────────────────────────────────────

def _parse_date(value, label: str) -> date:
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        raise ValueError(f"{label} must be a valid date.") from None


def _validate(amount, category, description, frequency, start_date, end_date):
    """Return cleaned (amount, description, start, end); raise ValueError with a user message."""
    if isinstance(amount, bool):
        raise ValueError("Amount must be a number.")
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        raise ValueError("Amount must be a number.") from None
    if not math.isfinite(amount) or amount <= 0:
        raise ValueError("Amount must be greater than 0.")
    description = (description or "").strip()
    if not description:
        raise ValueError("Description is required.")
    if category not in CATEGORIES:
        raise ValueError("Please choose a valid category.")
    _check_frequency(frequency)
    start = _parse_date(start_date, "Start date")
    end = None
    if end_date not in (None, ""):
        end = _parse_date(end_date, "End date")
        if end < start:
            raise ValueError("End date cannot be before the start date.")
    return amount, description, start, end


def _clean_merchant(merchant) -> Optional[str]:
    return (merchant or "").strip() or None


# ── Creating, editing, pausing ────────────────────────────────────────────────

def create_recurring(amount, category, description, merchant, frequency, start_date,
                     end_date=None, today: Optional[date] = None) -> int:
    """Create a recurring item (no back-fill) and add today's expense if it is due today."""
    today = today or date.today()
    amount, description, start, end = _validate(
        amount, category, description, frequency, start_date, end_date)
    rid = insert_recurring(
        amount, category, description, _clean_merchant(merchant), frequency,
        start.isoformat(), end.isoformat() if end else None,
        start_schedule(start, frequency, today).isoformat(),
    )
    generate_due_recurring(today)
    return rid


def update_recurring_item(recurring_id, amount, category, description, merchant, frequency,
                          start_date, end_date, today: Optional[date] = None) -> bool:
    """Edit an item. Amount/description/category changes only affect future occurrences;
    changing the frequency or start date, or the end date of an item that had already ended,
    recomputes the next due date from today (no back-fill)."""
    today = today or date.today()
    current = fetch_recurring_item(recurring_id)
    if current is None:
        return False
    amount, description, start, end = _validate(
        amount, category, description, frequency, start_date, end_date)
    end_iso = end.isoformat() if end else None
    # An item that had already ended (its next_due is past its end date) and gets a different
    # end date resumes with the next future occurrence; keeping next_due would back-fill every
    # month since it ended. An item that is still active keeps next_due so pending catch-up
    # (occurrences that fell due while the app was closed) is not lost.
    was_ended = bool(current["end_date"]) and current["next_due"] > current["end_date"]
    reanchor = was_ended and end_iso != current["end_date"]
    if (frequency == current["frequency"] and start.isoformat() == current["start_date"]
            and not reanchor):
        next_due = current["next_due"]
    else:
        next_due = start_schedule(start, frequency, today).isoformat()
    update_recurring(
        recurring_id, amount, category, description, _clean_merchant(merchant), frequency,
        start.isoformat(), end_iso, next_due,
    )
    generate_due_recurring(today)
    return True


def pause_recurring(recurring_id: int) -> None:
    set_recurring_active(recurring_id, False)


def resume_recurring(recurring_id: int, today: Optional[date] = None) -> bool:
    """Resume without back-filling the paused period."""
    today = today or date.today()
    item = fetch_recurring_item(recurring_id)
    if item is None:
        return False
    next_due = start_schedule(date.fromisoformat(item["start_date"]), item["frequency"], today)
    set_recurring_active(recurring_id, True, next_due.isoformat())
    generate_due_recurring(today)
    return True


# ── Generation ────────────────────────────────────────────────────────────────

def generate_due_recurring(today: Optional[date] = None) -> int:
    """Add every occurrence that is due up to `today` (catch-up). Returns how many were added."""
    today = today or date.today()
    added = 0
    for item in fetch_recurring():
        if not item["active"]:
            continue
        anchor = date.fromisoformat(item["start_date"])
        start_due = due = date.fromisoformat(item["next_due"])
        end = date.fromisoformat(item["end_date"]) if item["end_date"] else None
        generated = 0
        while due <= today and (end is None or due <= end) and generated < MAX_OCCURRENCES_PER_RUN:
            if insert_recurring_occurrence(
                item["id"], item["amount"], item["category"], item["description"],
                item["merchant"], due.isoformat(),
            ):
                added += 1
            due = next_occurrence(anchor, item["frequency"], due)
            generated += 1
        if due != start_due:
            set_recurring_next_due(item["id"], due.isoformat())
    return added


def ensure_generated_today(today: Optional[date] = None) -> int:
    """Run the catch-up at most once per calendar day per process; never raises.

    Cheap enough to call on every request: the first request after start-up, or after
    midnight in a long-running app, does the work. A failure is logged and retried on the
    next call.
    """
    global _last_run
    today = today or date.today()
    with _lock:
        if _last_run == today:
            return 0
        try:
            added = generate_due_recurring(today)
        except Exception as exc:  # never break a page load because of this
            log.warning("Recurring expense generation failed: %s", type(exc).__name__)
            return 0
        _last_run = today
        return added


# ── Summary ───────────────────────────────────────────────────────────────────

def summary(today: Optional[date] = None) -> dict:
    """Normalised monthly cost of the active items plus this month's real spending."""
    today = today or date.today()
    active = [i for i in fetch_recurring() if status(i) == "Active"]
    by_category: dict[str, float] = {}
    monthly_total = 0.0
    for item in active:
        monthly = monthly_equivalent(item["amount"], item["frequency"])
        monthly_total += monthly
        by_category[item["category"]] = by_category.get(item["category"], 0.0) + monthly

    month_start = today.replace(day=1)
    rows = fetch_expenses(month_start.isoformat(), today.isoformat())
    return {
        "monthly_total": monthly_total,
        "by_category": by_category,
        "active_count": len(active),
        "spent_this_month": sum(r["amount"] for r in rows),
        "recurring_this_month": sum(r["amount"] for r in rows if r.get("source") == "recurring"),
        "month_start": month_start.isoformat(),
    }
