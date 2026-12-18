"""The public contract holds on every route: one envelope, four codes, nothing else.

This walks the whole surface — success, expected failure, malformed JSON, unknown
routes, oversized bodies and a crash inside the service — and checks every reply
against the published shape.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import (
    PRIVATE_MARKERS,
    PUBLIC_CODES,
    REPO_ROOT,
    RESET_OK,
    Service,
    assert_no_private_data,
    expect_error,
    expect_ok,
    expect_public_error,
)

ENVELOPE = {"caller_id": "P001", "role": "parent", "args": {}}
S005_MOVE = {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"}


def every_reply(api: Service) -> list[tuple[str, object]]:
    """One response per public behaviour, labelled by what it exercises."""
    http = api.http

    def post(tool: str, **kwargs: object) -> object:
        return http.post(f"/tools/{tool}", **kwargs)

    return [
        ("index", http.get("/")),
        ("health", http.get("/health")),
        ("catalog", http.get("/tools")),
        ("docs", http.get("/docs")),
        ("openapi", http.get("/openapi.json")),
        ("reset", http.post("/reset")),
        ("unknown route", http.get("/no-such-route")),
        ("unknown tool", post("no_such_tool", json=ENVELOPE)),
        ("method", http.get("/tools/list_students")),
        (
            "not json",
            post(
                "list_students", content=b"{not json", headers={"content-type": "application/json"}
            ),
        ),
        ("array body", post("list_students", json=[1, 2])),
        ("empty body", post("list_students")),
        ("unknown caller", post("list_students", json={**ENVELOPE, "caller_id": "P999"})),
        ("wrong role", post("list_students", json={**ENVELOPE, "role": "coach"})),
        ("bad role", post("list_students", json={**ENVELOPE, "role": "admin"})),
        ("missing field", post("list_students", json={"caller_id": "P001", "role": "parent"})),
        ("extra field", post("list_students", json={**ENVELOPE, "trace": "x"})),
        ("bad argument", post("list_students", json={**ENVELOPE, "args": {"limit": 5}})),
        ("out of scope", post("get_roadmap", json={**ENVELOPE, "args": {"student_id": "ST002"}})),
        (
            "unknown student",
            post("get_roadmap", json={**ENVELOPE, "args": {"student_id": "ST999"}}),
        ),
        (
            "no roadmap",
            post(
                "get_roadmap",
                json={"caller_id": "P015", "role": "parent", "args": {"student_id": "ST015"}},
            ),
        ),
        (
            "rule refusal",
            post(
                "reschedule_session",
                json={
                    "caller_id": "P014",
                    "role": "parent",
                    "args": {"session_id": "S005", "new_datetime": "2026-12-21T12:00:00+05:30"},
                },
            ),
        ),
        ("success read", post("list_students", json=ENVELOPE)),
        (
            "success action",
            post(
                "log_feedback",
                json={
                    "caller_id": "ST010",
                    "role": "teen",
                    "args": {"student_id": "ST010", "text": "Too fast."},
                },
            ),
        ),
    ]


def test_every_reply_is_either_a_success_envelope_or_a_four_code_failure(api: Service) -> None:
    for label, response in every_reply(api):
        assert "Traceback" not in response.text and "internal_error" not in response.text, label
        assert_no_private_data(response.text)
        if label == "docs":
            assert response.status_code == 200 and "text/html" in response.headers["content-type"]
            continue
        assert response.headers["content-type"].startswith("application/json"), label
        body = response.json()
        assert isinstance(body, dict), label
        if "ok" in body:
            if body["ok"] is True:
                assert set(body) == {"ok", "data"}, label
            else:
                error = expect_error(body, body["error"]["code"])
                assert error["code"] in PUBLIC_CODES, label


def test_the_service_never_publishes_a_fifth_code_anywhere() -> None:
    sources = "".join(
        path.read_text(encoding="utf-8") for path in (REPO_ROOT / "app").rglob("*.py")
    )
    assert "internal_error" not in sources
    from app.errors import ERROR_CODES

    assert set(ERROR_CODES) == PUBLIC_CODES


def test_unknown_route_and_wrong_method_use_the_envelope_with_a_real_status(api: Service) -> None:
    missing = api.http.get("/no-such-route")
    expect_public_error(missing, 404, "not_found")
    assert "POST /tools/<name>" in missing.json()["error"]["message"]
    wrong = api.http.put("/tools/list_students", json=ENVELOPE)
    expect_public_error(wrong, 405, "invalid_request")
    assert wrong.headers["allow"] == "POST"
    expect_public_error(api.http.get("/tools/list_students"), 405, "invalid_request")


def test_reset_answers_with_the_success_envelope(api: Service) -> None:
    expect_ok(api.call("log_feedback", "ST010", "teen", {"student_id": "ST010", "text": "x"}))
    assert api.http.post("/reset").json() == RESET_OK


# ------------------------------------------------------------------ the service itself failing


def test_an_unexpected_failure_is_a_500_in_the_contract_envelope_and_tells_nothing(
    api: Service,
) -> None:
    from app.errors import SERVICE_FAILURE
    from app.tools import TOOLS_BY_NAME
    from app.tools.reads import get_roadmap

    tool = TOOLS_BY_NAME["get_roadmap"]

    def explode(store, caller, args):
        raise RuntimeError("secret +91-99999-99999 at C:\\users\\someone\\private.py")

    object.__setattr__(tool, "handler", explode)
    try:
        response = api.http.post(
            "/tools/get_roadmap",
            json={"caller_id": "ST001", "role": "teen", "args": {"student_id": "ST001"}},
        )
    finally:
        object.__setattr__(tool, "handler", get_roadmap)

    error = expect_public_error(response, 500, "invalid_request")
    assert error["message"] == SERVICE_FAILURE
    for private in ("99999", "private.py", "Traceback", "RuntimeError", "raise"):
        assert private not in response.text
    # The service is intact afterwards.
    expect_ok(api.call("get_roadmap", "ST001", "teen", {"student_id": "ST001"}))


def test_a_failed_audit_write_changes_nothing_and_leaves_no_partial_line(
    api: Service, monkeypatch
) -> None:
    """The line must be on disk before a change counts. When it cannot be, the caller
    gets a failure, the session is put back, and the log is byte-for-byte what it was."""
    import app.store as store_module

    def disk_full(handle) -> None:
        raise OSError(28, "No space left on device")

    before = expect_ok(
        api.call("list_sessions", "ST014", "teen", {"student_id": "ST014", "status": "upcoming"})
    )["sessions"]
    log_before = api.log_path.read_bytes()

    monkeypatch.setattr(store_module, "_sync", disk_full)
    response = api.http.post(
        "/tools/reschedule_session",
        json={"caller_id": "P014", "role": "parent", "args": S005_MOVE},
    )
    expect_public_error(response, 500, "invalid_request")
    monkeypatch.undo()

    after = expect_ok(
        api.call("list_sessions", "ST014", "teen", {"student_id": "ST014", "status": "upcoming"})
    )["sessions"]
    assert after == before
    assert api.log_path.read_bytes() == log_before
    task = expect_ok(
        api.call(
            "escalate_to_coach",
            "P009",
            "parent",
            {"student_id": "ST009", "reason": "fees", "summary": "x"},
        )
    )["task"]
    assert task["task_id"] == "T-0001"  # the attempt consumed no number
    moved = expect_ok(api.call("reschedule_session", "P014", "parent", S005_MOVE))["session"]
    assert moved["start"] == S005_MOVE["new_datetime"]
    assert len(api.log_entries()) == 2


def test_a_write_that_fails_halfway_is_rolled_back_on_disk(tmp_path: Path, monkeypatch) -> None:
    from app.store import Store

    store = Store(REPO_ROOT / "data", tmp_path / "log.jsonl")
    caller = store.callers["ST010"]

    def io_error(handle) -> None:
        raise OSError(5, "I/O error")

    monkeypatch.setattr("app.store._sync", io_error)
    with pytest.raises(OSError):
        store.record("log_feedback", caller, id_field="feedback_id", student_id="ST010", text="x")
    assert store.log_path.read_bytes() == b""
    assert store.action_log == [] and store._counters == {}
    monkeypatch.undo()
    entry = store.record(
        "log_feedback", caller, id_field="feedback_id", student_id="ST010", text="x"
    )
    assert entry["feedback_id"] == "FB-0001"
    assert store.log_path.read_text(encoding="utf-8").count("\n") == 1


# ------------------------------------------------------------------ what never gets parsed


def test_oversized_bodies_are_refused_before_they_are_parsed(api: Service) -> None:
    from app.main import MAX_BODY_BYTES

    padding = "x" * (MAX_BODY_BYTES + 1)
    declared = api.http.post(
        "/tools/log_feedback",
        content=json.dumps({"caller_id": "P001", "role": "parent", "args": {"text": padding}}),
        headers={"content-type": "application/json"},
    )
    error = expect_public_error(declared, 413, "invalid_request")
    assert "64 KiB" in error["message"]


def test_an_oversized_streamed_body_is_counted_and_refused(api: Service) -> None:
    def chunks():
        yield b'{"caller_id": "P001", "role": "parent", "args": {"text": "'
        for _ in range(100):
            yield b"x" * 1000
        yield b'"}}'

    response = api.http.post(
        "/tools/list_students",
        content=chunks(),
        headers={"content-type": "application/json"},
    )
    assert "content-length" not in response.request.headers  # it really was streamed
    expect_public_error(response, 413, "invalid_request")


def test_the_largest_legitimate_request_is_far_below_the_limit(api: Service) -> None:
    task = expect_ok(
        api.call(
            "escalate_to_coach",
            "P009",
            "parent",
            {"student_id": "ST009", "reason": "fees", "summary": "x" * 2000},
        )
    )["task"]
    assert task["task_id"] == "T-0001"


@pytest.mark.parametrize("marker", PRIVATE_MARKERS)
def test_the_action_log_is_never_served(api: Service, marker: str) -> None:
    expect_ok(
        api.call(
            "escalate_to_coach",
            "P009",
            "parent",
            {"student_id": "ST009", "reason": "fees", "summary": f"{marker} private words"},
        )
    )
    assert api.log_path.exists() and "private words" in api.log_path.read_text(encoding="utf-8")
    for path in ("/", "/health", "/tools", "/openapi.json", "/docs", "/actions_log.jsonl", "/log"):
        assert "private words" not in api.http.get(path).text, path
    shown = api.call("list_sessions", "P009", "parent", {"student_id": "ST009"})
    assert shown["ok"] and "private words" not in json.dumps(shown)
