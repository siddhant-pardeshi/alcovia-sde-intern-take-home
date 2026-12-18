"""Deciding whether a session may move — one function for live calls and recovery.

A reschedule is checked here in full before anything changes. The service replays its
action log at startup through the very same function, so a recovered history is held to
exactly the rules that admitted it in the first place.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from .errors import ToolError
from .policy import ReschedulePolicy
from .records import Session
from .scheduling import clashes, is_upcoming, start_of
from .timeutil import parse_instant


@dataclass(frozen=True)
class Move:
    """A reschedule that passed every check: the session as it stands, and its new start."""

    session: Session
    new_start: str  # exactly as the caller wrote it, so it can be echoed that way

    @property
    def moved(self) -> Session:
        return self.session.model_copy(update={"start": self.new_start})


def plan_move(
    sessions: Mapping[str, Session],
    session: Session,
    new_datetime: str,
    now: datetime,
    tz: ZoneInfo,
    policy: ReschedulePolicy,
    used: int,
) -> Move:
    """Check a proposed move against every programme rule, or refuse it with a reason.

    `used` is the number of reschedules the student has already logged this month.
    Nothing is changed here; the caller commits the returned move together with its
    audit line.
    """
    if not is_upcoming(session, now):
        if session.status == "cancelled":
            raise ToolError(
                "invalid_request",
                "This session was cancelled, so it cannot be rescheduled. The coach can "
                "book a new one.",
            )
        raise ToolError(
            "invalid_request",
            "This session has already taken place or has started, so it cannot be rescheduled.",
        )

    new_start = parse_instant(new_datetime)
    if new_start == start_of(session):
        raise ToolError(
            "invalid_request", "The session is already at that time; choose a different time."
        )

    earliest = now + policy.notice
    if new_start < earliest:
        raise ToolError(
            "invalid_request",
            f"Sessions can be rescheduled with at least {policy.notice_hours} hours' notice. "
            f"The earliest possible start is {earliest.isoformat()}.",
        )

    closed = policy.closed_period(new_start.astimezone(tz).date())
    if closed is not None:
        raise ToolError(
            "invalid_request",
            f"There are no sessions during the {closed} break, in any year, so a session "
            "cannot be moved there.",
        )

    for other in sessions.values():
        if other.session_id == session.session_id or not is_upcoming(other, now):
            continue
        # Only two calendars matter: the student's own, and the mentor's when both
        # sessions name the same one. Other students' sessions run in parallel.
        shared_mentor = session.mentor_id is not None and other.mentor_id == session.mentor_id
        if (other.student_id == session.student_id or shared_mentor) and clashes(
            new_start, session.duration_min, other
        ):
            # One message for both calendars on purpose: it does not let a caller map
            # when a mentor is busy by ruling out the student's own sessions.
            raise ToolError(
                "invalid_request",
                "That time overlaps another session on the student's or the mentor's calendar. "
                "Choose a different time.",
            )

    if used >= policy.monthly_limit:
        raise ToolError(
            "invalid_request",
            f"This student has already used all {policy.monthly_limit} reschedules for this "
            "month. The coach can help with further changes.",
        )
    return Move(session, new_datetime)
