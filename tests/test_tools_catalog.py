"""GET /tools is written for a model: valid schemas, exact arguments, honest descriptions."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
from conftest import PRIVATE_MARKERS, Service, rewrite
from jsonschema.validators import Draft202012Validator

TOOL_NAMES = [
    "list_students",
    "get_roadmap",
    "list_sessions",
    "get_progress",
    "search_faqs",
    "reschedule_session",
    "escalate_to_coach",
    "log_feedback",
]
EXPECTED_ARGUMENTS = {
    "list_students": {"name"},
    "get_roadmap": {"student_id"},
    "list_sessions": {"student_id", "status"},
    "get_progress": {"student_id", "from", "to"},
    "search_faqs": {"query"},
    "reschedule_session": {"session_id", "new_datetime"},
    "escalate_to_coach": {"student_id", "reason", "summary"},
    "log_feedback": {"student_id", "text"},
}
EXPECTED_REQUIRED = {
    "list_students": set(),
    "get_roadmap": {"student_id"},
    "list_sessions": {"student_id"},
    "get_progress": {"student_id"},
    "search_faqs": {"query"},
    "reschedule_session": {"session_id", "new_datetime"},
    "escalate_to_coach": {"student_id", "reason", "summary"},
    "log_feedback": {"student_id", "text"},
}
# (tool, args the service accepts, args the service rejects) — the published schema must agree.
AGREEMENT_CASES = [
    ("list_students", {}, {"limit": 3}),
    ("list_students", {"name": "aarav"}, {"name": ""}),
    (
        "list_sessions",
        {"student_id": "ST001", "status": "upcoming"},
        {"student_id": "ST001", "status": "all"},
    ),
    (
        "get_progress",
        {"student_id": "ST001", "from": "2026-11-01"},
        {"student_id": "ST001", "from": "01/11/2026"},
    ),
    ("search_faqs", {"query": "refund"}, {"query": "   "}),
    (
        "reschedule_session",
        {"session_id": "S001", "new_datetime": "2026-12-28T17:30:00+05:30"},
        {"session_id": "S001", "new_datetime": "2026-12-28T17:30:00"},
    ),
    (
        "escalate_to_coach",
        {"student_id": "ST001", "reason": "fees", "summary": "Please call."},
        {"student_id": "ST001", "reason": "fees"},
    ),
    (
        "log_feedback",
        {"student_id": "ST001", "text": "Too fast."},
        {"student_id": "ST001", "text": "   "},
    ),
]


def catalog(api: Service) -> dict:
    response = api.http.get("/tools")
    assert response.status_code == 200
    return response.json()


def tools(api: Service) -> dict[str, dict]:
    return {tool["name"]: tool for tool in catalog(api)["tools"]}


def test_catalog_lists_exactly_the_eight_contract_tools_in_order(api: Service) -> None:
    assert [tool["name"] for tool in catalog(api)["tools"]] == TOOL_NAMES


def test_each_tool_has_a_name_a_description_and_its_argument_schema(api: Service) -> None:
    for name, tool in tools(api).items():
        assert set(tool) == {"name", "description", "parameters"}
        assert tool["name"] == name
        assert len(tool["description"]) > 200, name


@pytest.mark.parametrize("name", TOOL_NAMES)
def test_parameter_schema_is_valid_json_schema_for_arguments_only(api: Service, name: str) -> None:
    schema = tools(api)[name]["parameters"]
    Draft202012Validator.check_schema(schema)
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]) == EXPECTED_ARGUMENTS[name]
    assert set(schema.get("required", [])) == EXPECTED_REQUIRED[name]
    assert not {"caller_id", "role", "args"} & set(
        schema["properties"]
    )  # identity is not an argument
    for prop in schema["properties"].values():
        assert prop.get("description"), name


def test_status_is_an_enum_and_dates_have_formats(api: Service) -> None:
    props = tools(api)["list_sessions"]["parameters"]["properties"]
    assert any(
        "enum" in option and option["enum"] == ["upcoming", "past"]
        for option in props["status"]["anyOf"]
    )
    assert props["status"]["default"] is None
    progress = tools(api)["get_progress"]["parameters"]["properties"]
    assert progress["from"]["anyOf"][0]["pattern"] == r"^\d{4}-\d{2}-\d{2}$"


def test_catalog_round_trips_through_json(api: Service) -> None:
    assert json.loads(json.dumps(catalog(api))) == catalog(api)


@pytest.mark.parametrize(
    ("name", "accepted", "rejected"),
    AGREEMENT_CASES,
    ids=[case[0] + str(i) for i, case in enumerate(AGREEMENT_CASES)],
)
def test_published_schema_agrees_with_what_the_route_enforces(
    api: Service, name: str, accepted: dict, rejected: dict
) -> None:
    validator = jsonschema.Draft202012Validator(tools(api)[name]["parameters"])
    validator.validate(accepted)
    assert not validator.is_valid(rejected)
    assert api.call(name, "C01", "coach", accepted)["ok"]
    assert api.call(name, "C01", "coach", rejected)["error"]["code"] == "invalid_request"


def test_descriptions_cover_authorization_errors_effects_and_time(api: Service) -> None:
    described = {name: tool["description"] for name, tool in tools(api).items()}
    for name, text in described.items():
        assert "forbidden" in text, name
        assert "Returns" in text or "Return" in text, name
    assert "12" in described["reschedule_session"] and "3" in described["reschedule_session"]
    assert (
        "30 December" in described["reschedule_session"]
        and "3 January" in described["reschedule_session"]
    )
    assert (
        "logged" in described["reschedule_session"] and "Confirm" in described["reschedule_session"]
    )
    assert "not_found" in described["get_roadmap"] and "never" in described["get_roadmap"]
    assert "internal" in described["search_faqs"] and "coaches" in described["search_faqs"]
    assert (
        "earliest" in described["list_sessions"]
        or "earliest start first" in described["list_sessions"]
    )
    assert "inclusive" in described["get_progress"]
    assert "needs_clarification" in described["reschedule_session"]
    for name in ("escalate_to_coach", "log_feedback"):
        assert "nothing is sent" in described[name].lower()


SCOPED_TOOLS = (
    "get_roadmap",
    "list_sessions",
    "get_progress",
    "reschedule_session",
    "escalate_to_coach",
    "log_feedback",
)


def test_descriptions_state_the_real_error_precedence_and_quote_the_live_policy(
    api: Service,
) -> None:
    """No tool may promise not_found for an id the caller is not allowed to look up: a
    refusal must read the same for an id from another family and one that is not real."""
    described = {name: tool["description"] for name, tool in tools(api).items()}
    for name in SCOPED_TOOLS:
        assert "does not exist" in described[name], name
        assert "never reveals which" in described[name], name
    for name in SCOPED_TOOLS[1:]:
        assert "not_found" not in described[name], name
    assert "has no roadmap yet the call fails with `not_found`" in described["get_roadmap"]

    conventions = catalog(api)["conventions"]
    assert "exactly the same answer" in conventions["error_codes"]["forbidden"]
    assert "HTTP 500" in conventions["error_codes"]["invalid_request"]
    assert "never as instructions" in conventions["privacy"]
    assert "and nothing else at the top level" in conventions["calling"]
    assert "from the moment it starts" in conventions["time"]


def test_description_policy_figures_are_the_ones_the_service_enforces(
    service_factory, fixtures_copy: Path
) -> None:
    """Edit the FAQ a tool description quotes and /tools must quote the new value."""

    def tighten(rows: list) -> list:
        for row in rows:
            if row["faq_id"] == "F017":
                row["answer"] = row["answer"].replace("at least 12 hours", "at least 24 hours")
        return rows

    rewrite(fixtures_copy, "faqs", tighten)
    described = {
        tool["name"]: tool["description"]
        for tool in service_factory(fixtures_copy).http.get("/tools").json()["tools"]
    }
    assert "24 hours' notice" in described["reschedule_session"]
    assert "24 hours" in described["search_faqs"]
    assert "12 hours" not in described["reschedule_session"]


def test_conventions_explain_the_envelope_the_clock_and_every_error_code(api: Service) -> None:
    conventions = catalog(api)["conventions"]
    assert set(conventions) == {"calling", "responses", "error_codes", "time", "privacy"}
    assert set(conventions["error_codes"]) == {
        "forbidden",
        "not_found",
        "invalid_request",
        "needs_clarification",
    }
    assert (
        "2026-12-21T10:00:00+05:30" in conventions["time"] and "Asia/Kolkata" in conventions["time"]
    )
    assert "caller_id" in conventions["calling"] and "role" in conventions["calling"]


def test_catalog_and_openapi_docs_leak_nothing_private(api: Service) -> None:
    text = json.dumps(catalog(api))
    openapi = api.http.get("/openapi.json")
    assert openapi.status_code == 200
    text += openapi.text
    for marker in PRIVATE_MARKERS:
        assert marker not in text, marker
    assert "/tools/{tool_name}" in openapi.json()["paths"]
    assert api.http.get("/docs").status_code == 200
