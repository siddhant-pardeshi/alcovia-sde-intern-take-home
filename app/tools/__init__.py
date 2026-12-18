"""The tool registry: one definition feeds the routes, the validators and `/tools`."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from ..errors import ToolError
from ..policy import Caller
from ..store import Store
from ..validation import describe
from .actions import (
    ESCALATE_DESCRIPTION,
    LOG_FEEDBACK_DESCRIPTION,
    RESCHEDULE_DESCRIPTION,
    escalate_to_coach,
    log_feedback,
    reschedule_session,
)
from .reads import (
    GET_PROGRESS_DESCRIPTION,
    GET_ROADMAP_DESCRIPTION,
    LIST_SESSIONS_DESCRIPTION,
    LIST_STUDENTS_DESCRIPTION,
    SEARCH_FAQS_DESCRIPTION,
    get_progress,
    get_roadmap,
    list_sessions,
    list_students,
    search_faqs,
)
from .schemas import (
    EscalateToCoachArgs,
    GetProgressArgs,
    GetRoadmapArgs,
    ListSessionsArgs,
    ListStudentsArgs,
    LogFeedbackArgs,
    RescheduleSessionArgs,
    SearchFaqsArgs,
)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args_model: type[BaseModel]
    handler: Callable[[Store, Caller, Any], dict[str, Any]]

    def parse_args(self, raw: dict[str, Any]) -> Any:
        try:
            return self.args_model.model_validate(raw)
        except ValidationError as exc:
            raise ToolError("invalid_request", describe(exc.errors())) from None

    def parameters_schema(self) -> dict[str, Any]:
        return _without_titles(self.args_model.model_json_schema())


TOOLS: list[Tool] = [
    Tool("list_students", LIST_STUDENTS_DESCRIPTION, ListStudentsArgs, list_students),
    Tool("get_roadmap", GET_ROADMAP_DESCRIPTION, GetRoadmapArgs, get_roadmap),
    Tool("list_sessions", LIST_SESSIONS_DESCRIPTION, ListSessionsArgs, list_sessions),
    Tool("get_progress", GET_PROGRESS_DESCRIPTION, GetProgressArgs, get_progress),
    Tool("search_faqs", SEARCH_FAQS_DESCRIPTION, SearchFaqsArgs, search_faqs),
    Tool("reschedule_session", RESCHEDULE_DESCRIPTION, RescheduleSessionArgs, reschedule_session),
    Tool("escalate_to_coach", ESCALATE_DESCRIPTION, EscalateToCoachArgs, escalate_to_coach),
    Tool("log_feedback", LOG_FEEDBACK_DESCRIPTION, LogFeedbackArgs, log_feedback),
]
TOOLS_BY_NAME = {tool.name: tool for tool in TOOLS}


def catalog(now: str, timezone: str) -> dict[str, Any]:
    """What `GET /tools` returns: the tools plus the protocol a model needs to call them."""
    return {
        "tools": [
            {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters_schema(),
            }
            for tool in TOOLS
        ],
        "conventions": {
            "calling": (
                "POST /tools/<name> with a JSON object {caller_id, role, args}. caller_id "
                "and role identify the signed-in person the assistant is acting for and must "
                "match each other; the service, not the model, enforces this. Send only the "
                "arguments a tool's schema lists; unknown arguments are rejected."
            ),
            "responses": (
                'Every call answers {"ok": true, "data": ...} or {"ok": false, "error": '
                '{"code", "message"}} with HTTP 200. Always read "ok" first; on failure the '
                "message says what to correct."
            ),
            "error_codes": {
                "forbidden": (
                    "The caller may not act for this student or session, or caller_id and role "
                    "do not match a signed-in account. Never retry with a different caller_id."
                ),
                "not_found": (
                    "No record matches the id, or the student has no roadmap yet. Use "
                    "list_students to find valid ids."
                ),
                "invalid_request": (
                    "An argument is missing or malformed, or the request breaks a programme "
                    "rule (for example too little notice). Fix what the message names and retry."
                ),
                "needs_clarification": (
                    "The id matches more than one record. Ask the user to confirm which one "
                    "they mean."
                ),
            },
            "time": (
                f"The programme's current time is fixed at {now} ({timezone}) and every "
                "'upcoming', 'past' and notice-period decision uses it, never the device clock."
            ),
            "privacy": (
                "Responses contain only the fields each caller is entitled to. Do not try to "
                "obtain another family's data by changing ids: every student-specific call is "
                "checked against the caller's own scope."
            ),
        },
    }


def _without_titles(node: Any) -> Any:
    """Pydantic adds a `title` to every field; the descriptions already say more."""
    if isinstance(node, dict):
        return {key: _without_titles(value) for key, value in node.items() if key != "title"}
    if isinstance(node, list):
        return [_without_titles(item) for item in node]
    return node
