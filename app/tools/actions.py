"""The three action tools.

Each one validates everything before it changes anything, holds the store lock
while it does so, and appends exactly one audit entry on success. A failure at any
point leaves the dataset, the log and the id counters exactly as they were.
"""

from __future__ import annotations

from typing import Any

from ..errors import ToolError
from ..policy import Caller, ReschedulePolicy, authorize_student
from ..projections import session_public
from ..rescheduling import plan_move
from ..store import Store
from .schemas import (
    EscalateToCoachArgs,
    LogFeedbackArgs,
    RescheduleSessionArgs,
)

_SCOPE = (
    "Authorization: the caller must be the student (teen), a parent linked to them, or "
    "their assigned coach. Anyone else gets `forbidden`, and so does an id that does not "
    "exist: a refusal never reveals which students exist. Use list_students to find "
    "valid ids."
)


def reschedule_description(policy: ReschedulePolicy) -> str:
    """Quoting the live policy values keeps /tools from ever drifting from the rules."""
    return f"""\
Move one upcoming session to a new start time. This is a real change: it is written \
to the session immediately (list_sessions shows the new time), it uses up one of the \
student's monthly reschedules, and it is logged. Nothing is sent to anyone. Confirm \
the new time with the user before calling.

Arguments: `session_id` (required string, exact id such as "S001"); `new_datetime` \
(required string, ISO-8601 with an explicit UTC offset, e.g. \
"2026-12-28T17:30:00+05:30"; a time without an offset is `invalid_request`).

Authorization: the caller must be the session's student (teen), a parent linked to \
them, or their assigned coach. Anyone else gets `forbidden`, and so does an id that \
does not exist: a refusal never reveals which sessions exist. Use list_sessions to \
find valid ids. A session id that matches conflicting records is \
`needs_clarification` for the student's own circle.

Fails with `invalid_request` and changes nothing when: the session has already \
started, has taken place or was cancelled; the new time equals the current one; fewer \
than {policy.notice_hours} hours' notice is given (relative to the programme's current \
time); the new date falls in the annual break from {policy.breaks_description}, when \
there are no sessions; another session for the student or the mentor overlaps that \
time; or the student has already used all {policy.monthly_limit} reschedules for this \
calendar month.

Returns `{{"session": {{...}}}}` with the updated public session fields."""


def reschedule_session(store: Store, caller: Caller, args: RescheduleSessionArgs) -> dict[str, Any]:
    session = store.session_in_scope(caller, args.session_id)
    move = plan_move(
        store.sessions,
        session,
        args.new_datetime,
        store.now,
        store.tz,
        store.policy,
        store.reschedules_this_month(session.student_id),
    )
    return {"session": session_public(store.commit_move(caller, move), store.now)}


ESCALATE_DESCRIPTION = f"""\
Create a follow-up task for a student's assigned coach. Use it for things the \
other tools cannot do: a mentor change, a scheduling problem beyond one session, a \
fee or refund question, a wellbeing concern. The task is logged for the coach; \
nothing is sent to anyone.

Arguments: `student_id` (required string, exact canonical id); `reason` (required \
short string naming the kind of request, e.g. "mentor_change", "schedule_conflict", \
"progress_concern", "fees"; any clear label is accepted); `summary` (required \
string, up to 2000 characters, written for the coach: who asked, what they need, and \
any preferred times).

{_SCOPE} The coach is resolved from the student's record, so never pass a \
coach id.

Returns `{{"task": {{task_id, student_id, coach_id, reason}}}}`. Blank or missing \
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


LOG_FEEDBACK_DESCRIPTION = f"""\
Record feedback or a complaint about a student's experience so the programme team \
can review it. Use it when the user wants to say what went well or badly; it does \
not reply or resolve anything, and nothing is sent to anyone. The entry is logged.

Arguments: `student_id` (required string, exact canonical id); `text` (required \
string, up to 2000 characters, in the user's own words).

{_SCOPE}

Returns `{{"feedback": {{feedback_id, student_id}}}}`. Blank text is \
`invalid_request` and records nothing."""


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
