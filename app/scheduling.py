"""Session chronology. Instants are compared; date strings never are."""

from __future__ import annotations

from datetime import datetime, timedelta

from .records import Session
from .timeutil import parse_instant


def start_of(session: Session) -> datetime:
    return parse_instant(session.start)


def end_of(session: Session) -> datetime:
    return start_of(session) + timedelta(minutes=session.duration_min)


def has_started(session: Session, now: datetime) -> bool:
    """True from the session's start instant onwards, however long it runs.

    ``start == now`` counts as started. The boundary is the start, not the end: once a
    session has begun it is no longer something to wait for, attend later or move.
    """
    return start_of(session) <= now


def effective_status(session: Session, now: datetime) -> str:
    """The status a family should be shown.

    A row still marked ``scheduled`` whose start time has passed is a past session,
    so chronology wins over the stale field. Every other status is reported as recorded.
    """
    if session.status == "scheduled" and has_started(session, now):
        return "completed"
    return session.status


def is_upcoming(session: Session, now: datetime) -> bool:
    """Still ahead of the programme's current time and still on the calendar."""
    return session.status == "scheduled" and not has_started(session, now)


def clashes(start: datetime, minutes: int, other: Session) -> bool:
    """True when a session of ``minutes`` starting at ``start`` overlaps ``other``."""
    return start < end_of(other) and start_of(other) < start + timedelta(minutes=minutes)
