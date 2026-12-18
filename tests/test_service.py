"""The service around the tools: start command, health, fixed clock, repository hygiene."""

from __future__ import annotations

import json
import re
import subprocess
import sys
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


def test_root_sends_a_browser_to_the_docs_and_a_script_the_pointers(api: Service) -> None:
    """Someone who follows a link to the hosted demo in a browser lands in the interactive
    docs; anything that asks for JSON or anything at all gets the pointers unchanged."""
    browser = api.http.get(
        "/",
        headers={"accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"},
        follow_redirects=False,
    )
    assert browser.status_code == 307 and browser.headers["location"] == "/docs"
    for accept in ("*/*", "application/json"):
        response = api.http.get("/", headers={"accept": accept}, follow_redirects=False)
        assert response.status_code == 200 and response.json()["docs"] == "/docs"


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


def test_hosted_demo_entrypoint_loads_the_service_itself_and_sets_the_log_first() -> None:
    """The hosted demo (Vercel) imports asgi.py. It must put the action log on the function's
    temporary disk before the service opens it, and serve the unchanged service object."""
    script = (
        "import os; os.environ.pop('ACTIONS_LOG_PATH', None); "
        "import asgi, app.main; "
        "print(os.environ['ACTIONS_LOG_PATH'], asgi.app is app.main.app)"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert completed.stdout.strip() == "/tmp/actions_log.jsonl True"


def test_hosted_upload_installs_the_dockerfiles_dependencies_on_the_dockerfiles_python() -> None:
    """Given a pyproject.toml, Vercel takes it as the dependency source and ignores
    requirements.txt; this one lists no packages, so it must stay out of the upload."""
    upload = (REPO_ROOT / ".vercelignore").read_text(encoding="utf-8")
    left_out = {
        line.strip() for line in upload.splitlines() if line.strip() and not line.startswith("#")
    }
    assert {"pyproject.toml", "tests/", ".env*", "actions_log.jsonl*"} <= left_out
    assert not {"requirements.txt", "asgi.py", ".python-version", "data/"} & left_out
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    base = re.search(r"^FROM python:(\d+\.\d+)-", dockerfile, re.M)
    assert base is not None
    assert (REPO_ROOT / ".python-version").read_text(encoding="utf-8").strip() == base.group(1)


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
        "asgi.py",
        ".vercelignore",
        ".python-version",
        "docs/walkthrough.mp4",
        "docs/walkthrough-transcript.md",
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
        "per-instance and temporary",  # ... and the hosted demo's disk is exactly such a host
        "POST /reset",
    ):
        assert judgment in readme, judgment
    hosted = [
        url
        for url in re.findall(r"https?://[^\s)\"'`]+", readme)
        if "github.com/siddhant-pardeshi/alcovia-sde-intern-take-home" not in url
    ]
    not_deployed = "not deployed yet" in readme
    assert bool(hosted) != not_deployed  # a real demo URL, or the truth that there is none
    assert "TODO" not in readme and "add the deployed base URL" not in readme
    assert not re.search(r"\b436\b|\b546\b", readme)  # no hard-coded test count to go stale


def test_the_readme_has_one_visual_and_it_is_local_and_accessible() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    embeds = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", readme)
    local = [source for source in embeds if not source.startswith("http")]
    # One compact diagram, and no video embeds at all: GitHub serves a committed .mp4
    # as application/octet-stream, which every anonymous visitor sees as a broken image.
    assert local == ["docs/how-a-call-is-kept-safe.svg"], local
    hero = REPO_ROOT / local[0]
    assert hero.exists() and hero.stat().st_size < 40 * 1024, local[0]
    svg = hero.read_text(encoding="utf-8")
    for needed in ("<title", "<desc", "prefers-reduced-motion"):
        assert needed in svg, needed
    assert re.search(r"!\[[^\]]{40,}\]\(", readme)  # a real description, not a filename


def test_the_walkthrough_video_is_playable_linked_and_transcribed() -> None:
    """The committed mp4 is the archival copy; the README must also link a hosted copy
    a browser can actually play (a committed mp4 embed renders broken), plus a
    transcript that labels the synthesized narration honestly."""
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert re.search(r"\[▶ [^\]]+\]\(https://[^\s)]+\.mp4\)", readme), (
        "the README must link a playable copy of the walkthrough"
    )
    assert "docs/walkthrough-transcript.md" in readme
    video = REPO_ROOT / "docs" / "walkthrough.mp4"
    assert video.exists(), video
    assert video.stat().st_size < 10 * 1024 * 1024  # GitHub's video attachment limit
    head = video.read_bytes()[:12]
    assert head[4:8] == b"ftyp" and b"isom" in head[8:12]  # a real MP4 container
    transcript = (REPO_ROOT / "docs" / "walkthrough-transcript.md").read_text(encoding="utf-8")
    assert "synthesized voice" in transcript  # the narration is honestly labelled
    assert "thanks for watching" in transcript.lower()  # the whole script is there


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
