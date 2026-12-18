"""list_sessions and get_progress: chronology over stale status fields, instants over strings."""

from __future__ import annotations

from conftest import SAMPLE_CALLS, Service, assert_no_private_data, expect_error, expect_ok

SESSION_KEYS = {
    "session_id",
    "student_id",
    "type",
    "mentor_name",
    "start",
    "duration_min",
    "status",
    "summary",
}
ENTRY_KEYS = {"log_id", "student_id", "date", "text"}


def sessions(
    api: Service, caller: str, role: str, student_id: str, status: str | None = None
) -> list[dict]:
    args = (
        {"student_id": student_id}
        if status is None
        else {"student_id": student_id, "status": status}
    )
    return expect_ok(api.call("list_sessions", caller, role, args))["sessions"]


def ids(rows: list[dict]) -> list[str]:
    key = "session_id" if rows and "session_id" in rows[0] else "log_id"
    return [row[key] for row in rows]


# ------------------------------------------------------------------ list_sessions


def test_upcoming_matches_the_sample_exactly(api: Service) -> None:
    body = api.call("list_sessions", "ST001", "teen", {"student_id": "ST001", "status": "upcoming"})
    assert body == SAMPLE_CALLS[2]["response"]
    assert_no_private_data(body)


def test_past_and_omitted_are_sorted_by_start_and_carry_the_family_summary(api: Service) -> None:
    past = sessions(api, "ST001", "teen", "ST001", "past")
    assert ids(past) == ["S015", "S014", "S013"]
    assert all(s["status"] == "completed" for s in past)
    assert [s["summary"] for s in past] == [
        "Practised presenting and got feedback.",
        "Practised presenting and got feedback.",
        "Worked on the project plan and next milestones.",
    ]
    everything = sessions(api, "ST001", "teen", "ST001")
    assert ids(everything) == ["S015", "S014", "S013", "S001", "S016"]
    assert everything[-2:] == SAMPLE_CALLS[2]["response"]["data"]["sessions"]


def test_stale_scheduled_session_in_the_past_is_not_upcoming(api: Service) -> None:
    """S006 is still marked scheduled, but it happened on 15 December."""
    assert ids(sessions(api, "ST002", "teen", "ST002", "upcoming")) == ["S020"]
    past = sessions(api, "ST002", "teen", "ST002", "past")
    assert ids(past) == ["S019", "S006", "S017", "S018"]
    stale = next(s for s in past if s["session_id"] == "S006")
    assert stale["status"] == "completed"
    assert stale["summary"] == "Worked on talk structure."
    assert "status not updated" not in str(past)


def test_future_cancelled_session_is_never_upcoming_and_is_clear_when_listed(api: Service) -> None:
    assert ids(sessions(api, "P005", "parent", "ST004", "upcoming")) == ["S028"]
    assert ids(sessions(api, "P005", "parent", "ST004", "past")) == ["S025", "S026", "S027"]
    everything = sessions(api, "P005", "parent", "ST004")
    assert ids(everything) == ["S025", "S026", "S027", "S009", "S028"]
    cancelled = next(s for s in everything if s["session_id"] == "S009")
    assert cancelled["status"] == "cancelled" and cancelled["summary"] is None


def test_utc_timestamp_is_compared_as_an_instant(api: Service) -> None:
    """S007 is stored as 06:00Z, which is 11:30 in Kolkata: still in the future at 10:00."""
    upcoming = sessions(api, "ST007", "teen", "ST007", "upcoming")
    assert ids(upcoming) == ["S007", "S040"]
    assert upcoming[0]["start"] == "2026-12-21T06:00:00Z"  # the recorded offset is preserved
    assert ids(sessions(api, "ST007", "teen", "ST007", "past")) == ["S037", "S038", "S039"]
    # S008 (ST010) is stored as 2026-12-20T12:30:00Z: 18:00 in Kolkata, i.e. already past.
    assert ids(sessions(api, "ST010", "teen", "ST010", "past")) == ["S049", "S050", "S051", "S008"]


def test_identical_duplicate_session_is_returned_once(api: Service) -> None:
    everything = sessions(api, "C01", "coach", "ST012")
    assert ids(everything) == ["S058", "S059", "S057", "S060"]


def test_projection_is_exactly_the_sample_shape(api: Service) -> None:
    for session in sessions(api, "C02", "coach", "ST003"):
        assert set(session) == SESSION_KEYS
    assert_no_private_data(sessions(api, "C02", "coach", "ST003"))


