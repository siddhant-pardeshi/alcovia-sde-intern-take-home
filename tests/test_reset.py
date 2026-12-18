"""POST /reset restores the original dataset, the counters and the log — exactly and repeatedly."""

from __future__ import annotations

from conftest import Service, expect_ok


def snapshot(api: Service) -> dict:
    """A broad read-only fingerprint of the whole runtime state."""
    return {
        "students": api.call("list_students", "C01", "coach"),
        "students_2": api.call("list_students", "C02", "coach"),
        "students_3": api.call("list_students", "C03", "coach"),
        "sessions": api.call("list_sessions", "ST014", "teen", {"student_id": "ST014"}),
        "roadmap": api.call("get_roadmap", "ST001", "teen", {"student_id": "ST001"}),
        "progress": api.call("get_progress", "C02", "coach", {"student_id": "ST006"}),
        "faqs": api.call("search_faqs", "C01", "coach", {"query": "session"}),
    }


def do_mixed_actions(api: Service) -> None:
    expect_ok(
        api.call(
            "reschedule_session",
            "P014",
            "parent",
            {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
        )
    )
    expect_ok(
        api.call(
            "escalate_to_coach",
            "P009",
            "parent",
            {"student_id": "ST009", "reason": "fees", "summary": "Please call."},
        )
    )
    expect_ok(
        api.call(
            "escalate_to_coach",
            "ST001",
            "teen",
            {"student_id": "ST001", "reason": "other", "summary": "Thanks."},
        )
    )
    expect_ok(
        api.call("log_feedback", "ST010", "teen", {"student_id": "ST010", "text": "Too fast."})
    )
    expect_ok(api.call("log_feedback", "P010", "parent", {"student_id": "ST010", "text": "Great."}))
    expect_ok(
        api.call(
            "reschedule_session",
            "P004",
            "parent",
            {"session_id": "S003", "new_datetime": "2027-01-06T08:00:00+05:30"},
        )
    )
    expect_ok(
        api.call(
            "reschedule_session",
            "C02",
            "coach",
            {"session_id": "S004", "new_datetime": "2027-01-06T09:00:00+05:30"},
        )
    )
    expect_ok(
        api.call(
            "reschedule_session",
            "ST006",
            "teen",
            {"session_id": "S036", "new_datetime": "2027-01-06T11:00:00+05:30"},
        )
    )


def test_reset_after_a_sequence_of_actions_restores_everything(api: Service) -> None:
    pristine = snapshot(api)
    do_mixed_actions(api)
    assert len(api.log_entries()) == 8
    assert snapshot(api) != pristine

    assert api.http.post("/reset").json() == {"ok": True}
    assert snapshot(api) == pristine
    assert api.log_path.exists() and api.log_path.read_text(encoding="utf-8") == ""
    # counters are back to zero
    assert (
        expect_ok(
            api.call(
                "escalate_to_coach",
                "P009",
                "parent",
                {"student_id": "ST009", "reason": "fees", "summary": "x"},
            )
        )["task"]["task_id"]
        == "T-0001"
    )
    # and the reschedule allowance is whole again
    expect_ok(
        api.call(
            "reschedule_session",
            "ST006",
            "teen",
            {"session_id": "S036", "new_datetime": "2027-01-06T11:00:00+05:30"},
        )
    )


def test_reset_is_idempotent(api: Service) -> None:
    pristine = snapshot(api)
    do_mixed_actions(api)
    for _ in range(3):
        assert api.http.post("/reset").json() == {"ok": True}
    assert snapshot(api) == pristine
    assert api.log_entries() == []


def test_reset_ignores_a_request_body(api: Service) -> None:
    response = api.http.post("/reset", json={"caller_id": "P001", "role": "parent", "args": {}})
    assert response.status_code == 200 and response.json() == {"ok": True}


def test_reset_recreates_a_deleted_log_file(api: Service) -> None:
    expect_ok(api.call("log_feedback", "ST010", "teen", {"student_id": "ST010", "text": "x"}))
    api.log_path.unlink()
    api.reset()
    assert api.log_path.exists() and api.log_entries() == []
    expect_ok(api.call("log_feedback", "ST010", "teen", {"student_id": "ST010", "text": "y"}))
    assert [entry["feedback_id"] for entry in api.log_entries()] == ["FB-0001"]


def test_state_is_isolated_between_tests(api: Service) -> None:
    """This test runs after the ones above; the autouse reset must have wiped their actions."""
    assert api.log_entries() == []
    # A no-op refusal would mean S036 was still sitting at 11:00 from an earlier test.
    expect_ok(
        api.call(
            "reschedule_session",
            "ST006",
            "teen",
            {"session_id": "S036", "new_datetime": "2027-01-06T11:00:00+05:30"},
        )
    )
