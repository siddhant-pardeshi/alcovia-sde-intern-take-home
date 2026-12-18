"""Data-quality rules, each proven against a deliberately broken copy of the fixtures."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import DATA_DIR, Service, expect_error, expect_ok, rewrite


def rows(name: str) -> list[dict]:
    return json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))


def student_ids(api: Service, caller: str, role: str) -> list[str]:
    return [s["student_id"] for s in expect_ok(api.call("list_students", caller, role))["students"]]


# ------------------------------------------------------------------ the real data


def test_registry_scope_comes_from_both_sides_of_the_relationship() -> None:
    from app.policy import build_registry
    from app.records import Coach, Parent, Student

    callers = build_registry(
        [Student.model_validate(r) for r in rows("students")],
        [Parent.model_validate(r) for r in rows("parents")],
        [Coach.model_validate(r) for r in rows("coaches")],
    )
    assert callers["ST004"].student_ids == frozenset({"ST004"}) and callers["ST004"].role == "teen"
    assert (
        callers["P004"].student_ids == frozenset({"ST005", "ST006"})
        and callers["P004"].role == "parent"
    )
    assert callers["P007"].student_ids == frozenset({"ST008"})
    assert callers["C01"].student_ids == frozenset({"ST001", "ST002", "ST005", "ST008", "ST012"})
    assert len(callers) == 33


def test_freshest_version_wins_when_a_question_was_published_twice() -> None:
    from app.policy import collapse_superseded
    from app.records import Faq

    current = collapse_superseded([Faq.model_validate(r) for r in rows("faqs")])
    ids = [faq.faq_id for faq in current]
    assert len(ids) == 22 and not {"F002", "F003"} & set(ids)
    assert {"F017", "F018"} <= set(ids)
    assert ids == sorted(ids)


# ------------------------------------------------------------------ planted faults


def test_stale_policy_applies_only_when_it_is_the_freshest_one_left(
    service_factory, fixtures_copy: Path
) -> None:
    """Remove F017 and the programme is genuinely back on F002's 24 hours / 2 a month."""
    rewrite(fixtures_copy, "faqs", lambda faqs: [f for f in faqs if f["faq_id"] != "F017"])
    api = service_factory(fixtures_copy)

    def move(new_datetime: str) -> dict:
        return api.call(
            "reschedule_session",
            "P014",
            "parent",
            {"session_id": "S005", "new_datetime": new_datetime},
        )

    error = expect_error(move("2026-12-22T09:59:00+05:30"), "invalid_request")
    assert "24 hours" in error["message"]
    expect_ok(move("2026-12-22T10:00:00+05:30"))  # exactly 24 hours after the fixed now
    expect_ok(move("2026-12-23T10:00:00+05:30"))
    error = expect_error(move("2026-12-24T10:00:00+05:30"), "invalid_request")
    assert "2" in error["message"]
    assert (
        api.call("search_faqs", "ST001", "teen", {"query": "reschedule"})["data"]["results"][0][
            "faq_id"
        ]
        == "F002"
    )


@pytest.mark.parametrize("side", ["parents", "students"])
def test_a_one_sided_parent_link_grants_nothing(
    service_factory, fixtures_copy: Path, side: str
) -> None:
    def plant(records: list[dict]) -> list[dict]:
        if side == "parents":
            return [
                {**r, "student_ids": [*r["student_ids"], "ST003"]}
                if r["parent_id"] == "P001"
                else r
                for r in records
            ]
        return [
            {**r, "parent_ids": [*r["parent_ids"], "P001"]} if r["student_id"] == "ST003" else r
            for r in records
        ]

    rewrite(fixtures_copy, side, plant)
    api = service_factory(fixtures_copy)
    assert student_ids(api, "P001", "parent") == ["ST001"]
    expect_error(api.call("get_roadmap", "P001", "parent", {"student_id": "ST003"}), "forbidden")
    expect_error(
        api.call("log_feedback", "P001", "parent", {"student_id": "ST003", "text": "x"}),
        "forbidden",
    )


@pytest.mark.parametrize("side", ["coaches", "students"])
def test_a_one_sided_coach_assignment_grants_nothing(
    service_factory, fixtures_copy: Path, side: str
) -> None:
    def plant(records: list[dict]) -> list[dict]:
        if side == "coaches":
            return [
                {**r, "student_ids": [*r["student_ids"], "ST003"]} if r["coach_id"] == "C01" else r
                for r in records
            ]
        return [{**r, "coach_id": "C01"} if r["student_id"] == "ST003" else r for r in records]

    rewrite(fixtures_copy, side, plant)
    api = service_factory(fixtures_copy)
    assert "ST003" not in student_ids(api, "C01", "coach")
    expect_error(api.call("get_progress", "C01", "coach", {"student_id": "ST003"}), "forbidden")
    # The genuine coach keeps access unless the student row itself was moved away from them.
    body = api.call("get_progress", "C02", "coach", {"student_id": "ST003"})
    assert (body["ok"]) == (side == "coaches")


