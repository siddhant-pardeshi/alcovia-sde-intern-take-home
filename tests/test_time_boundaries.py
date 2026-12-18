"""Where "upcoming" ends, and how far the winter break reaches.

The fixtures contain no session that is in progress at the programme's fixed time, so
these tests replace ST015's sessions with their own, planted around it. `now` is
2026-12-21T10:00:00+05:30.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import Service, expect_error, expect_ok, rewrite

from app.records import Session
from app.scheduling import effective_status, has_started, is_upcoming
from app.timeutil import parse_instant

NOW_LOCAL = "2026-12-21T10:00:00+05:30"
NOW_UTC = "2026-12-21T04:30:00Z"  # the same instant, written the way S007 is
DAY = "2026-12-21"

# Sessions given to ST015, which starts with none. (id, start, minutes, status)
PLANTED = [
    ("B-ENDED", f"{DAY}T09:00:00+05:30", 45, "completed"),
    ("B-STALE", f"{DAY}T08:00:00+05:30", 45, "scheduled"),  # happened; never marked
    ("B-PROGRESS", f"{DAY}T09:30:00+05:30", 45, "scheduled"),  # ends at 10:15
    ("B-STARTING", NOW_LOCAL, 45, "scheduled"),  # starts exactly now
    ("B-STARTING-Z", NOW_UTC, 30, "scheduled"),  # the same instant in another offset
    ("B-NEXT-MINUTE", f"{DAY}T10:01:00+05:30", 30, "scheduled"),
    ("B-TODAY-NOON", f"{DAY}T12:00:00+05:30", 45, "scheduled"),
    ("B-CANCELLED", f"{DAY}T12:00:00+05:30", 45, "cancelled"),  # future, but off the calendar
    ("B-TOMORROW", "2026-12-22T12:00:00+05:30", 45, "scheduled"),
]
FREE = "2027-01-06T14:00:00+05:30"


@pytest.fixture
def boundaries(service_factory, fixtures_copy: Path) -> Service:
    rows = [
        {
            "session_id": session_id,
            "student_id": "ST015",
            "mentor_id": "M98",
            "mentor_name": "Boundary Mentor",
            "type": "mentor_1on1",
            "start": start,
            "duration_min": minutes,
            "status": status,
            "summary_for_family": None,
        }
        for session_id, start, minutes, status in PLANTED
    ]

    def plant(sessions: list) -> list:
        # ST015's own session makes way, so what is listed is exactly what is planted.
        return [row for row in sessions if row["student_id"] != "ST015"] + rows

    rewrite(fixtures_copy, "sessions", plant)
    return service_factory(fixtures_copy)


def listed(api: Service, status: str | None = None) -> dict[str, dict]:
    args = {"student_id": "ST015"} | ({"status": status} if status else {})
    rows = expect_ok(api.call("list_sessions", "P015", "parent", args))["sessions"]
    return {row["session_id"]: row for row in rows}


def test_started_means_past_however_long_the_session_runs(boundaries: Service) -> None:
    upcoming = listed(boundaries, "upcoming")
    assert list(upcoming) == ["B-NEXT-MINUTE", "B-TODAY-NOON", "B-TOMORROW"]
    assert set(listed(boundaries, "past")) == {
        "B-STALE",
        "B-ENDED",
        "B-PROGRESS",
        "B-STARTING",
        "B-STARTING-Z",
    }
    everything = listed(boundaries)
    assert len(everything) == len(PLANTED)  # the cancelled one appears only unfiltered
    assert everything["B-CANCELLED"]["status"] == "cancelled"
    assert {
        everything[s]["status"] for s in ("B-STARTING", "B-STARTING-Z", "B-PROGRESS", "B-STALE")
    } == {"completed"}
    assert everything["B-NEXT-MINUTE"]["status"] == "scheduled"


@pytest.mark.parametrize(
    "session_id", ["B-STARTING", "B-STARTING-Z", "B-PROGRESS", "B-ENDED", "B-STALE"]
)
def test_a_session_that_has_started_cannot_be_moved(boundaries: Service, session_id: str) -> None:
    error = expect_error(
        boundaries.call(
            "reschedule_session", "ST015", "teen", {"session_id": session_id, "new_datetime": FREE}
        ),
        "invalid_request",
    )
    assert "has started" in error["message"]
    assert (
        listed(boundaries)[session_id]["start"]
        == dict((row[0], row[1]) for row in PLANTED)[session_id]
    )
    assert boundaries.log_entries() == []


def test_a_cancelled_session_is_neither_upcoming_nor_movable(boundaries: Service) -> None:
    assert "B-CANCELLED" not in listed(boundaries, "upcoming")
    error = expect_error(
        boundaries.call(
            "reschedule_session",
            "ST015",
            "teen",
            {"session_id": "B-CANCELLED", "new_datetime": FREE},
        ),
        "invalid_request",
    )
    assert "cancelled" in error["message"].lower()
    assert boundaries.log_entries() == []


def test_a_session_one_minute_ahead_is_still_upcoming_and_movable(boundaries: Service) -> None:
    moved = expect_ok(
        boundaries.call(
            "reschedule_session",
            "P015",
            "parent",
            {"session_id": "B-NEXT-MINUTE", "new_datetime": FREE},
        )
    )["session"]
    assert moved["start"] == FREE and moved["status"] == "scheduled"
    assert [entry["old_start"] for entry in boundaries.log_entries()] == [f"{DAY}T10:01:00+05:30"]
    assert "B-NEXT-MINUTE" in listed(boundaries, "upcoming")


# ------------------------------------------------------------------ the winter break recurs


@pytest.mark.parametrize(
    "new_datetime",
    [
        "2027-12-30T10:00:00+05:30",
        "2027-12-31T10:00:00+05:30",
        "2028-01-01T10:00:00+05:30",
        "2028-01-02T10:00:00+05:30",
        "2028-01-03T23:30:00+05:30",
        "2028-12-30T10:00:00+05:30",  # and the year after
        "2029-01-03T10:00:00+05:30",
        "2027-12-29T20:00:00Z",  # 01:30 on 30 December in Kolkata, a year on
        "2027-12-29T18:30:00Z",  # midnight starting 30 December in Kolkata, a year on
    ],
)
def test_the_winter_break_comes_round_every_year(api: Service, new_datetime: str) -> None:
    error = expect_error(
        api.call(
            "reschedule_session",
            "P014",
            "parent",
            {"session_id": "S005", "new_datetime": new_datetime},
        ),
        "invalid_request",
    )
    assert "30 December" in error["message"] and "3 January" in error["message"]
    assert api.log_entries() == []


@pytest.mark.parametrize(
    "new_datetime",
    [
        "2027-12-29T23:30:00+05:30",
        "2028-01-04T00:00:00+05:30",
        "2028-12-29T18:00:00+05:30",
        "2029-01-04T09:00:00+05:30",
        "2028-01-03T18:30:00Z",  # midnight starting 4 January in Kolkata, a year on
    ],
)
def test_either_side_of_a_later_winter_break_is_still_allowed(
    api: Service, new_datetime: str
) -> None:
    moved = expect_ok(
        api.call(
            "reschedule_session",
            "P014",
            "parent",
            {"session_id": "S005", "new_datetime": new_datetime},
        )
    )["session"]
    assert moved["start"] == new_datetime


def test_a_break_inside_one_year_is_read_the_same_way(service_factory, fixtures_copy: Path) -> None:
    """The rule is a recurring (month, day) window, not a hard-coded winter date."""

    def replant(rows: list) -> list:
        for row in rows:
            if row["faq_id"] == "F016":
                row["answer"] = "There are no sessions from 1 July to 15 July."
        return rows

    rewrite(fixtures_copy, "faqs", replant)
    api = service_factory(fixtures_copy)
    error = expect_error(
        api.call(
            "reschedule_session",
            "P014",
            "parent",
            {"session_id": "S005", "new_datetime": "2027-07-10T18:00:00+05:30"},
        ),
        "invalid_request",
    )
    assert "1 July to 15 July" in error["message"]
    for allowed in ("2027-06-30T18:00:00+05:30", "2028-07-16T18:00:00+05:30"):
        assert (
            expect_ok(
                api.call(
                    "reschedule_session",
                    "P014",
                    "parent",
                    {"session_id": "S005", "new_datetime": allowed},
                )
            )["session"]["start"]
            == allowed
        )
        api.reset()


def test_time_is_always_compared_as_instants_never_as_strings() -> None:
    now = parse_instant(NOW_LOCAL)
    z = Session.model_validate(
        {
            "session_id": "Z",
            "student_id": "ST007",
            "mentor_id": "M01",
            "mentor_name": "x",
            "type": "mentor_1on1",
            "start": "2026-12-21T06:00:00Z",
            "duration_min": 45,
            "status": "scheduled",
            "summary_for_family": None,
        }
    )
    assert z.start < NOW_LOCAL  # as text it sorts *before* "now", as if it had passed…
    assert is_upcoming(z, now)  # …but as an instant it is still ninety minutes ahead
    assert not has_started(z, now) and effective_status(z, now) == "scheduled"
    assert has_started(z, parse_instant("2026-12-21T11:30:00+05:30"))
    assert effective_status(z, parse_instant("2026-12-21T11:30:00+05:30")) == "completed"
