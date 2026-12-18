"""list_students and get_roadmap."""

from __future__ import annotations

import pytest
from conftest import SAMPLE_CALLS, Service, assert_no_private_data, expect_error, expect_ok

STUDENT_KEYS = {"student_id", "name", "grade", "coach_id", "status"}
COACH_ROSTERS = {
    "C01": ["ST001", "ST002", "ST005", "ST008", "ST012"],
    "C02": ["ST003", "ST006", "ST009", "ST011", "ST014"],
    "C03": ["ST004", "ST007", "ST010", "ST013", "ST015"],
}


# ------------------------------------------------------------------ list_students


def test_parent_sees_only_their_child(api: Service) -> None:
    body = api.call("list_students", "P001", "parent")
    assert body == SAMPLE_CALLS[0]["response"]
    assert_no_private_data(body)


def test_parent_of_two_sees_both_in_student_id_order(api: Service) -> None:
    data = expect_ok(api.call("list_students", "P004", "parent"))
    assert [s["student_id"] for s in data["students"]] == ["ST005", "ST006"]


def test_teen_sees_only_themselves(api: Service) -> None:
    for teen in ("ST011", "ST013", "ST015"):
        data = expect_ok(api.call("list_students", teen, "teen"))
        assert [s["student_id"] for s in data["students"]] == [teen]


@pytest.mark.parametrize("coach", sorted(COACH_ROSTERS))
def test_coach_sees_exactly_their_assigned_students(api: Service, coach: str) -> None:
    data = expect_ok(api.call("list_students", coach, "coach"))
    assert [s["student_id"] for s in data["students"]] == COACH_ROSTERS[coach]
    assert all(s["coach_id"] == coach for s in data["students"])


def test_projection_is_exactly_the_sample_shape(api: Service) -> None:
    data = expect_ok(api.call("list_students", "C03", "coach"))
    assert len(data["students"]) == 5
    for student in data["students"]:
        assert set(student) == STUDENT_KEYS
    assert_no_private_data(data)


def test_paused_student_is_listed_with_its_real_status(api: Service) -> None:
    statuses = {
        s["student_id"]: s["status"]
        for s in expect_ok(api.call("list_students", "C03", "coach"))["students"]
    }
    assert statuses == {
        "ST004": "active",
        "ST007": "active",
        "ST010": "active",
        "ST013": "paused",
        "ST015": "active",
    }


@pytest.mark.parametrize(
    ("caller", "role", "query", "expected"),
    [
        ("C02", "coach", "aarav", ["ST003", "ST011"]),  # two Aaravs: both are legitimate hits
        ("C02", "coach", "Aarav Khanna", ["ST011"]),
        ("P011", "parent", "  AARAV   KHANNA ", ["ST011"]),
        ("P011", "parent", "khanna", ["ST011"]),
        ("P001", "parent", "ishaan verma", ["ST001"]),
        ("P001", "parent", "verma ishaan", ["ST001"]),
        ("P001", "parent", "ISH", ["ST001"]),
        ("P001", "parent", "Diya", []),  # exists, but in another family
        ("P001", "parent", "zzz", []),
    ],
)
def test_name_filter_is_tolerant_and_stays_in_scope(
    api: Service, caller: str, role: str, query: str, expected: list
) -> None:
    data = expect_ok(api.call("list_students", caller, role, {"name": query}))
    assert [s["student_id"] for s in data["students"]] == expected


def test_name_filter_does_not_corrupt_the_canonical_identity(api: Service) -> None:
    """The messy source name is trimmed for display, but spelling and id are untouched."""
    student = expect_ok(api.call("list_students", "P011", "parent", {"name": "aarav"}))["students"][
        0
    ]
    assert student == {
        "student_id": "ST011",
        "name": "aarav khanna",
        "grade": 11,
        "coach_id": "C02",
        "status": "active",
    }


# ------------------------------------------------------------------ get_roadmap


def test_teen_reads_own_roadmap_exactly_as_sampled(api: Service) -> None:
    body = api.call("get_roadmap", "ST001", "teen", {"student_id": "ST001"})
    assert body == SAMPLE_CALLS[1]["response"]
    assert_no_private_data(body)


def test_everyone_in_the_circle_gets_the_same_roadmap(api: Service) -> None:
    teen = api.call("get_roadmap", "ST003", "teen", {"student_id": "ST003"})
    assert teen == api.call("get_roadmap", "P003", "parent", {"student_id": "ST003"})
    assert teen == api.call("get_roadmap", "C02", "coach", {"student_id": "ST003"})


@pytest.mark.parametrize(
    ("caller", "role"), [("ST015", "teen"), ("P015", "parent"), ("C03", "coach")]
)
def test_student_without_roadmap_is_not_found_for_legitimate_callers(
    api: Service, caller: str, role: str
) -> None:
    error = expect_error(
        api.call("get_roadmap", caller, role, {"student_id": "ST015"}), "not_found"
    )
    assert "roadmap" in error["message"].lower()


def test_missing_roadmap_is_checked_after_authorization(api: Service) -> None:
    expect_error(api.call("get_roadmap", "P001", "parent", {"student_id": "ST015"}), "forbidden")


def test_paused_student_still_has_a_readable_roadmap(api: Service) -> None:
    data = expect_ok(api.call("get_roadmap", "P013", "parent", {"student_id": "ST013"}))
    assert data["student_id"] == "ST013"
    assert [goal["goal_id"] for goal in data["goals"]] == ["ST013-G1", "ST013-G2"]


def test_roadmap_projection_keys_are_exact_at_every_level(api: Service) -> None:
    data = expect_ok(api.call("get_roadmap", "C01", "coach", {"student_id": "ST001"}))
    assert set(data) == {"student_id", "updated_at", "goals"}
    for goal in data["goals"]:
        assert set(goal) == {"goal_id", "title", "milestones"}
        for milestone in goal["milestones"]:
            assert set(milestone) == {"milestone_id", "title", "status", "due_date"}
            assert milestone["status"] in {"done", "in_progress", "not_started"}
    assert_no_private_data(data)


def test_roadmap_for_a_foreign_coach_is_forbidden_not_not_found(api: Service) -> None:
    expect_error(api.call("get_roadmap", "C01", "coach", {"student_id": "ST003"}), "forbidden")
