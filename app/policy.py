"""Who may act for whom, plus the FAQ-derived rules that govern rescheduling.

Everything here is fail-closed: a relationship counts only when both sides of the
source data agree, and a rule that cannot be read from the data is an error rather
than a default.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from .errors import ToolError
from .records import Coach, Faq, Parent, Student

Role = Literal["teen", "parent", "coach"]

# --------------------------------------------------------------------------- identity


@dataclass(frozen=True)
class Caller:
    """An authenticated caller and the students they may act for."""

    caller_id: str
    role: Role
    student_ids: frozenset[str]


def build_registry(
    students: Iterable[Student], parents: Iterable[Parent], coaches: Iterable[Coach]
) -> dict[str, Caller]:
    """Map every caller_id to its role and scope.

    A parent is linked to a student only when the student's ``parent_ids`` and the
    parent's ``student_ids`` both say so; a coach likewise. One-sided rows in the
    source therefore grant nothing. An id that appears under two roles is dropped
    rather than guessed.
    """
    students, parents, coaches = list(students), list(parents), list(coaches)
    callers: dict[str, Caller] = {}
    ambiguous: set[str] = set()

    def add(caller_id: str, role: Role, scope: Iterable[str]) -> None:
        if caller_id in callers:
            ambiguous.add(caller_id)
        callers[caller_id] = Caller(caller_id, role, frozenset(scope))

    for student in students:
        add(student.student_id, "teen", {student.student_id})
    for parent in parents:
        linked = {s.student_id for s in students if parent.parent_id in s.parent_ids}
        add(parent.parent_id, "parent", linked & set(parent.student_ids))
    for coach in coaches:
        assigned = {s.student_id for s in students if s.coach_id == coach.coach_id}
        add(coach.coach_id, "coach", assigned & set(coach.student_ids))
    for caller_id in ambiguous:
        del callers[caller_id]  # cannot be authenticated as either role
    return callers


def authenticate(callers: dict[str, Caller], caller_id: str, role: str) -> Caller:
    """Resolve the envelope's identity. Never trusts the role label on its own."""
    caller = callers.get(caller_id)
    if caller is None or caller.role != role:
        # One message for "unknown id" and "known id, wrong role": it must not reveal
        # whether an id exists or what role its owner holds.
        raise ToolError(
            "forbidden",
            "Not allowed: this caller_id and role do not match a signed-in teen, parent or coach.",
        )
    return caller


def authorize_student(students: dict[str, Student], caller: Caller, student_id: str) -> Student:
    """Return the student only if the caller may act for them."""
    student = students.get(student_id)
    if student is None:
        raise ToolError(
            "not_found", "No student matches this student_id. Use list_students to find one."
        )
    if student_id not in caller.student_ids:
        raise ToolError(
            "forbidden",
            "Not allowed: this student is not linked to your account, so you cannot see "
            "or change their records.",
        )
    return student


def require_scope(caller: Caller, student_id: str) -> None:
    """Scope check for records (like sessions) that are looked up by their own id."""
    if student_id not in caller.student_ids:
        raise ToolError(
            "forbidden",
            "Not allowed: this record belongs to a student who is not linked to your account.",
        )


# --------------------------------------------------------------------------- FAQ versions


def collapse_superseded(faqs: Sequence[Faq]) -> list[Faq]:
    """Keep only the freshest version of each question.

    Two FAQs are versions of one question when their question text is equal after
    case and whitespace normalisation. The one with the latest ``updated_at`` wins
    (ties go to the higher id) and the others are never shown to anyone.
    """
    latest: dict[str, Faq] = {}
    for faq in faqs:
        key = " ".join(faq.question.lower().split()).rstrip("?")
        current = latest.get(key)
        if current is None or (faq.updated_at, faq.faq_id) > (current.updated_at, current.faq_id):
            latest[key] = faq
    return sorted(latest.values(), key=lambda faq: faq.faq_id)


# --------------------------------------------------------------------------- reschedule rules

_NOTICE_RE = re.compile(r"at least (\d+) hours?")
_LIMIT_RE = re.compile(r"up to (\d+) [a-z ]*a month")
_BREAK_RE = re.compile(r"no sessions from (\d{1,2}) ([A-Za-z]+) to (\d{1,2}) ([A-Za-z]+)")
_MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]


@dataclass(frozen=True)
class ReschedulePolicy:
    """The reschedule rules, read from the freshest FAQs that state them."""

    notice_hours: int
    monthly_limit: int
    blackout: tuple[tuple[date, date], ...]  # inclusive calendar-day ranges, programme time
    sources: tuple[str, ...]  # the FAQ ids these values came from

    @property
    def notice(self) -> timedelta:
        return timedelta(hours=self.notice_hours)

    @classmethod
    def from_faqs(cls, faqs: Sequence[Faq], year: int) -> ReschedulePolicy:
        rules = [
            faq for faq in faqs if _NOTICE_RE.search(faq.answer) or _LIMIT_RE.search(faq.answer)
        ]
        if not rules:
            raise ValueError("no FAQ states a rescheduling policy")
        freshest = max(rules, key=lambda faq: (faq.updated_at, faq.faq_id))
        notice, limit = _NOTICE_RE.search(freshest.answer), _LIMIT_RE.search(freshest.answer)
        if notice is None or limit is None:
            raise ValueError(f"FAQ {freshest.faq_id} states an incomplete rescheduling policy")

        blackout: list[tuple[date, date]] = []
        for faq in faqs:
            for match in _BREAK_RE.finditer(faq.answer):
                start_month, end_month = (
                    _MONTHS.index(m.lower()) + 1 for m in (match.group(2), match.group(4))
                )
                # "30 December to 3 January" wraps the year end when the programme's
                # December is the one in progress.
                first = date(year, start_month, int(match.group(1)))
                last = date(year + (end_month < start_month), end_month, int(match.group(3)))
                blackout.append((first, last))

        return cls(
            notice_hours=int(notice.group(1)),
            monthly_limit=int(limit.group(1)),
            blackout=tuple(blackout),
            sources=(freshest.faq_id, *(f.faq_id for f in faqs if _BREAK_RE.search(f.answer))),
        )
