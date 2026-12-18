"""Typed, read-only views of the fixture records.

Every model ignores keys it does not declare, so anything private in the source
(``phone``, ``email``, ``internal_note``, ``logged_by``) never enters runtime memory
at all. Serialisation is separately allow-listed in ``projections.py``.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, field_validator

from .timeutil import parse_instant


class _Record(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class Student(_Record):
    student_id: str
    name: str
    grade: int
    coach_id: str
    parent_ids: list[str]
    status: str


class Parent(_Record):
    parent_id: str
    student_ids: list[str]


class Coach(_Record):
    coach_id: str
    student_ids: list[str]


class Session(_Record):
    session_id: str
    student_id: str
    mentor_id: str | None
    mentor_name: str
    type: str
    start: str
    duration_min: int
    status: str
    summary_for_family: str | None

    @field_validator("start")
    @classmethod
    def _start_is_an_instant(cls, value: str) -> str:
        parse_instant(value)
        return value


class ProgressEntry(_Record):
    log_id: str
    student_id: str
    date: str
    text: str


class Faq(_Record):
    faq_id: str
    question: str
    answer: str
    category: str
    updated_at: str
    audience: str


class Milestone(_Record):
    milestone_id: str
    title: str
    status: str
    due_date: str


class Goal(_Record):
    goal_id: str
    title: str
    milestones: list[Milestone]


class Roadmap(_Record):
    student_id: str
    updated_at: str
    goals: list[Goal]
