"""The service around the tools: start command, health, fixed clock, repository hygiene."""

from __future__ import annotations

import json
import re
from pathlib import Path

from conftest import REPO_ROOT, Service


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


def test_readme_is_one_page_and_shows_only_what_works() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert len(readme.split()) <= 600, len(readme.split())  # the whole page, counted as wc -w does
    for command in (
        "python -m app",
        "pip install -r requirements-dev.txt",
        "pytest",
        "ruff check .",
        "ruff format --check .",
        "python -m compileall -q app",
    ):
        assert command in readme, command
    assert "https://github.com/siddhant-pardeshi/alcovia-sde-intern-take-home" in readme
    for judgment in (
        "Scope before lookup",
        "One envelope, four codes",
        "Responses are allow-lists",
        "Fixed time",
        "Dirty rows are reported, not repaired",
        "only on durable storage",  # replay is worth nothing on a host that discards its disk
        "POST /reset",
    ):
        assert judgment in readme, judgment
    hosted = [
        url
        for url in re.findall(r"https?://[^\s)\"']+", readme)
        if "github.com/siddhant-pardeshi/alcovia-sde-intern-take-home" not in url
    ]
    not_deployed = "not deployed yet" in readme
    assert bool(hosted) != not_deployed  # a real demo URL, or the truth that there is none
    assert "TODO" not in readme and "add the deployed base URL" not in readme
    assert not re.search(r"\b436\b|\b546\b", readme)  # no hard-coded test count to go stale


def test_the_readme_has_one_visual_and_it_is_local_and_accessible() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    images = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", readme)
    local = [source for source in images if not source.startswith("http")]
    assert len(local) == 1, images  # one compact visual, no walls of images
    for source in local:
        path = REPO_ROOT / source
        assert path.exists() and path.stat().st_size < 40 * 1024, source
        svg = path.read_text(encoding="utf-8")
        for needed in ("<title", "<desc", "prefers-reduced-motion"):
            assert needed in svg, needed
        assert re.search(r"!\[[^\]]{40,}\]\(", readme)  # a real description, not a filename


def test_policy_object_is_derived_from_the_faq_text_not_hard_coded() -> None:
    from datetime import timedelta

    from app.policy import ReschedulePolicy, collapse_superseded
    from app.records import Faq

    rows = json.loads((REPO_ROOT / "data" / "faqs.json").read_text(encoding="utf-8"))
    policy = ReschedulePolicy.from_faqs(
        collapse_superseded([Faq.model_validate(row) for row in rows])
    )
    assert policy.notice == timedelta(hours=12)
    assert policy.monthly_limit == 3
    assert [(brk.first, brk.last) for brk in policy.breaks] == [((12, 30), (1, 3))]
    assert policy.breaks_description == "30 December to 3 January"
    assert policy.sources == ("F017", "F016")
