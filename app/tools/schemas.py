"""Argument models. Each model is both the validator and the published JSON Schema,
so `/tools`, validation and the handlers can never disagree about a field."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from pydantic_core import PydanticCustomError

from ..policy import Role
from ..timeutil import INSTANT_PATTERN, parse_day, parse_instant


def _not_blank(value: str) -> str:
    if not value.strip():
        raise PydanticCustomError("blank", "must not be blank")
    return value


def _calendar_day(value: str) -> str:
    try:
        parse_day(value)
    except ValueError:
        raise PydanticCustomError("not_a_date", "is not a real calendar date") from None
    return value


def _instant(value: str) -> str:
    try:
        parse_instant(value)
    except ValueError:
        raise PydanticCustomError("not_an_instant", "is not a real date and time") from None
    return value


def _searchable(value: str) -> str:
    if len(value) < 2:
        raise PydanticCustomError("too_short", "is too short to search; use at least two letters")
    return value


# Canonical ids are matched exactly: never trimmed, case-folded or auto-corrected.
Id = Annotated[str, StringConstraints(min_length=1, max_length=32), AfterValidator(_not_blank)]
# Free text is trimmed at both ends and must say something. The pattern publishes the
# "not blank" rule in the schema itself; the validator states it in plain words.
Label = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"\S"),
    AfterValidator(_not_blank),
]
FreeText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2000, pattern=r"\S"),
    AfterValidator(_not_blank),
]
Query = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=r"\S"),
    AfterValidator(_not_blank),
    AfterValidator(_searchable),
]
Day = Annotated[
    str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$"), AfterValidator(_calendar_day)
]
Instant = Annotated[str, StringConstraints(pattern=INSTANT_PATTERN), AfterValidator(_instant)]


class ToolRequest(BaseModel):
    """Envelope of every tool call. Identity is verified against the caller registry."""

    # Strict like the tool arguments: exactly caller_id, role and args, nothing else.
    model_config = ConfigDict(extra="forbid")

    caller_id: Id = Field(
        description="Signed-in person the assistant is acting for: a student, parent or coach id."
    )
    role: Role = Field(
        description=(
            "How the app signed that person in. Must be exactly the role the caller_id "
            "is registered with."
        )
    )
    args: dict[str, Any] = Field(description="Arguments for the tool, as defined per tool.")


class _Args(BaseModel):
    """Base for tool arguments: unknown arguments are refused; optional ones accept null."""

    model_config = ConfigDict(extra="forbid")


class ListStudentsArgs(_Args):
    name: Label | None = Field(
        None,
        description=(
            "Optional name filter. Case-insensitive and whitespace-tolerant; every word must "
            "appear in the full name ('aarav' matches ' aarav khanna'). Omit to list everyone."
        ),
    )


class GetRoadmapArgs(_Args):
    student_id: Id = Field(
        description="Canonical student id, e.g. ST001. Exact match; ids are never auto-corrected."
    )


class ListSessionsArgs(_Args):
    student_id: Id = Field(
        description="Canonical student id, e.g. ST001. Exact match; ids are never auto-corrected."
    )
    status: Literal["upcoming", "past"] | None = Field(
        None,
        description=(
            "'upcoming' = sessions that have not started yet (never cancelled ones); "
            "'past' = sessions that have already started. Omit to get every session, "
            "cancelled ones included."
        ),
    )


class GetProgressArgs(_Args):
    student_id: Id = Field(
        description="Canonical student id, e.g. ST001. Exact match; ids are never auto-corrected."
    )
    from_: Day | None = Field(
        None,
        alias="from",
        description="Optional inclusive lower bound, YYYY-MM-DD in the programme timezone.",
    )
    to: Day | None = Field(
        None,
        description="Optional inclusive upper bound, YYYY-MM-DD in the programme timezone.",
    )


class SearchFaqsArgs(_Args):
    query: Query = Field(
        description="The user's question in plain language, e.g. 'how long is a mentor session'.",
    )


class RescheduleSessionArgs(_Args):
    session_id: Id = Field(
        description="Canonical session id, e.g. S001. Exact match; ids are never auto-corrected."
    )
    new_datetime: Instant = Field(
        description=(
            "New start time: ISO-8601 with an explicit UTC offset, e.g. 2026-12-28T17:30:00+05:30."
        ),
    )


class EscalateToCoachArgs(_Args):
    student_id: Id = Field(
        description="Canonical student id, e.g. ST001. Exact match; ids are never auto-corrected."
    )
    reason: Label = Field(
        description=(
            "Short label for the kind of request, e.g. mentor_change, schedule_conflict, "
            "progress_concern, fees. Any clear label is accepted."
        ),
    )
    summary: FreeText = Field(
        description="For the coach: who asked, what they need, any preferred times."
    )


class LogFeedbackArgs(_Args):
    student_id: Id = Field(
        description="Canonical student id, e.g. ST001. Exact match; ids are never auto-corrected."
    )
    text: FreeText = Field(description="The feedback or complaint, in the user's own words.")
