"""The service around the tools: start command, health, fixed clock, repository hygiene."""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

from conftest import REPO_ROOT, Service, expect_ok


def test_health_reports_the_fixed_clock(api: Service) -> None:
    response = api.http.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "now": "2026-12-21T10:00:00+05:30", "tools": 8}


def test_root_points_a_human_at_docs_tools_and_health(api: Service) -> None:
    body = api.http.get("/").json()
    assert body == {
        "service": "Alcovia Assistant Tools",
        "docs": "/docs",
        "tools": "/tools",
        "health": "/health",
    }
    assert api.http.get("/docs").status_code == 200


def test_documented_start_command_binds_to_all_interfaces_and_the_platform_port(
    monkeypatch,
) -> None:
    import app.__main__ as entry

    captured: dict = {}
    monkeypatch.setattr(
        entry.uvicorn, "run", lambda app, host, port: captured.update(app=app, host=host, port=port)
    )
    monkeypatch.delenv("HOST", raising=False)
    monkeypatch.setenv("PORT", "10000")
    entry.main()
    assert (captured["host"], captured["port"]) == ("0.0.0.0", 10000)
    assert captured["app"].title == "Alcovia Assistant Tools"
    monkeypatch.delenv("PORT", raising=False)
    entry.main()
    assert captured["port"] == 8000


def test_the_service_never_consults_the_system_clock() -> None:
    """meta.now is the only source of time; a stray now()/time() would break determinism."""
    forbidden = re.compile(
        r"datetime\.now\(|\.utcnow\(|date\.today\(|datetime\.today\(|\btime\.time\(|time\.localtime|monotonic\("
    )
    for path in (REPO_ROOT / "app").rglob("*.py"):
        assert not forbidden.search(path.read_text(encoding="utf-8")), path


def test_fixtures_are_loaded_from_the_documented_place_and_the_log_lives_beside_them(
    monkeypatch,
) -> None:
    from app import config

    monkeypatch.delenv("DATA_DIR", raising=False)
    monkeypatch.delenv("ACTIONS_LOG_PATH", raising=False)
    assert config.data_dir() == REPO_ROOT / "data"
    assert config.actions_log_path() == REPO_ROOT / "actions_log.jsonl"
    assert config.actions_log_path().parent != config.data_dir()


def test_environment_can_relocate_the_data_and_the_log(monkeypatch, tmp_path: Path) -> None:
    from app import config

    monkeypatch.setenv("DATA_DIR", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("ACTIONS_LOG_PATH", str(tmp_path / "audit" / "log.jsonl"))
    assert config.data_dir() == tmp_path / "elsewhere"
    assert config.actions_log_path() == tmp_path / "audit" / "log.jsonl"


def test_repository_hygiene() -> None:
    ignored = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    for pattern in (
        "actions_log.jsonl",
        ".venv/",
        "__pycache__/",
        ".pytest_cache/",
        ".mimosa/",
        ".env",
    ):
        assert pattern in ignored, pattern
    assert not list(REPO_ROOT.glob(".env*")), "no environment files belong in the submission"
    for name in ("requirements.txt", "requirements-dev.txt"):
        lines = (REPO_ROOT / name).read_text(encoding="utf-8").splitlines()
        assert lines and all(line.startswith("-r ") or "==" in line for line in lines), name
    for needed in (
        "Dockerfile",
        "render.yaml",
        ".dockerignore",
        ".gitattributes",
        "README.md",
        "ASSIGNMENT.md",
    ):
        assert (REPO_ROOT / needed).exists(), needed


def test_after_a_restart_generated_ids_do_not_collide_with_the_old_log(
    service_factory, tmp_path: Path
) -> None:
    """A restart begins with a fresh dataset, so the old log must not consume the reschedule
    allowance, but new ids must continue after the ones already on disk."""
    old_log = tmp_path / "log-0.jsonl"
    old_entries = [
        {"action": "escalate_to_coach", "task_id": "T-0007", "actor_id": "P009", "role": "parent"},
        {"action": "log_feedback", "feedback_id": "FB-0002", "actor_id": "ST010", "role": "teen"},
        {
            "action": "reschedule_session",
            "student_id": "ST006",
            "actor_id": "P004",
            "role": "parent",
        },
    ]
    old_log.write_text(
        "".join(f"{json.dumps(entry)}\n" for entry in old_entries) + "not json at all\n",
        encoding="utf-8",
    )
    api = service_factory(REPO_ROOT / "data")
    task = expect_ok(
        api.call(
            "escalate_to_coach",
            "P009",
            "parent",
            {"student_id": "ST009", "reason": "fees", "summary": "x"},
        )
    )
    assert task["task"]["task_id"] == "T-0008"
    note = expect_ok(
        api.call("log_feedback", "ST010", "teen", {"student_id": "ST010", "text": "x"})
    )
    assert note["feedback"]["feedback_id"] == "FB-0003"
    for session_id, hour in (("S003", 8), ("S004", 9), ("S036", 11)):
        expect_ok(
            api.call(
                "reschedule_session",
                "P004",
                "parent",
                {"session_id": session_id, "new_datetime": f"2027-01-06T{hour:02d}:00:00+05:30"},
            )
        )
    assert len(api.log_entries()) == 8  # the three old entries plus the five just written
    api.reset()
    assert api.log_entries() == []
    task = expect_ok(
        api.call(
            "escalate_to_coach",
            "P009",
            "parent",
            {"student_id": "ST009", "reason": "fees", "summary": "x"},
        )
    )
    assert task["task"]["task_id"] == "T-0001"


def test_policy_object_is_derived_from_the_faq_text_not_hard_coded() -> None:
    from app.policy import ReschedulePolicy, collapse_superseded
    from app.records import Faq

    rows = json.loads((REPO_ROOT / "data" / "faqs.json").read_text(encoding="utf-8"))
    policy = ReschedulePolicy.from_faqs(
        collapse_superseded([Faq.model_validate(row) for row in rows]), year=2026
    )
    assert policy.notice == timedelta(hours=12)
    assert policy.monthly_limit == 3
    assert policy.blackout == ((date(2026, 12, 30), date(2027, 1, 3)),)
    assert policy.sources == ("F017", "F016")
