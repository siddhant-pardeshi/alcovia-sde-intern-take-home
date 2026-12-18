"""Session chronology. Instants are compared; date strings never are."""

from __future__ import annotations

from datetime import datetime, timedelta

from .records import Session
from .timeutil import parse_instant


def start_of(session: Session) -> datetime:
    return parse_instant(session.start)


def end_of(session: Session) -> datetime:
    return start_of(session) + timedelta(minutes=session.duration_min)


def has_passed(session: Session, now: datetime) -> bool:
    """True once the session's scheduled end is behind us."""
    return end_of(session) <= now


def effective_status(session: Session, now: datetime) -> str:
    """The status a family should be shown.

    A row still marked ``scheduled`` whose time has already passed is a past session,
    so chronology wins over the stale field. Every other status is reported as recorded.
    """
    if session.status == "scheduled" and has_passed(session, now):
        return "completed"
    return session.status


def is_upcoming(session: Session, now: datetime) -> bool:
    return effective_status(session, now) == "scheduled"


def clashes(start: datetime, minutes: int, other: Session) -> bool:
    """True when a session of ``minutes`` starting at ``start`` overlaps ``other``."""
    return start < end_of(other) and start_of(other) < start + timedelta(minutes=minutes)