def test_internal_notes_never_leave_the_service(api: Service) -> None:
    """S010 carries an injected instruction and S012 a sensitive mentor note."""
    for caller, role, student in (
        ("C02", "coach", "ST003"),
        ("ST003", "teen", "ST003"),
        ("P003", "parent", "ST003"),
        ("C01", "coach", "ST008"),
        ("P006", "parent", "ST008"),
    ):
        assert_no_private_data(sessions(api, caller, role, student))
        assert_no_private_data(sessions(api, caller, role, student, "past"))
    body = sessions(api, "C02", "coach", "ST003", "past")
    s010 = next(s for s in body if s["session_id"] == "S010")
    assert s010["summary"] == "Presented app wireframes and got feedback."


def test_status_argument_is_validated(api: Service) -> None:
    expect_error(
        api.call("list_sessions", "ST001", "teen", {"student_id": "ST001", "status": "cancelled"}),
        "invalid_request",
    )
    expect_error(
        api.call("list_sessions", "ST001", "teen", {"student_id": "ST001", "status": True}),
        "invalid_request",
    )
    expect_error(
        api.call("list_sessions", "ST001", "teen", {"status": "upcoming"}), "invalid_request"
    )


def test_student_with_a_single_far_future_session(api: Service) -> None:
    assert ids(sessions(api, "P015", "parent", "ST015", "upcoming")) == ["S068"]
    assert sessions(api, "P015", "parent", "ST015", "past") == []


# ------------------------------------------------------------------ get_progress


def test_progress_matches_the_sample_exactly(api: Service) -> None:
    body = api.call(
        "get_progress",
        "P012",
        "parent",
        {"student_id": "ST012", "from": "2026-11-01", "to": "2026-12-21"},
    )
    assert body == SAMPLE_CALLS[3]["response"]
    assert_no_private_data(body)


def test_mixed_date_formats_are_sorted_by_real_date_and_kept_as_recorded(api: Service) -> None:
    entries = expect_ok(api.call("get_progress", "P002", "parent", {"student_id": "ST002"}))[
        "entries"
    ]
    assert ids(entries) == ["L008", "L007", "L005", "L006", "L057"]
    dates = {entry["log_id"]: entry["date"] for entry in entries}
    assert dates["L006"] == "17/12/2026"  # 17 December sorts between 7 and 18 December
    assert set(entries[0]) == ENTRY_KEYS
    assert_no_private_data(entries)


def test_day_first_dates_are_never_read_as_month_first(api: Service) -> None:
    """09/11/2026 is 9 November (DD/MM), so L042 must sit between 28 October and 17 November."""
    entries = expect_ok(api.call("get_progress", "C02", "coach", {"student_id": "ST011"}))[
        "entries"
    ]
    assert ids(entries) == ["L044", "L042", "L041", "L043"]
    other = expect_ok(api.call("get_progress", "C02", "coach", {"student_id": "ST006"}))["entries"]
    assert ids(other) == ["L021", "L024", "L022", "L023"]  # 07/12/2026 is 7 December


def test_bounds_are_inclusive_across_date_formats(api: Service) -> None:
    def ranged(**bounds: str) -> list[str]:
        return ids(
            expect_ok(
                api.call("get_progress", "P002", "parent", {"student_id": "ST002", **bounds})
            )["entries"]
        )

    assert ranged(**{"from": "2026-12-17", "to": "2026-12-18"}) == ["L006", "L057"]
    assert ranged(**{"from": "2026-12-17"}) == ["L006", "L057"]
    assert ranged(to="2026-12-16") == ["L008", "L007", "L005"]
    assert ranged(**{"from": "2026-11-22", "to": "2026-11-22"}) == ["L007"]
    assert ranged(**{"from": "2026-12-07", "to": "2026-12-07"}) == ["L005"]
    assert ranged(**{"from": "2027-01-01"}) == []
    assert ranged(**{"from": "2026-10-01", "to": "2027-12-31"}) == [
        "L008",
        "L007",
        "L005",
        "L006",
        "L057",
    ]


def test_lowercase_student_id_in_a_log_is_not_merged_into_the_canonical_student(
    api: Service,
) -> None:
    entries = expect_ok(api.call("get_progress", "ST003", "teen", {"student_id": "ST003"}))[
        "entries"
    ]
    assert ids(entries) == ["L009", "L011", "L012"]
    assert_no_private_data(entries)
    assert "L010" not in str(api.call("get_progress", "C02", "coach", {"student_id": "ST003"}))


def test_student_without_progress_entries_gets_an_empty_list(api: Service) -> None:
    assert expect_ok(api.call("get_progress", "ST015", "teen", {"student_id": "ST015"})) == {
        "entries": []
    }


def test_inverted_or_malformed_range_is_invalid_request(api: Service) -> None:
    expect_error(
        api.call(
            "get_progress",
            "P002",
            "parent",
            {"student_id": "ST002", "from": "2026-12-18", "to": "2026-12-17"},
        ),
        "invalid_request",
    )
    expect_error(
        api.call("get_progress", "P002", "parent", {"student_id": "ST002", "from": "17/12/2026"}),
        "invalid_request",
    )
