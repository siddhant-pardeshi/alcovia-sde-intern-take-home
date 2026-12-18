"""Actions survive a restart, and a log that cannot be trusted stops the service.

"Restart" is literal at the HTTP level: the uvicorn server is stopped and a new one is
started over the same fixtures and the same `actions_log.jsonl`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import DATA_DIR, REPO_ROOT, Service, Services, expect_error, expect_ok

from app.rescheduling import plan_move
from app.store import ActionLogCorrupt, Store

MOVED = "2026-12-28T17:30:00+05:30"
LATER = "2027-01-05T12:00:00+05:30"
ORIGINAL_S005 = "2026-12-29T16:30:00+05:30"


@pytest.fixture
def world(service_factory: Services, tmp_path: Path) -> tuple[Services, Service, Path]:
    """A running service over the real fixtures, its factory, and the log they share."""
    log = tmp_path / "actions_log.jsonl"
    return service_factory, service_factory(DATA_DIR, log), log


def move(
    api: Service, session_id: str, when: str, caller: str = "P014", role: str = "parent"
) -> dict:
    return api.call(
        "reschedule_session", caller, role, {"session_id": session_id, "new_datetime": when}
    )


def start_of(api: Service, session_id: str, student: str = "ST014") -> str:
    rows = expect_ok(api.call("list_sessions", student, "teen", {"student_id": student}))[
        "sessions"
    ]
    return next(row["start"] for row in rows if row["session_id"] == session_id)


def lines(log: Path) -> int:
    return len(log.read_text(encoding="utf-8").splitlines())


# ------------------------------------------------------------------ restart


def test_a_moved_session_is_still_moved_after_a_restart(world) -> None:
    factory, api, log = world
    expect_ok(move(api, "S005", MOVED))

    again = factory.restart(api)
    assert start_of(again, "S005") == MOVED
    assert lines(log) == 1  # replaying reads the log; it does not write to it
    # The state really is the replayed one: moving it to where it already is is a no-op.
    error = expect_error(move(again, "S005", MOVED), "invalid_request")
    assert "already at that time" in error["message"]
    expect_ok(move(again, "S005", LATER))

    third = factory.restart(again)
    assert start_of(third, "S005") == LATER
    assert [entry["new_start"] for entry in third.log_entries()] == [MOVED, LATER]
    assert lines(log) == 2


def test_generated_ids_continue_after_every_restart_and_never_repeat(world) -> None:
    factory, api, log = world
    seen: list[str] = []

    def act(live: Service) -> None:
        seen.append(
            expect_ok(
                live.call(
                    "escalate_to_coach",
                    "P009",
                    "parent",
                    {"student_id": "ST009", "reason": "fees", "summary": "x"},
                )
            )["task"]["task_id"]
        )
        seen.append(
            expect_ok(
                live.call("log_feedback", "ST010", "teen", {"student_id": "ST010", "text": "x"})
            )["feedback"]["feedback_id"]
        )

    live = api
    act(live)  # T-0001, FB-0001
    live = factory.restart(live)
    act(live)  # T-0002, FB-0002
    live = factory.restart(live)  # a restart with no action in between
    live = factory.restart(live)
    act(live)  # T-0003, FB-0003
    assert seen == ["T-0001", "FB-0001", "T-0002", "FB-0002", "T-0003", "FB-0003"]
    assert len(set(seen)) == len(seen)
    assert lines(log) == 6


def test_the_monthly_allowance_is_remembered_across_restarts(world) -> None:
    factory, api, log = world
    for session_id, hour in (("S003", 8), ("S004", 9), ("S036", 11)):  # all of ST006's sessions
        expect_ok(move(api, session_id, f"2027-01-06T{hour:02d}:00:00+05:30", caller="P004"))
    refusal = expect_error(
        move(api, "S003", "2027-01-06T12:00:00+05:30", caller="P004"), "invalid_request"
    )
    assert "all 3 reschedules" in refusal["message"]

    live = api
    for _ in range(2):
        live = factory.restart(live)
        upcoming = expect_ok(
            live.call(
                "list_sessions", "ST006", "teen", {"student_id": "ST006", "status": "upcoming"}
            )
        )["sessions"]
        assert [row["start"] for row in upcoming] == [
            "2027-01-06T08:00:00+05:30",
            "2027-01-06T09:00:00+05:30",
            "2027-01-06T11:00:00+05:30",
        ]
        assert (
            expect_error(
                move(live, "S003", "2027-01-06T12:00:00+05:30", caller="P004"), "invalid_request"
            )
            == refusal
        )
    assert lines(log) == 3

    live.reset()
    fresh = factory.restart(live)
    expect_ok(move(fresh, "S003", "2027-01-06T12:00:00+05:30", caller="P004"))
    assert len(fresh.log_entries()) == 1


def test_reset_then_restart_is_pristine_with_fresh_numbers(world) -> None:
    factory, api, log = world
    expect_ok(move(api, "S005", MOVED))
    expect_ok(api.call("log_feedback", "ST010", "teen", {"student_id": "ST010", "text": "x"}))
    api.reset()
    assert log.read_bytes() == b""

    fresh = factory.restart(api)
    assert start_of(fresh, "S005") == ORIGINAL_S005
    note = expect_ok(
        fresh.call("log_feedback", "ST010", "teen", {"student_id": "ST010", "text": "y"})
    )["feedback"]
    assert note["feedback_id"] == "FB-0001"
    assert len(fresh.log_entries()) == 1


def test_an_interrupted_write_is_cut_away_and_the_next_line_starts_clean(world) -> None:
    factory, api, log = world
    expect_ok(move(api, "S005", MOVED))
    expect_ok(api.call("log_feedback", "ST010", "teen", {"student_id": "ST010", "text": "x"}))
    api.stop()
    with log.open("ab") as handle:  # the process died part-way through a third line
        handle.write(b'{"action": "reschedule_session", "timestamp": "2026-12-21T10')

    repaired = factory(api.data_dir, log)
    assert start_of(repaired, "S005") == MOVED  # the interrupted action never happened
    expect_ok(move(repaired, "S005", LATER))
    assert log.read_bytes().endswith(b"\n")
    assert len(repaired.log_entries()) == 3

    final = factory.restart(repaired)
    assert start_of(final, "S005") == LATER
    assert len(final.log_entries()) == 3


def test_a_complete_record_that_lost_its_newline_is_kept(world) -> None:
    factory, api, log = world
    expect_ok(move(api, "S005", MOVED))
    api.stop()
    log.write_bytes(log.read_bytes().rstrip(b"\n"))  # complete JSON, no final newline

    live = factory(api.data_dir, log)
    assert start_of(live, "S005") == MOVED
    expect_ok(move(live, "S005", LATER))
    assert len(live.log_entries()) == 2  # the next line was not glued onto the first


# ------------------------------------------------------------------ a log that cannot be trusted


def honest_log(log: Path) -> str:
    """What the service itself writes for two moves, one task and one feedback entry.

    Always starts from an empty file, so calling it again yields exactly the same text.
    """
    log.unlink(missing_ok=True)
    store = Store(REPO_ROOT / "data", log)
    parent, p009, st010 = store.callers["P014"], store.callers["P009"], store.callers["ST010"]
    with store.lock:
        for when in (MOVED, LATER):
            session = store.session_in_scope(parent, "S005")
            plan = plan_move(
                store.sessions,
                session,
                when,
                store.now,
                store.tz,
                store.policy,
                store.reschedules_this_month("ST014"),
            )
            store.commit_move(parent, plan)
        store.record(
            "escalate_to_coach",
            p009,
            id_field="task_id",
            student_id="ST009",
            coach_id="C02",
            reason="fees",
            summary="private words for the coach",
        )
        store.record(
            "log_feedback",
            st010,
            id_field="feedback_id",
            student_id="ST010",
            text="private words from a parent",
        )
    return log.read_text(encoding="utf-8")


Entries = list[dict[str, Any]]


def dump(entries: Entries) -> str:
    return "".join(json.dumps(entry) + "\n" for entry in entries)


def with_change(index: int, **changes: Any) -> Callable[[Entries], str]:
    def apply(entries: Entries) -> str:
        return dump(
            [
                entries[index] if i != index else {**entries[i], **changes}
                for i in range(len(entries))
            ]
        )

    return apply


# Each case turns an honest log into one the service must not trust. Index 0 and 1 are
# the two moves of S005 (in order), 2 the task, 3 the feedback entry.
CASES: dict[str, Callable[[Entries], str]] = {
    "junk in the middle": lambda e: dump(e[:1]) + "not json at all\n" + dump(e[1:]),
    "a JSON array instead of a record": lambda e: dump(e[:1]) + "[1, 2]\n" + dump(e[1:]),
    "an unknown action": lambda e: dump([*e, {"action": "delete_everything", "x": "y"}]),
    "a missing field": lambda e: dump(
        [{k: v for k, v in e[0].items() if k != "old_start"}, *e[1:]]
    ),
    "an extra field": with_change(2, note="x"),
    "a value of the wrong type": with_change(2, task_id=7),
    "a value that is not a string": with_change(3, text=["a", "list"]),
    "another programme's clock": with_change(0, timestamp="2027-01-01T00:00:00+05:30"),
    "a role the service does not issue": with_change(2, role="admin"),
    "an actor who is not signed in": with_change(2, actor_id="P999"),
    "an actor in the wrong role": with_change(2, role="teen"),
    "an actor outside the circle": with_change(0, actor_id="P001"),
    "a move that was already replayed": lambda e: dump([*e, e[0]]),
    "two moves of one session swapped": lambda e: dump([e[1], e[0], *e[2:]]),
    "a move for another student": with_change(0, student_id="ST001"),
    "a move of a session that does not exist": with_change(0, session_id="S999"),
    "a wrong old_start": with_change(0, old_start="2026-12-29T16:00:00+05:30"),
    "a move that breaks the notice rule": with_change(0, new_start="2026-12-21T11:00:00+05:30"),
    "a move into the winter break": with_change(0, new_start="2027-01-01T12:00:00+05:30"),
    "a move that is not an instant": with_change(0, new_start="2027-01-05 12:00"),
    "a move that clashes with another session": lambda e: dump(
        [e[0], {**e[1], "new_start": "2026-12-26T18:00:00+05:30"}, *e[2:]]
    ),
    "a task id out of sequence": with_change(2, task_id="T-0003"),
    "a task id with the wrong prefix": with_change(2, task_id="FB-0001"),
    "a task naming the wrong coach": with_change(2, coach_id="C01"),
    "a feedback id out of sequence": with_change(3, feedback_id="FB-0002"),
}


def corrupt(honest: str, label: str) -> str:
    return CASES[label]([json.loads(line) for line in honest.splitlines()])


@pytest.mark.parametrize("label", sorted(CASES))
def test_the_service_refuses_to_start_on_a_log_it_cannot_vouch_for(
    tmp_path: Path, label: str
) -> None:
    damaged = corrupt(honest_log(tmp_path / "seed.jsonl"), label)
    assert damaged != honest_log(tmp_path / "seed.jsonl"), label  # the case really changes the log
    log = tmp_path / "log.jsonl"
    log.write_text(damaged, encoding="utf-8")

    with pytest.raises(ActionLogCorrupt) as refused:
        Store(REPO_ROOT / "data", log)
    message = str(refused.value)
    # It names the file and the line, and quotes nothing from the record itself.
    assert re.match(r"^log\.jsonl line \d+ .*\.$", message), message
    assert "private words" not in message
    assert log.read_text(encoding="utf-8") == damaged  # evidence is left in place


def test_an_honest_log_starts_the_service_with_everything_replayed(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    log.write_text(honest_log(tmp_path / "seed.jsonl"), encoding="utf-8")
    store = Store(REPO_ROOT / "data", log)
    assert store.sessions["S005"].start == LATER
    assert store._counters == {"escalate_to_coach": 1, "log_feedback": 1}
    assert store.reschedules_this_month("ST014") == 2
    assert len(store.action_log) == 4
    assert log.read_text(encoding="utf-8") == honest_log(tmp_path / "seed.jsonl")


def test_independent_records_may_arrive_in_any_order(tmp_path: Path) -> None:
    """A task and a feedback entry touch nothing the other depends on, so their order
    is not something the service can vouch for either way. A reorder that does matter
    — the two moves of S005 — is refused above."""
    log = tmp_path / "log.jsonl"
    entries = [json.loads(line) for line in honest_log(tmp_path / "seed.jsonl").splitlines()]
    log.write_text(dump([entries[0], entries[3], entries[2], entries[1]]), encoding="utf-8")
    store = Store(REPO_ROOT / "data", log)
    assert store._counters == {"log_feedback": 1, "escalate_to_coach": 1}
    assert store.sessions["S005"].start == LATER
