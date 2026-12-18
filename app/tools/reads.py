"""The five read-only tools."""

from __future__ import annotations

from typing import Any

from ..errors import ToolError
from ..policy import Caller, ReschedulePolicy, authorize_student
from ..projections import (
    faq_public,
    progress_public,
    roadmap_public,
    session_public,
    student_public,
)
from ..records import Student
from ..scheduling import has_started, is_upcoming
from ..search import rank
from ..store import Store
from ..timeutil import parse_day
from .schemas import (
    GetProgressArgs,
    GetRoadmapArgs,
    ListSessionsArgs,
    ListStudentsArgs,
    SearchFaqsArgs,
)

_SCOPE = (
    "Authorization: the caller must be the student (teen), a parent linked to them, or "
    "their assigned coach. Anyone else gets `forbidden`, and so does an id that does not "
    "exist: a refusal never reveals which students exist. Use list_students to find "
    "valid ids."
)

LIST_STUDENTS_DESCRIPTION = """\
List the students this caller may act for, and nothing else: a teen sees only \
themselves, a parent only their linked children, a coach only their assigned \
students. Call this first to discover a valid student_id for the other tools.

Arguments: `name` (optional string) filters by full name, case-insensitively and \
ignoring extra spaces, e.g. "aarav khanna" finds the student recorded as \
" aarav khanna". Omit it to list every student in scope.

Returns `{"students": [{student_id, name, grade, coach_id, status}]}` sorted by \
student_id. `status` is the programme status as recorded ("active" or "paused"); a \
paused student still has records you may read. Contact details, parent identities \
and other private fields are never returned. A name that matches nobody gives an \
empty list, not an error. A call whose caller_id and role do not match a signed-in \
account is `forbidden`, as is any later call for a student outside this list."""


def name_matches(name: str, query: str) -> bool:
    """Every word of `query` must appear somewhere in the normalised full name."""
    haystack = " ".join(name.lower().split())
    return all(word in haystack for word in query.lower().split())


def list_students(store: Store, caller: Caller, args: ListStudentsArgs) -> dict[str, Any]:
    rows: list[Student] = store.students_in_scope(caller)
    if args.name is not None:
        rows = [student for student in rows if name_matches(student.name, args.name)]
    return {"students": [student_public(student) for student in rows]}


GET_ROADMAP_DESCRIPTION = f"""\
Return one student's roadmap: its goals and, inside each, milestones with a status \
(done | in_progress | not_started) and a due date (YYYY-MM-DD). Use it for "what's \
left on the roadmap" style questions.

Arguments: `student_id` (required string, exact canonical id such as "ST001"; ids \
are never auto-corrected).

{_SCOPE}

Returns `{{student_id, updated_at, goals: [...]}}` in the order the roadmap was \
written. Due dates are plain dates and are not reinterpreted against the current \
time. If the student has no roadmap yet the call fails with `not_found`; it never \
returns an empty or guessed roadmap."""


def get_roadmap(store: Store, caller: Caller, args: GetRoadmapArgs) -> dict[str, Any]:
    student = authorize_student(store.students, caller, args.student_id)
    roadmap = store.roadmaps.get(student.student_id)
    if roadmap is None:
        raise ToolError("not_found", "No roadmap has been published for this student yet.")
    return roadmap_public(roadmap)


LIST_SESSIONS_DESCRIPTION = f"""\
List one student's mentor sessions, earliest start first.

Arguments: `student_id` (required string, exact canonical id). `status` (optional): \
"upcoming" returns only sessions that have not started yet, never cancelled ones; \
"past" returns sessions that have already started. Omit `status` to get every \
session, including cancelled ones, clearly marked.

{_SCOPE}

Returns `{{"sessions": [{{session_id, student_id, type, mentor_name, start, \
duration_min, status, summary}}]}}`. `start` is ISO-8601 with the offset it was \
recorded with (compare instants, not clock times); `summary` is the family-facing \
note for a past session and null for an upcoming one; internal mentor notes are \
never included. A session still marked "scheduled" whose start time has passed is \
reported as a past, completed session, because the calendar is more reliable than a \
stale status field."""


def list_sessions(store: Store, caller: Caller, args: ListSessionsArgs) -> dict[str, Any]:
    student = authorize_student(store.students, caller, args.student_id)
    now = store.now
    rows = store.sessions_of(student.student_id)
    if args.status == "upcoming":
        rows = [session for session in rows if is_upcoming(session, now)]
    elif args.status == "past":
        rows = [session for session in rows if has_started(session, now)]
    return {"sessions": [session_public(session, now) for session in rows]}


GET_PROGRESS_DESCRIPTION = f"""\
Return a student's dated progress entries, earliest first: what they worked on \
each week, in the coach's words.

Arguments: `student_id` (required string, exact canonical id); `from` and `to` \
(optional inclusive calendar dates written YYYY-MM-DD, in the programme's \
timezone). A range whose `from` is after `to` is `invalid_request`.

{_SCOPE}

Returns `{{"entries": [{{log_id, student_id, date, text}}]}}`. Entries are filtered \
and sorted by their real date even though the recorded format differs (some are \
DD/MM/YYYY); the `date` string is returned exactly as recorded. Entries that \
cannot be safely attributed to a student are not returned."""


def get_progress(store: Store, caller: Caller, args: GetProgressArgs) -> dict[str, Any]:
    student = authorize_student(store.students, caller, args.student_id)
    lower = parse_day(args.from_) if args.from_ is not None else None
    upper = parse_day(args.to) if args.to is not None else None
    if lower is not None and upper is not None and lower > upper:
        raise ToolError(
            "invalid_request", "'from' must not be after 'to'. Swap them and try again."
        )
    entries = [
        entry
        for day, entry in store.progress_by_student.get(student.student_id, [])
        if (lower is None or day >= lower) and (upper is None or day <= upper)
    ]
    return {"entries": [progress_public(entry) for entry in entries]}


def search_faqs_description(policy: ReschedulePolicy) -> str:
    """The example policy figures are read from the FAQs, not typed into the text."""
    return f"""\
Search the programme FAQs with a plain-language question, e.g. "how long is a \
mentor session". Use it for policy and how-to questions; it returns published text \
only and never invents an answer.

Arguments: `query` (required string, at least two letters).

Returns `{{"results": [{{faq_id, question, answer, updated_at}}]}}`, best match \
first, at most 5. An FAQ whose question matches the query exactly always comes \
first. Where an older copy of a question exists only the most recently updated \
version is returned, so answers reflect current policy (at the moment \
{policy.notice_hours} hours' notice and {policy.monthly_limit} reschedules a \
month). Teens and parents only ever see public FAQs; internal FAQs are returned \
to coaches alone. A query with no good match returns an empty list: say you could \
not find it rather than guessing. A blank or one-letter query is \
`invalid_request`; a caller_id and role that do not match a signed-in account is \
`forbidden`."""


def search_faqs(store: Store, caller: Caller, args: SearchFaqsArgs) -> dict[str, Any]:
    results = rank(store.faqs_visible_to(caller), args.query)
    return {"results": [faq_public(faq) for faq in results]}
