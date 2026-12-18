"""Parsing rules for every date and time format the fixtures use.

Nothing in this module (or the service) reads the system clock: "now" is a value
supplied by the caller of these functions, taken from ``data/meta.json``.
"""

from __future__ import annotations

import re
from datetime import date, datetime

# Strict ISO-8601 instant with an explicit offset: a `T` separator, optional seconds
# and fractional seconds, then `Z` or ±HH:MM / ±HHMM. No offset means no instant.
INSTANT_PATTERN = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:?\d{2})$"
_DAY_PATTERN = r"^\d{4}-\d{2}-\d{2}$"
_DAY_FIRST_PATTERN = r"^\d{2}/\d{2}/\d{4}$"

_INSTANT_RE = re.compile(INSTANT_PATTERN)
_DAY_RE = re.compile(_DAY_PATTERN)
_DAY_FIRST_RE = re.compile(_DAY_FIRST_PATTERN)


def parse_instant(value: str) -> datetime:
    """Parse an aware ISO-8601 timestamp. Raises ValueError for anything looser."""
    if not _INSTANT_RE.match(value):
        raise ValueError(f"not an ISO-8601 timestamp with an explicit offset: {value!r}")
    return datetime.fromisoformat(value)


def parse_day(value: str) -> date:
    """Parse a calendar day written YYYY-MM-DD. Raises ValueError otherwise."""
    if not _DAY_RE.match(value):
        raise ValueError(f"not a calendar date written YYYY-MM-DD: {value!r}")
    return date.fromisoformat(value)


def parse_log_date(value: str) -> date | None:
    """Read a progress-log date: ISO ``YYYY-MM-DD`` or day-first ``DD/MM/YYYY``.

    Day-first is the fixture convention and is never guessed as month-first. Any other
    shape, or an impossible date such as 2026-02-30, returns None so the entry can be
    left out rather than sorted or filtered on a made-up date.
    """
    try:
        if _DAY_RE.match(value):
            return date.fromisoformat(value)
        if _DAY_FIRST_RE.match(value):
            day, month, year = (int(part) for part in value.split("/"))
            return date(year, month, day)
    except ValueError:
        return None
    return None
