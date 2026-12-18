"""Who may act for whom, plus the FAQ-derived rules that govern rescheduling.

Everything here is fail-closed: a relationship counts only when both sides of the
source data agree, and a rule that cannot be read from the data is an error rather
than a default. Authorization is equally closed: a caller's scope is decided before
any record is looked up, so a refusal never reveals whether an id exists.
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
ROLES: tuple[str, ...] = ("teen", "parent", "coach")

# One refusal per kind of target, worded so that it is the same whether the id belongs
# to another family or to nobody at all. Neither message repeats the id that was asked
# for, and both point the model at the call that lists what it may use.
OUT_OF_SCOPE_STUDENT = (
    "Not allowed: this student_id is not one you may act for. Call list_students to see "
    "the students linked to your account and use one of those ids."
)
OUT_OF_SCOPE_SESSION = (
    "Not allowed: this session_id is not one you may change. Call list_sessions for one "
    "of your students to see its session ids and use one of those."
)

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
    """Return the student only if the caller may act for them.

    Scope is checked against the caller's own list before the record is looked up.
    An id that does not exist and an id from another family therefore produce the same
    refusal, so no sequence of calls can be used to find out which students exist.
    """
    if student_id not in caller.student_ids:
        raise ToolError("forbidden", OUT_OF_SCOPE_STUDENT)
    return students[student_id]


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
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]


@dataclass(frozen=True)
class RecurringBreak:
    """A closed period that comes round every year, in programme-local calendar days.

    ``first`` and ``last`` are ``(month, day)`` pairs and the period is inclusive. One
    that runs past 31 December, like "30 December to 3 January", belongs to two calendar
    years at once, so membership is tested against the year the period *starts* in.
    """

    first: tuple[int, int]
    last: tuple[int, int]

    @property
    def wraps_new_year(self) -> bool:
        return self.last < self.first

    def covers(self, day: date) -> bool:
        anchors = (day.year - 1, day.year) if self.wraps_new_year else (day.year,)
        for anchor in anchors:
            try:
                first = date(anchor, *self.first)
                last = date(anchor + int(self.wraps_new_year), *self.last)
            except ValueError:  # e.g. 29 February in a common year: no such period then
                continue
            if first <= day <= last:
                return True
        return False

    def __str__(self) -> str:
        first, last = self.first, self.last
        return f"{first[1]} {_MONTHS[first[0] - 1]} to {last[1]} {_MONTHS[last[0] - 1]}"


@dataclass(frozen=True)
class ReschedulePolicy:
    """The reschedule rules, read from the freshest FAQs that state them."""

    notice_hours: int
    monthly_limit: int
    breaks: tuple[RecurringBreak, ...]  # programme-local, every year
    sources: tuple[str, ...]  # the FAQ ids these values came from

    @property
    def notice(self) -> timedelta:
        return timedelta(hours=self.notice_hours)

    def closed_period(self, day: date) -> RecurringBreak | None:
        """The break that contains `day`, if any."""
        return next((brk for brk in self.breaks if brk.covers(day)), None)

    @property
    def breaks_description(self) -> str:
        if not self.breaks:
            return "no closed periods"
        return " and ".join(str(brk) for brk in self.breaks)

    @classmethod
    def from_faqs(cls, faqs: Sequence[Faq]) -> ReschedulePolicy:
        rules = [
            faq for faq in faqs if _NOTICE_RE.search(faq.answer) or _LIMIT_RE.search(faq.answer)
        ]
        if not rules:
            raise ValueError("no FAQ states a rescheduling policy")
        freshest = max(rules, key=lambda faq: (faq.updated_at, faq.faq_id))
        notice, limit = _NOTICE_RE.search(freshest.answer), _LIMIT_RE.search(freshest.answer)
        if notice is None or limit is None:
            raise ValueError(f"FAQ {freshest.faq_id} states an incomplete rescheduling policy")

        month_numbers = {name.lower(): number for number, name in enumerate(_MONTHS, 1)}
        breaks = [
            RecurringBreak(
                first=(month_numbers[match.group(2).lower()], int(match.group(1))),
                last=(month_numbers[match.group(4).lower()], int(match.group(3))),
            )
            for faq in faqs
            for match in _BREAK_RE.finditer(faq.answer)
        ]
        return cls(
            notice_hours=int(notice.group(1)),
            monthly_limit=int(limit.group(1)),
            breaks=tuple(breaks),
            sources=(freshest.faq_id, *(f.faq_id for f in faqs if _BREAK_RE.search(f.answer))),
        )
