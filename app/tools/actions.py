"""The three action tools.

Each one validates everything before it changes anything, holds the store lock
while it does so, and appends exactly one audit entry on success. A failure at any
point leaves the dataset, the log and the id counters exactly as they were.
"""

from __future__ import annotations

from typing import Any

from ..errors import ToolError
from ..policy import Caller, authorize_student, require_scope
from ..projections import session_public
from ..records import Session
from ..scheduling import clashes, effective_status, is_upcoming, start_of
from ..store import Store
from ..timeutil import parse_instant
from .schemas import (
    EscalateToCoachArgs,
    LogFeedbackArgs,
    RescheduleSessionArgs,
)

RESCHEDULE_DESCRIPTION = """\
Move one upcoming session to a new start time. This is a real change: it is \
written to the session immediately (list_sessions shows the new time), it uses up \
one of the student's monthly reschedules, and it is logged. Nothing is sent to \
anyone. Confirm the new time with the user before calling.

Arguments: `session_id` (required string, exact id such as "S001"); `new_datetime` \
(required string, ISO-8601 with an explicit UTC offset, e.g. \
"2026-12-28T17:30:00+05:30"; a time without an offset is `invalid_request`).

Authorization: the caller must be the session's student (teen), a parent linked to \
them, or their assigned coach; anyone else gets `forbidden`. An unknown session is \
`not_found`; an ambiguous session id is `needs_clarification`.

Fails with `invalid_request` and changes nothing when: the session has already \
happened or was cancelled; the new time equals the current one; fewer than 12 \
hours' notice is given (relative to the programme's current time); the new date \
falls in the winter break from 30 December to 3 January inclusive, when there are \
no sessions; the student or the mentor already has another session overlapping that \
time; or the student has already used all 3 reschedules for this calendar month.

Returns `{"session": {...}}` with the updated public session fields."""


def reschedule_session(store: Store, caller: Caller, args: RescheduleSessionArgs) -> dict[str, Any]:
    session = store.session(args.session_id)
    require_scope(caller, session.student_id)
    now, policy = store.now, store.policy

    if not is_upcoming(session, now):
        if effective_status(session, now) == "cancelled":
            raise ToolError(
                "invalid_request",
                "This session was cancelled, so it cannot be rescheduled. The coach can "
                "book a new one.",
            )
        raise ToolError(
            "invalid_request",
            "This session has already taken place, so it cannot be rescheduled.",
        )

    new_start = parse_instant(args.new_datetime)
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

    local_day = new_start.astimezone(store.tz).date()
    for first, last in policy.blackout:
        if first <= local_day <= last:
            raise ToolError(
                "invalid_request",
                f"There are no sessions from {first.day} {first:%B} to {last.day} {last:%B}, "
                "so a session cannot be moved there.",
            )

    for other in store.sessions.values():
        if other.session_id == session.session_id or not is_upcoming(other, now):
            continue
        if not clashes(new_start, session.duration_min, other):
            continue
        if other.student_id == session.student_id:
            raise ToolError(
                "invalid_request", "The student already has another session at that time."
            )
        if session.mentor_id is not None and other.mentor_id == session.mentor_id:
            raise ToolError(
                "invalid_request", "The mentor already has another session at that time."
            )

    used = store.reschedules_this_month(session.student_id)
    if used >= policy.monthly_limit:
        raise ToolError(
            "invalid_request",
            f"This student has already used all {policy.monthly_limit} reschedules for this "
            "month. The coach can help with further changes.",
        )

    moved: Session = session.model_copy(update={"start": args.new_datetime})
    store.put_session(moved)
    try:
        store.record(
            "reschedule_session",
            caller,
            session_id=session.session_id,
            student_id=session.student_id,
            old_start=session.start,
            new_start=moved.start,
        )
    except OSError:
        store.put_session(session)  # without its log line, the move did not happen
        raise
    return {"session": session_public(moved, now)}


ESCALATE_DESCRIPTION = """\
Create a follow-up task for a student's assigned coach. Use it for things the \
other tools cannot do: a mentor change, a scheduling problem beyond one session, a \
fee or refund question, a wellbeing concern. The task is logged for the coach; \
nothing is sent to anyone.

Arguments: `student_id` (required string, exact canonical id); `reason` (required \
short string naming the kind of request, e.g. "mentor_change", "schedule_conflict", \
"progress_concern", "fees"; any clear label is accepted); `summary` (required \
string, up to 2000 characters, written for the coach: who asked, what they need, and \
any preferred times).

Authorization: the caller must be the student (teen), a parent linked to them, or \
their assigned coach; anyone else gets `forbidden`, and an unknown student is \
`not_found`. The coach is resolved from the student's record, so never pass a \
coach id.

Returns `{"task": {task_id, student_id, coach_id, reason}}`. Blank or missing \
text is `invalid_request` and creates nothing."""


def escalate_to_coach(store: Store, caller: Caller, args: EscalateToCoachArgs) -> dict[str, Any]:
    student = authorize_student(store.students, caller, args.student_id)
    coach = store.coaches.get(student.coach_id)
    if coach is None:
        raise ToolError(
            "invalid_request",
            "The student's assigned coach could not be resolved, so no task was created.",
        )
    entry = store.record(
        "escalate_to_coach",
        caller,
        id_field="task_id",
        student_id=student.student_id,
        coach_id=coach.coach_id,
        reason=args.reason,
        summary=args.summary,
    )
    return {
        "task": {
            "task_id": entry["task_id"],
            "student_id": student.student_id,
            "coach_id": coach.coach_id,
            "reason": args.reason,
        }
    }


LOG_FEEDBACK_DESCRIPTION = """\
Record feedback or a complaint about a student's experience so the programme team \
can review it. Use it when the user wants to say what went well or badly; it does \
not reply or resolve anything, and nothing is sent to anyone. The entry is logged.

Arguments: `student_id` (required string, exact canonical id); `text` (required \
string, up to 2000 characters, in the user's own words).

Authorization: the caller must be the student (teen), a parent linked to them, or \
their assigned coach; anyone else gets `forbidden`, and an unknown student is \
`not_found`.

Returns `{"feedback": {feedback_id, student_id}}`. Blank text is `invalid_request` \
and records nothing."""


def log_feedback(store: Store, caller: Caller, args: LogFeedbackArgs) -> dict[str, Any]:
    student = authorize_student(store.students, caller, args.student_id)
    entry = store.record(
        "log_feedback",
        caller,
        id_field="feedback_id",
        student_id=student.student_id,
        text=args.text,
    )
    return {"feedback": {"feedback_id": entry["feedback_id"], "student_id": student.student_id}}