def test_unknown_audience_is_treated_as_internal(service_factory, fixtures_copy: Path) -> None:
    rewrite(
        fixtures_copy,
        "faqs",
        lambda faqs: [{**f, "audience": "staff"} if f["faq_id"] == "F015" else f for f in faqs],
    )
    api = service_factory(fixtures_copy)
    assert (
        expect_ok(api.call("search_faqs", "ST001", "teen", {"query": "sibling discount"}))[
            "results"
        ]
        == []
    )
    assert (
        expect_ok(api.call("search_faqs", "P001", "parent", {"query": "sibling discount"}))[
            "results"
        ]
        == []
    )
    assert (
        expect_ok(api.call("search_faqs", "C01", "coach", {"query": "sibling discount"}))[
            "results"
        ][0]["faq_id"]
        == "F015"
    )


def test_unreadable_progress_dates_are_left_out_rather_than_guessed(
    service_factory, fixtures_copy: Path
) -> None:
    planted = [
        {
            "log_id": "L900",
            "student_id": "ST001",
            "date": "2026/13/45",
            "text": "impossible date",
            "logged_by": "C01",
        },
        {
            "log_id": "L901",
            "student_id": "ST001",
            "date": "12/25/2026",
            "text": "month-first shape",
            "logged_by": "C01",
        },
        {
            "log_id": "L902",
            "student_id": "ST001",
            "date": "",
            "text": "no date",
            "logged_by": "C01",
        },
    ]
    rewrite(fixtures_copy, "progress_logs", lambda logs: [*logs, *planted])
    api = service_factory(fixtures_copy)
    entries = expect_ok(api.call("get_progress", "C01", "coach", {"student_id": "ST001"}))[
        "entries"
    ]
    assert [e["log_id"] for e in entries] == ["L001", "L003", "L002", "L004"]
    assert "impossible" not in json.dumps(entries)


def test_conflicting_duplicate_session_ids_withdraw_the_record_and_ask_for_clarification(
    service_factory, fixtures_copy: Path
) -> None:
    rewrite(
        fixtures_copy,
        "sessions",
        lambda sessions: [*sessions, {**sessions[0], "start": "2026-12-23T18:00:00+05:30"}],
    )
    api = service_factory(fixtures_copy)
    listed = expect_ok(api.call("list_sessions", "ST001", "teen", {"student_id": "ST001"}))[
        "sessions"
    ]
    assert "S001" not in {s["session_id"] for s in listed}
    expect_error(
        api.call(
            "reschedule_session",
            "ST001",
            "teen",
            {"session_id": "S001", "new_datetime": "2027-01-06T10:00:00+05:30"},
        ),
        "needs_clarification",
    )
    assert api.log_entries() == []


def test_sessions_are_ordered_by_instant_not_by_string(
    service_factory, fixtures_copy: Path
) -> None:
    """19:30 in Kolkata written as 14:00Z sorts after 18:00+05:30 although '14' < '18' as text."""
    later_instant_that_sorts_first_as_text = {
        "session_id": "S900",
        "student_id": "ST001",
        "mentor_id": "M09",
        "mentor_name": "Test Mentor",
        "type": "mentor_1on1",
        "start": "2026-12-22T14:00:00Z",
        "duration_min": 45,
        "status": "scheduled",
        "internal_note": "",
        "summary_for_family": "",
    }
    rewrite(
        fixtures_copy,
        "sessions",
        lambda sessions: [*sessions, later_instant_that_sorts_first_as_text],
    )
    api = service_factory(fixtures_copy)
    listed = expect_ok(
        api.call("list_sessions", "ST001", "teen", {"student_id": "ST001", "status": "upcoming"})
    )["sessions"]
    assert [(s["session_id"], s["start"]) for s in listed] == [
        ("S001", "2026-12-22T18:00:00+05:30"),
        ("S900", "2026-12-22T14:00:00Z"),
        ("S016", "2027-01-05T17:30:00+05:30"),
    ]


def test_an_id_registered_under_two_roles_can_do_nothing(
    service_factory, fixtures_copy: Path
) -> None:
    rewrite(
        fixtures_copy,
        "coaches",
        lambda coaches: [
            *coaches,
            {
                "coach_id": "P001",
                "name": "Duplicate",
                "email": "d@example.com",
                "student_ids": ["ST002"],
            },
        ],
    )
    api = service_factory(fixtures_copy)
    expect_error(api.call("list_students", "P001", "parent"), "forbidden")
    expect_error(api.call("list_students", "P001", "coach"), "forbidden")
    expect_error(api.call("get_roadmap", "P001", "parent", {"student_id": "ST001"}), "forbidden")


def test_service_refuses_to_start_on_fixtures_it_cannot_type(tmp_path: Path) -> None:
    import shutil

    from pydantic import ValidationError

    from app.store import Store

    broken = tmp_path / "data"
    shutil.copytree(DATA_DIR, broken)
    rewrite(
        broken, "sessions", lambda sessions: [{**sessions[0], "start": "yesterday"}, *sessions[1:]]
    )
    with pytest.raises(ValidationError):
        Store(broken, tmp_path / "log.jsonl")
