"""Helper for double-click guards.

A Create/Save button clicked twice quickly sends two requests, and the app runs several threads,
so both can arrive before the first has finished. The pages therefore take a lock, look for a row
with the same content that was saved a moment ago, and only create a new one if there is none.
The check looks at the stored rows (not at memory), so it also holds across restarts and in tests
that use a fresh database.
"""
from datetime import datetime, timezone


def _naive_utc(moment: datetime) -> datetime:
    # a naive value is taken as local time, like datetime.now()
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def is_recent(timestamp: str, seconds: float, now: datetime | None = None) -> bool:
    """True if `timestamp` (ISO text as stored by the app) is less than `seconds` before now.

    A timestamp in the future is not recent. A timezone-aware stored value is compared correctly
    against a naive "now" (and vice versa) instead of raising."""
    if not timestamp or seconds <= 0:
        return False
    try:
        saved = datetime.fromisoformat(str(timestamp))
    except ValueError:
        return False
    now = now or datetime.now()
    try:
        if saved.tzinfo is not None or now.tzinfo is not None:
            saved, now = _naive_utc(saved), _naive_utc(now)
        age = (now - saved).total_seconds()
    except (ValueError, OverflowError):      # e.g. a year-1 timestamp that cannot be converted
        return False
    return 0 <= age < seconds
