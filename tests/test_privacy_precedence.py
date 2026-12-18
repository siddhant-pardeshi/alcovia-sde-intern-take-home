"""Existence is never revealed: outside a caller's scope, every id answers identically.

Each probe compares the whole public body — code and message — not only the code, for
every student tool, every session tool and every signed-in caller.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from conftest import DATA_DIR, Service, expect_error, expect_ok, rewrite

STUDENTS = json.loads((DATA_DIR / "students.json").read_text(encoding="utf-8"))
SESSIONS = json.loads((DATA_DIR / "sessions.json").read_text(encoding="utf-8"))
ALL_CALLERS = (
    [(f"ST{number:03d}", "teen") for number in range(1, 16)]
    + [(f"P{number:03d}", "parent") for number in range(1, 16)]
    + [("C01", "coach"), ("C02", "coach"), ("C03", "coach")]
)
# Ids that match no student: never issued, malformed, or visually similar to a real one
# (the last is "ST001" written with full-width digits — a homoglyph, not the id).
NOT_REAL = ["ST999", "st001", "ST001 ", "ST\uff10\uff10\uff11", "1 OR 1=1"]
# A well-formed request that breaks a programme rule (far too little notice). Inside the
# circle it is discussed as a rule; outside, it must never get that far.
RULE_REFUSED = "2026-12-20T10:00:00+05:30"


def circle(student: dict[str, Any]) -> dict[str, str]:
    """caller_id -> role for everyone allowed to act for this student."""
    return {
        student["student_id"]: "teen",
        student["coach_id"]: "coach",
        **dict.fromkeys(student["parent_ids"], "parent"),
    }


def student_of(session_id: str) -> dict[str, Any]:
    row = next(row for row in SESSIONS if row["session_id"] == session_id)
    return next(s for s in STUDENTS if s["student_id"] == row["student_id"])


STUDENT_TOOLS = [
    ("get_roadmap", {}),
    ("list_sessions", {"status": "upcoming"}),
    ("get_progress", {"from": "2026-10-01"}),
    ("escalate_to_coach", {"reason": "fees", "summary": "Please call me about the invoice."}),
    ("log_feedback", {"text": "The workshop was great."}),
]


@pytest.mark.parametrize(("tool", "args"), STUDENT_TOOLS, ids=[tool for tool, _ in STUDENT_TOOLS])
def test_every_out_of_scope_student_answer_is_one_identical_body(
    api: Service, tool: str, args: dict
) -> None:
    """For each caller, every other family's student and every id that is not real
    produce one and the same reply: there is nothing to compare against."""
    for caller_id, role in ALL_CALLERS:
        outside = [s["student_id"] for s in STUDENTS if circle(s).get(caller_id) != role] + NOT_REAL
        bodies = {
            json.dumps(api.call(tool, caller_id, role, {**args, "student_id": sid}))
            for sid in outside
        }
        assert len(bodies) == 1, (tool, caller_id)
        expect_error(json.loads(bodies.pop()), "forbidden")
    assert api.log_entries() == []


@pytest.mark.parametrize("session_id", ["S003", "S005", "S007", "S020", "S057"])
def test_every_out_of_scope_session_answer_is_one_identical_body(
    api: Service, session_id: str
) -> None:
    allowed = circle(student_of(session_id))
    for caller_id, role in ALL_CALLERS:
        unknown = api.call(
            "reschedule_session",
            caller_id,
            role,
            {"session_id": "S999", "new_datetime": RULE_REFUSED},
        )
        expect_error(unknown, "forbidden")
        body = api.call(
            "reschedule_session",
            caller_id,
            role,
            {"session_id": session_id, "new_datetime": RULE_REFUSED},
        )
        if allowed.get(caller_id) == role:
            expect_error(body, "invalid_request")  # inside the circle the rule is discussed
        else:
            assert body == unknown, (session_id, caller_id)
    assert api.log_entries() == []


@pytest.mark.parametrize(
    "session_id", ["S999", "s005", "S5", "S005 ", "S001,S005", "S\uff10\uff10\uff11", "S057 "]
)
def test_session_ids_that_match_nothing_look_exactly_like_someone_elses(
    api: Service, session_id: str
) -> None:
    for caller_id, role in (("P014", "parent"), ("ST014", "teen"), ("C03", "coach")):
        foreign = api.call(
            "reschedule_session",
            caller_id,
            role,
            {"session_id": "S003", "new_datetime": RULE_REFUSED},
        )
        expect_error(foreign, "forbidden")
        assert (
            api.call(
                "reschedule_session",
                caller_id,
                role,
                {"session_id": session_id, "new_datetime": RULE_REFUSED},
            )
            == foreign
        )
    assert api.log_entries() == []


def test_not_found_is_only_reachable_from_inside_the_circle(api: Service) -> None:
    """ST015 has no roadmap. Its own circle is told that; everyone else is told what
    they would be told for an id that does not exist."""
    for caller_id, role in ALL_CALLERS:
        unknown = api.call("get_roadmap", caller_id, role, {"student_id": "ST999"})
        body = api.call("get_roadmap", caller_id, role, {"student_id": "ST015"})
        if circle(next(s for s in STUDENTS if s["student_id"] == "ST015")).get(caller_id) == role:
            assert "roadmap" in expect_error(body, "not_found")["message"].lower()
        else:
            assert body == unknown
            expect_error(body, "forbidden")


def test_an_ambiguous_session_is_disclosed_to_its_own_circle_only(
    service_factory, fixtures_copy
) -> None:
    rewrite(
        fixtures_copy,
        "sessions",
        lambda rows: [*rows, {**rows[0], "start": "2026-12-23T18:00:00+05:30"}],  # S001, twice
    )
    api = service_factory(fixtures_copy)
    ask = {
        "new_datetime": "2027-01-06T10:00:00+05:30",
    }
    for caller_id, role in (("ST001", "teen"), ("P001", "parent"), ("C01", "coach")):
        error = expect_error(
            api.call("reschedule_session", caller_id, role, {"session_id": "S001", **ask}),
            "needs_clarification",
        )
        assert "ST001" not in error["message"]
    for caller_id, role in (("ST002", "teen"), ("P002", "parent"), ("C02", "coach")):
        unknown = api.call("reschedule_session", caller_id, role, {"session_id": "S999", **ask})
        assert (
            api.call("reschedule_session", caller_id, role, {"session_id": "S001", **ask})
            == unknown
        )
    assert api.log_entries() == []


def test_structural_errors_come_first_and_never_depend_on_the_target(api: Service) -> None:
    """A blank id is a malformed request for everyone; which id it might have been is
    never consulted."""
    for student_id in ("", "   ", "S" * 33):
        expect_error(
            api.call("get_roadmap", "P001", "parent", {"student_id": student_id}),
            "invalid_request",
        )
    expect_error(
        api.call("get_roadmap", "P001", "parent", {"student_id": "ST001", "extra": 1}),
        "invalid_request",
    )
    # …and the envelope is checked before any of it.
    expect_error(api.call("get_roadmap", "P999", "parent", {"student_id": "   "}), "forbidden")


def test_the_order_in_which_a_call_can_be_refused(api: Service) -> None:
    """Identity, then arguments, then scope, then the record, then the programme rules."""
    body = {"caller_id": "P001", "role": "parent", "args": {"student_id": "ST001"}}
    expect_error(api.call("get_roadmap", "P999", "parent", body["args"]), "forbidden")
    expect_error(
        api.post_envelope(
            "get_roadmap",
            {"caller_id": "P001", "role": "parent", "args": {"student_id": "ST001", "x": 1}},
        ),
        "invalid_request",
    )
    expect_error(api.call("get_roadmap", "P001", "parent", {"student_id": "ST999"}), "forbidden")
    expect_error(api.call("get_roadmap", "P015", "parent", {"student_id": "ST015"}), "not_found")
    expect_error(
        api.call(
            "reschedule_session",
            "P014",
            "parent",
            {"session_id": "S005", "new_datetime": "2026-12-21T12:00:00+05:30"},
        ),
        "invalid_request",
    )
    assert api.log_entries() == []


def test_list_students_remains_the_way_to_discover_ids(api: Service) -> None:
    for caller_id, role in (("P004", "parent"), ("C02", "coach"), ("ST001", "teen")):
        listed = expect_ok(api.call("list_students", caller_id, role))["students"]
        assert {s["student_id"] for s in listed} == {
            s["student_id"] for s in STUDENTS if circle(s).get(caller_id) == role
        }
