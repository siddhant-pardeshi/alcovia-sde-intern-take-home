"""reschedule_session: every rule checked before anything changes, then one atomic, logged move."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import SAMPLE_CALLS, Service, assert_no_private_data, expect_error, expect_ok

S005_ORIGINAL = "2026-12-29T16:30:00+05:30"
FREE = "2027-01-06T10:00:00+05:30"  # a quiet slot: nobody has a session then


def move(
    api: Service, session_id: str, new_datetime: str, caller: str = "P014", role: str = "parent"
) -> dict:
    return api.call(
        "reschedule_session", caller, role, {"session_id": session_id, "new_datetime": new_datetime}
    )


def upcoming(api: Service, caller: str, role: str, student_id: str) -> dict[str, str]:
    rows = expect_ok(
        api.call("list_sessions", caller, role, {"student_id": student_id, "status": "upcoming"})
    )["sessions"]
    return {row["session_id"]: row["start"] for row in rows}


# ------------------------------------------------------------------ the sample


def test_sample_reschedule_reproduces_the_expected_response(api: Service) -> None:
    body = move(api, "S005", "2026-12-28T17:30:00+05:30")
    assert body == SAMPLE_CALLS[5]["response"]
    assert_no_private_data(body)


def test_move_is_visible_in_list_sessions_and_stays_a_future_scheduled_session(
    api: Service,
) -> None:
    expect_ok(move(api, "S005", "2026-12-28T17:30:00+05:30"))
    rows = expect_ok(
        api.call("list_sessions", "ST014", "teen", {"student_id": "ST014", "status": "upcoming"})
    )["sessions"]
    assert [(row["session_id"], row["start"]) for row in rows] == [
        ("S067", "2026-12-26T18:00:00+05:30"),
        ("S005", "2026-12-28T17:30:00+05:30"),  # re-sorted by instant after the move
    ]
    moved = rows[1]
    assert moved["status"] == "scheduled" and moved["summary"] is None
    assert (
        moved["duration_min"] == 45
        and moved["mentor_name"] == "Nikhil Desai"
        and moved["type"] == "mentor_1on1"
    )


def test_new_start_is_echoed_in_the_offset_it_was_given(api: Service) -> None:
    data = expect_ok(move(api, "S005", "2027-01-04T12:00:00Z"))
    assert data["session"]["start"] == "2027-01-04T12:00:00Z"
    assert upcoming(api, "ST014", "teen", "ST014")["S005"] == "2027-01-04T12:00:00Z"


# ------------------------------------------------------------------ what cannot be moved


@pytest.mark.parametrize(
    ("session_id", "caller", "role"),
    [
        ("S006", "ST002", "teen"),  # stale `scheduled` row that already happened
        ("S006", "P002", "parent"),
        ("S009", "P005", "parent"),  # cancelled, in the future
        ("S009", "C03", "coach"),
        ("S013", "ST001", "teen"),  # completed
        ("S011", "P009", "parent"),  # completed with null notes
        ("S057", "C01", "coach"),  # completed; its identical duplicate row is collapsed
    ],
)
def test_sessions_that_are_not_upcoming_cannot_be_moved(
    api: Service, session_id: str, caller: str, role: str
) -> None:
    expect_error(move(api, session_id, FREE, caller, role), "invalid_request")
    assert api.log_entries() == []


def test_cancelled_session_gets_its_own_explanation(api: Service) -> None:
    error = expect_error(move(api, "S009", FREE, "P005", "parent"), "invalid_request")
    assert "cancelled" in error["message"].lower()
    error = expect_error(move(api, "S006", FREE, "ST002", "teen"), "invalid_request")
    assert "taken place" in error["message"].lower()


@pytest.mark.parametrize("session_id", ["S999", "s005", "S5", "S005 ", "S001,S005"])
def test_unknown_session_id_gets_exactly_a_foreign_sessions_answer(
    api: Service, session_id: str
) -> None:
    """P014 may move S005 but not S003: an id that matches nothing must look like S003."""
    foreign = move(api, "S003", FREE)
    expect_error(foreign, "forbidden")
    assert move(api, session_id, FREE) == foreign
    assert api.log_entries() == []


@pytest.mark.parametrize(
    "new_datetime",
    [
        "2026-12-28T17:30:00",  # no offset
        "2026-12-28",  # a date, not a time
        "28/12/2026 17:30",
        "2026-12-28 17:30:00+05:30",  # space instead of T
        "2026-12-28T17:30:00+05",  # hour-only offset
        "tomorrow 5pm",
        "2026-12-28T25:00:00+05:30",  # not a real time
    ],
)
def test_new_datetime_must_be_a_strict_instant_with_an_offset(
    api: Service, new_datetime: str
) -> None:
    error = expect_error(move(api, "S005", new_datetime), "invalid_request")
    assert "new_datetime" in error["message"]
    assert api.log_entries() == []


def test_no_op_move_is_rejected(api: Service) -> None:
    expect_error(move(api, "S005", S005_ORIGINAL), "invalid_request")


def test_no_op_is_detected_across_offsets(api: Service) -> None:
    """16:30+05:30 and 11:00Z are the same instant."""
    expect_error(move(api, "S005", "2026-12-29T11:00:00Z"), "invalid_request")
    assert api.log_entries() == []


def test_too_little_notice_is_refused_with_the_earliest_allowed_time(api: Service) -> None:
    error = expect_error(move(api, "S005", "2026-12-21T21:59:00+05:30"), "invalid_request")
    assert "12 hours" in error["message"]
    assert "2026-12-21T22:00:00+05:30" in error["message"]


def test_exactly_twelve_hours_notice_is_allowed(api: Service) -> None:
    data = expect_ok(move(api, "S005", "2026-12-21T22:00:00+05:30"))
    assert data["session"]["start"] == "2026-12-21T22:00:00+05:30"


def test_target_in_the_past_is_refused(api: Service) -> None:
    expect_error(move(api, "S005", "2026-12-20T10:00:00+05:30"), "invalid_request")


def test_notice_clock_uses_instants_not_clock_faces(api: Service) -> None:
    """22:00 in Kolkata is 16:30Z: exactly twelve hours away, so it is allowed."""
    expect_ok(move(api, "S005", "2026-12-21T16:30:00Z"))
    expect_error(move(api, "S067", "2026-12-21T16:29:00Z"), "invalid_request")


@pytest.mark.parametrize(
    "new_datetime",
    [
        "2026-12-30T10:00:00+05:30",  # the break's first day
        "2026-12-31T10:00:00+05:30",
        "2027-01-01T10:00:00+05:30",
        "2027-01-02T10:00:00+05:30",
        "2027-01-03T23:30:00+05:30",  # the break's last day, inclusive
        "2026-12-29T20:00:00Z",  # 01:30 on 30 December in Kolkata
        "2026-12-29T18:30:00Z",  # midnight starting 30 December in Kolkata
    ],
)
def test_winter_break_dates_are_refused_by_programme_local_date(
    api: Service, new_datetime: str
) -> None:
    error = expect_error(move(api, "S001", new_datetime, "ST001", "teen"), "invalid_request")
    assert "30 December" in error["message"] and "3 January" in error["message"]
    assert api.log_entries() == []


@pytest.mark.parametrize(
    "new_datetime",
    ["2026-12-29T23:30:00+05:30", "2027-01-04T00:00:00+05:30", "2026-12-29T18:29:00Z"],
)
def test_either_side_of_the_break_is_allowed(api: Service, new_datetime: str) -> None:
    expect_ok(move(api, "S001", new_datetime, "ST001", "teen"))


def test_student_conflict(api: Service) -> None:
    # S016 is ST001's other session, with a different mentor.
    error = expect_error(
        move(api, "S001", "2027-01-05T17:30:00+05:30", "ST001", "teen"), "invalid_request"
    )
    assert "student" in error["message"].lower()
    expect_error(
        move(api, "S001", "2027-01-05T18:00:00+05:30", "ST001", "teen"), "invalid_request"
    )  # partial overlap


def test_mentor_conflict_across_families(api: Service) -> None:
    # S002 belongs to ST005 but shares mentor M01 with S001; the reply must not say whose it is.
    error = expect_error(
        move(api, "S001", "2026-12-26T16:20:00+05:30", "ST001", "teen"), "invalid_request"
    )
    assert "mentor" in error["message"].lower()
    for private in ("ST005", "Kabir", "Sethi", "S002", "Karan"):
        assert private not in error["message"]
    expect_ok(
        move(api, "S001", "2026-12-26T16:45:00+05:30", "ST001", "teen")
    )  # back-to-back is fine


def test_cancelled_session_frees_its_slot(api: Service) -> None:
    # S009 (cancelled) sits at 23 Dec 18:00; moving S028 there must not count it as a clash.
    expect_ok(move(api, "S028", "2026-12-23T18:00:00+05:30", "P005", "parent"))


def test_the_session_being_moved_does_not_clash_with_itself(api: Service) -> None:
    expect_ok(
        move(api, "S001", "2026-12-22T18:30:00+05:30", "ST001", "teen")
    )  # overlaps its own old slot


# ------------------------------------------------------------------ monthly limit


def test_three_reschedules_then_the_limit(api: Service) -> None:
    slots = ["2027-01-06T08:00:00+05:30", "2027-01-06T09:00:00+05:30", "2027-01-06T11:00:00+05:30"]
    for slot in slots:
        expect_ok(move(api, "S003", slot, "P004", "parent"))
    error = expect_error(
        move(api, "S003", "2027-01-06T12:00:00+05:30", "P004", "parent"), "invalid_request"
    )
    assert "3" in error["message"] and "month" in error["message"]
    assert len(api.log_entries()) == 3
    assert (
        upcoming(api, "ST006", "teen", "ST006")["S003"] == slots[-1]
    )  # the refused move changed nothing


def test_limit_is_per_student_and_shared_by_everyone_in_the_circle(api: Service) -> None:
    expect_ok(move(api, "S003", "2027-01-06T08:00:00+05:30", "ST006", "teen"))
    expect_ok(move(api, "S004", "2027-01-06T09:00:00+05:30", "P004", "parent"))
    expect_ok(move(api, "S036", "2027-01-06T11:00:00+05:30", "C02", "coach"))
    for session_id in ("S003", "S004", "S036"):
        expect_error(
            move(api, session_id, "2027-01-07T08:00:00+05:30", "ST006", "teen"), "invalid_request"
        )
    expect_ok(
        move(api, "S001", "2027-01-07T09:00:00+05:30", "ST001", "teen")
    )  # another student is unaffected


def test_failed_attempts_do_not_count_towards_the_limit(api: Service) -> None:
    expect_error(
        move(api, "S003", "2026-12-21T11:00:00+05:30", "P004", "parent"), "invalid_request"
    )  # too soon
    expect_error(
        move(api, "S003", "2026-12-31T11:00:00+05:30", "P004", "parent"), "invalid_request"
    )  # winter break
    expect_error(move(api, "S003", FREE, "P001", "parent"), "forbidden")  # not their child
    for hour in (8, 9, 11):
        expect_ok(move(api, "S003", f"2027-01-06T{hour:02d}:00:00+05:30", "P004", "parent"))
    expect_error(
        move(api, "S003", "2027-01-06T12:00:00+05:30", "P004", "parent"), "invalid_request"
    )


def test_limit_resets_with_the_dataset(api: Service) -> None:
    for hour in (8, 9, 11):
        expect_ok(move(api, "S003", f"2027-01-06T{hour:02d}:00:00+05:30", "P004", "parent"))
    expect_error(
        move(api, "S003", "2027-01-06T12:00:00+05:30", "P004", "parent"), "invalid_request"
    )
    api.reset()
    expect_ok(move(api, "S003", "2027-01-06T12:00:00+05:30", "P004", "parent"))


# ------------------------------------------------------------------ atomicity and audit


def test_refused_move_leaves_the_session_and_the_log_untouched(api: Service) -> None:
    before = expect_ok(api.call("list_sessions", "ST014", "teen", {"student_id": "ST014"}))[
        "sessions"
    ]
    expect_error(move(api, "S005", "2026-12-31T10:00:00+05:30"), "invalid_request")
    after = expect_ok(api.call("list_sessions", "ST014", "teen", {"student_id": "ST014"}))[
        "sessions"
    ]
    assert after == before
    assert api.log_entries() == []


def test_successful_move_writes_exactly_one_audit_entry(api: Service) -> None:
    expect_ok(move(api, "S005", "2026-12-28T17:30:00+05:30"))
    (entry,) = api.log_entries()
    assert entry == {
        "action": "reschedule_session",
        "timestamp": "2026-12-21T10:00:00+05:30",
        "actor_id": "P014",
        "role": "parent",
        "session_id": "S005",
        "student_id": "ST014",
        "old_start": S005_ORIGINAL,
        "new_start": "2026-12-28T17:30:00+05:30",
    }


def test_reset_restores_the_original_time(api: Service) -> None:
    expect_ok(move(api, "S005", "2026-12-28T17:30:00+05:30"))
    api.reset()
    assert upcoming(api, "P014", "parent", "ST014")["S005"] == S005_ORIGINAL
    assert api.log_entries() == []


# ------------------------------------------------------------------ concurrency


def test_concurrent_valid_moves_all_land_with_one_line_each(api: Service) -> None:
    jobs = [
        ("S001", "ST001", "teen"),
        ("S002", "P004", "parent"),
        ("S020", "P002", "parent"),
        ("S024", "C02", "coach"),
        ("S028", "P005", "parent"),
        ("S032", "P004", "parent"),
        ("S036", "C02", "coach"),
        ("S040", "ST007", "teen"),
        ("S044", "P006", "parent"),
        ("S048", "P009", "parent"),
        ("S052", "P010", "parent"),
        ("S067", "P014", "parent"),
    ]  # twelve sessions, each given its own quiet hour so nothing can clash
    proposals = [
        (session_id, f"2027-01-06T{8 + index:02d}:00:00+05:30", caller, role)
        for index, (session_id, caller, role) in enumerate(jobs)
    ]
    with ThreadPoolExecutor(max_workers=12) as pool:
        bodies = list(pool.map(lambda job: move(api, job[0], job[1], job[2], job[3]), proposals))
    assert [body for body in bodies if not body["ok"]] == []
    entries = api.log_entries()
    assert len(entries) == len(jobs)
    assert {entry["session_id"]: entry["new_start"] for entry in entries} == {
        job[0]: job[1] for job in proposals
    }


def test_concurrent_storm_on_one_student_respects_the_monthly_limit(api: Service) -> None:
    """Ten parallel requests for ST006: exactly three may succeed, whatever the interleaving."""
    sessions = ["S003", "S004", "S036"] * 4
    proposals = [  # every proposal is valid on its own, each in its own slot
        (session_id, f"2027-01-{6 + index // 8:02d}T{8 + index % 8:02d}:00:00+05:30")
        for index, session_id in enumerate(sessions[:10])
    ]
    with ThreadPoolExecutor(max_workers=10) as pool:
        bodies = list(pool.map(lambda job: move(api, job[0], job[1], "P004", "parent"), proposals))
    refused = [body for body in bodies if not body["ok"]]
    assert len(refused) == 7
    assert all(
        body["error"]["code"] == "invalid_request" and "3" in body["error"]["message"]
        for body in refused
    )
    assert len(api.log_entries()) == 3
