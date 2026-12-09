"""Time helpers.

All timestamps are stored as ISO-8601 strings in UTC, e.g.
``2026-03-31T14:22:05+00:00``. Always get the current time through
:func:`now` so tests can patch ``ledgerly.timeutil.now``.
"""

import datetime as _dt

UTC = _dt.timezone.utc


def now():
    return _dt.datetime.now(UTC).replace(microsecond=0)


def now_iso():
    return to_iso(now())


def to_iso(value):
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def parse_iso(text):
    value = _dt.datetime.fromisoformat(text)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value


def parse_date(text):
    """Parse ``YYYY-MM-DD``; raises ValueError on anything else."""
    return _dt.date.fromisoformat(text.strip())


def today():
    return now().date()
