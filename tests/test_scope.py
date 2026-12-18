"""Every student-specific tool refuses callers outside the student's own circle.

The expected scope is recomputed here from the raw fixtures, independently of the
service, for all 33 callers against all 15 students.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from conftest import DATA_DIR, Service, expect_error, expect_ok

STUDENTS = json.loads((DATA_DIR / "students.json").read_text(encoding="utf-8"))
SESSIONS = json.loads((DATA_DIR / "sessions.json").read_text(encoding="utf-8"))
ALL_CALLERS = (
    [(f"ST{number:03d}", "teen") for number in range(1, 16)]
    + [(f"P{number:03d}", "parent") for number in range(1, 16)]
    + [("C01", "coach"), ("C02", "coach"), ("C03", "coach")]
)


def circle(student: dict[str, Any]) -> dict[str, str]:
    """caller_id -> role for everyone allowed to act for this student."""
    return {
        student["student_id"]: "teen",
        student["coach_id"]: "coach",
        **dict.fromkeys(student["parent_ids"], "parent"),
    }


STUDENT_TOOLS = [
    ("get_roadmap", {}),
    ("list_sessions", {"status": "upcoming"}),
    ("get_progress", {"from": "2026-10-01"}),
    ("escalate_to_coach", {"reason": "fees", "summary": "Please call me about the invoice."}),
    ("log_feedback", {"text": "The workshop was great."}),
]


@pytest.mark.parametrize(("tool", "args"), STUDENT_TOOLS, ids=[tool for tool, _ in STUDENT_TOOLS])
def test_exhaustive_scope_matrix(api: Service, tool: str, args: dict) -> None:
    for student in STUDENTS:
        allowed = circle(student)
        for caller_id, role in ALL_CALLERS:
            body = api.call(tool, caller_id, role, {**args, "student_id": student["student_id"]})
            if allowed.get(caller_id) == role:
                # ST015 legitimately has no roadmap; that is the only non-ok answer allowed.
                assert body["ok"] or body["error"]["code"] == "not_found", (
                    tool,
                    caller_id,
                    student,
                )
            else:
                expect_error(body, "forbidden")
    expected_tasks = sum(len(circle(student)) for student in STUDENTS)  # one per in-circle caller
    tasks = [entry for entry in api.log_entries() if entry["action"] == "escalate_to_coach"]
    if tool == "escalate_to_coach":
        assert len(tasks) == expected_tasks  # exactly one per student, from inside the circle


@pytest.mark.parametrize(("tool", "args"), STUDENT_TOOLS, ids=[tool for tool, _ in STUDENT_TOOLS])
@pytest.mark.parametrize(
    "student_id", ["ST999", "ST000", "st001", "ST1", "ST001 ", " ST001", "*", "1 OR 1=1"]
)
def test_unknown_or_malformed_student_id_gets_exactly_a_foreign_students_answer(
    api: Service, tool: str, args: dict, student_id: str
) -> None:
    """No existence oracle: the whole public body, code and message, is the same for an
    id that belongs to another family and one that belongs to nobody."""
    for caller_id, role in (("C01", "coach"), ("P001", "parent"), ("ST001", "teen")):
        foreign_id = next(s["student_id"] for s in STUDENTS if circle(s).get(caller_id) != role)
        foreign = api.call(tool, caller_id, role, {**args, "student_id": foreign_id})
        expect_error(foreign, "forbidden")
        assert api.call(tool, caller_id, role, {**args, "student_id": student_id}) == foreign
    assert api.log_entries() == []


@pytest.mark.parametrize("session_id", ["S001", "S003", "S005"])
def test_reschedule_authorization_matrix(api: Service, session_id: str) -> None:
    session = next(row for row in SESSIONS if row["session_id"] == session_id)
    allowed = circle(next(row for row in STUDENTS if row["student_id"] == session["student_id"]))
    slot = 8
    for caller_id, role in ALL_CALLERS:
        new_datetime = f"2027-01-06T{slot:02d}:00:00+05:30"
        body = api.call(
            "reschedule_session",
            caller_id,
            role,
            {"session_id": session_id, "new_datetime": new_datetime},
        )
        if allowed.get(caller_id) == role:
            assert expect_ok(body)["session"]["start"] == new_datetime
            slot += 1  # each legitimate caller moves it to a different, free time
        else:
            expect_error(body, "forbidden")
    assert len(api.log_entries()) == len(allowed)


def test_refusals_do_not_describe_the_record(api: Service) -> None:
    """A foreign student must not become an information leak through the refusal."""
    first = expect_error(
        api.call("get_roadmap", "P001", "parent", {"student_id": "ST002"}), "forbidden"
    )
    second = expect_error(
        api.call("get_roadmap", "P001", "parent", {"student_id": "ST003"}), "forbidden"
    )
    session = expect_error(
        api.call(
            "reschedule_session",
            "P001",
            "parent",
            {"session_id": "S003", "new_datetime": "2027-01-06T10:00:00+05:30"},
        ),
        "forbidden",
    )
    assert first == second
    for text in (first["message"], session["message"]):
        for private in (
            "Diya",
            "Aarav",
            "Kapoor",
            "Mehta",
            "C01",
            "C02",
            "P002",
            "P003",
            "ST002",
            "ST003",
            "S003",
            "Sneha",
        ):
            assert private not in text


def test_second_parent_of_the_same_student_is_in_scope(api: Service) -> None:
    """ST008 has two parents; both may read, and neither may reach any other student."""
    for parent in ("P006", "P007"):
        assert (
            expect_ok(api.call("list_students", parent, "parent"))["students"][0]["student_id"]
            == "ST008"
        )
        expect_ok(api.call("get_roadmap", parent, "parent", {"student_id": "ST008"}))
        expect_error(
            api.call("get_roadmap", parent, "parent", {"student_id": "ST001"}), "forbidden"
        )


def test_sibling_access_is_not_granted_through_a_shared_parent(api: Service) -> None:
    """ST005 and ST006 share P004, but a teen may never act for a sibling."""
    expect_error(api.call("get_roadmap", "ST005", "teen", {"student_id": "ST006"}), "forbidden")
    expect_error(
        api.call(
            "reschedule_session",
            "ST005",
            "teen",
            {"session_id": "S003", "new_datetime": "2027-01-06T10:00:00+05:30"},
        ),
        "forbidden",
    )


def test_coach_cannot_cross_to_another_coachs_student(api: Service) -> None:
    expect_error(api.call("get_progress", "C01", "coach", {"student_id": "ST003"}), "forbidden")
    expect_error(
        api.call(
            "escalate_to_coach",
            "C01",
            "coach",
            {"student_id": "ST003", "reason": "fees", "summary": "x"},
        ),
        "forbidden",
    )
    assert api.log_entries() == []
