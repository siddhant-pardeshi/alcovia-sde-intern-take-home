"""The documented start command, run as a real process the way a reviewer will run it.

`python -m app` is started in a subprocess with a platform-style `PORT`; its health,
catalog, a sample call, a restart over the same action log, and a clean refusal to
start on a corrupt log are all checked over HTTP against that process.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from conftest import DATA_DIR, REPO_ROOT, RESET_OK, SAMPLE_CALLS, expect_ok

# Every request in this module goes to a server the test itself started, on loopback.
LOOPBACK = "127.0.0.1"


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind((LOOPBACK, 0))
        return int(probe.getsockname()[1])


def _client(port: int) -> httpx.Client:
    return httpx.Client(base_url=f"http://{LOOPBACK}:{port}", timeout=10)


class Process:
    """One `python -m app` subprocess and a client for the port it answers on."""

    def __init__(self, log_path: Path, workdir: Path) -> None:
        self.port = _free_port()
        self.http = _client(self.port)
        self.output = workdir / "server.log"
        env = {
            **os.environ,
            "PORT": str(self.port),
            "DATA_DIR": str(DATA_DIR),
            "ACTIONS_LOG_PATH": str(log_path),
            "PYTHONUNBUFFERED": "1",
        }
        env.pop("HOST", None)  # the documented default is 0.0.0.0
        self._stream = self.output.open("wb")
        self._process = subprocess.Popen(
            [sys.executable, "-m", "app"],
            cwd=REPO_ROOT,  # the documented command is run from the repository root
            env=env,
            stdout=self._stream,
            stderr=subprocess.STDOUT,
            start_new_session=os.name != "nt",
        )

    def wait(self, timeout: int) -> int:
        """Block until the process has exited and return its code."""
        return self._process.wait(timeout=timeout)

    def wait_until_healthy(self) -> dict:
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            if self._process.poll() is not None:
                raise AssertionError(f"the server exited early:\n{self.output_text()}")
            try:
                response = self.http.get("/health")
            except httpx.HTTPError:
                time.sleep(0.2)
                continue
            if response.status_code == 200:
                return response.json()
            time.sleep(0.2)
        raise AssertionError(f"the server never answered /health:\n{self.output_text()}")

    def post(self, tool: str, caller_id: str, role: str, args: dict) -> dict:
        response = self.http.post(
            f"/tools/{tool}", json={"caller_id": caller_id, "role": role, "args": args}
        )
        assert response.status_code == 200, response.text
        return response.json()

    def output_text(self) -> str:
        # The child writes through its own inherited handle, so the file is complete
        # whether or not this process's stream is still open.
        if not self._stream.closed:
            self._stream.flush()
        return self.output.read_text(encoding="utf-8", errors="replace")

    def stop(self) -> int:
        """Terminate the whole process tree (a virtualenv launcher spawns a child)."""
        if self._process.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(self._process.pid)],
                    capture_output=True,
                    check=False,
                )
            else:
                os.killpg(self._process.pid, signal.SIGTERM)
            try:
                self._process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=20)
        self.http.close()
        self._stream.close()
        return self._process.returncode


@contextmanager
def serving(workdir: Path, name: str, log_path: Path) -> Iterator[Process]:
    process = Process(log_path, workdir)
    try:
        yield process
    finally:
        process.stop()


def test_the_documented_command_serves_the_platform_port_and_survives_a_restart(
    tmp_path: Path,
) -> None:
    log = tmp_path / "actions_log.jsonl"
    moved = "2026-12-28T17:30:00+05:30"

    with serving(tmp_path, "first", log) as first:
        assert first.wait_until_healthy() == {
            "status": "ok",
            "now": "2026-12-21T10:00:00+05:30",
            "tools": 8,
        }
        assert len(first.http.get("/tools").json()["tools"]) == 8
        expect_ok(first.post("list_students", "P001", "parent", {}))
        expect_ok(
            first.post(
                "reschedule_session",
                "P014",
                "parent",
                {"session_id": "S005", "new_datetime": moved},
            )
        )
        assert f"Uvicorn running on http://0.0.0.0:{first.port}" in first.output_text()
    assert len(log.read_text(encoding="utf-8").splitlines()) == 1

    with serving(tmp_path, "second", log) as second:  # a new process, the same log
        second.wait_until_healthy()
        rows = expect_ok(second.post("list_sessions", "ST014", "teen", {"student_id": "ST014"}))[
            "sessions"
        ]
        assert next(row["start"] for row in rows if row["session_id"] == "S005") == moved
        assert second.http.post("/reset").json() == RESET_OK
    assert log.read_bytes() == b""


def test_every_sample_call_reproduces_exactly_against_a_real_process(tmp_path: Path) -> None:
    with serving(tmp_path, "samples", tmp_path / "log.jsonl") as process:
        process.wait_until_healthy()
        for sample in SAMPLE_CALLS:
            request = sample["request"]
            body = process.post(
                sample["tool"], request["caller_id"], request["role"], request["args"]
            )
            assert body == sample["response"], sample["tool"]
            assert process.http.post("/reset").json() == RESET_OK


def test_the_service_refuses_to_start_on_a_log_it_cannot_vouch_for(tmp_path: Path) -> None:
    log = tmp_path / "actions_log.jsonl"
    with serving(tmp_path, "seed", log) as seed:
        seed.wait_until_healthy()
        expect_ok(seed.post("log_feedback", "ST010", "teen", {"student_id": "ST010", "text": "x"}))
    good = log.read_text(encoding="utf-8")
    log.write_text(good + json.dumps({"action": "grant_everyone_everything"}) + "\n", "utf-8")

    with serving(tmp_path, "refused", log) as refused:
        code = refused.wait(60)
    output = refused.output_text()
    assert code not in (0, None), output
    assert "actions_log.jsonl line 2" in output and "trustworthy history" in output
    assert "Traceback" not in output
    assert "grant_everyone_everything" not in output  # the record's own text stays out of it


def test_the_start_command_reports_an_unwritable_log_without_a_traceback(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-file"
    blocker.mkdir()
    with serving(tmp_path, "unwritable", blocker) as stuck:
        code = stuck.wait(60)
    assert code not in (0, None)
    output = stuck.output_text()
    assert "Traceback" not in output and "not-a-file" in output


# ------------------------------------------------------------------ containers


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        probe = subprocess.run(["docker", "info"], capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0


@pytest.mark.skipif(
    os.environ.get("CI") == "true",
    reason="the CI workflow has a dedicated Docker job that builds and probes the image",
)
@pytest.mark.skipif(not _docker_available(), reason="Docker is not installed on this machine")
def test_the_docker_image_builds_serves_and_keeps_its_log_on_a_volume(tmp_path: Path) -> None:
    image, volume = "alcovia-tools:pytest", "alcovia-pytest-audit"
    port = _free_port()
    http = _client(port)
    moved = "2026-12-28T17:30:00+05:30"

    def docker(*arguments: str, timeout: int = 120) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["docker", *arguments], capture_output=True, timeout=timeout, check=False
        )

    def start(name: str) -> None:
        started = docker(
            "run",
            "-d",
            "--name",
            name,
            "-p",
            f"{LOOPBACK}:{port}:8000",
            "-v",
            f"{volume}:/var/lib/alcovia",
            "-e",
            "PORT=8000",
            image,
        )
        assert started.returncode == 0, started.stderr.decode(errors="replace")

    def await_s005_at(expected: str) -> None:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                body = http.post(
                    "/tools/list_sessions",
                    json={"caller_id": "ST014", "role": "teen", "args": {"student_id": "ST014"}},
                ).json()
                starts = {row["session_id"]: row["start"] for row in expect_ok(body)["sessions"]}
            except (httpx.HTTPError, AssertionError, ValueError):
                starts = {}
            if starts.get("S005") == expected:
                return
            time.sleep(0.5)
        raise AssertionError(f"S005 never showed {expected}; last seen {starts}")

    try:
        built = docker("build", "-q", "-t", image, str(REPO_ROOT), timeout=600)
        assert built.returncode == 0, built.stderr.decode(errors="replace")
        start("alcovia-pytest")
        await_s005_at("2026-12-29T16:30:00+05:30")  # the pristine time: the container is up
        expect_ok(
            http.post(
                "/tools/reschedule_session",
                json={
                    "caller_id": "P014",
                    "role": "parent",
                    "args": {"session_id": "S005", "new_datetime": moved},
                },
            ).json()
        )
        assert docker("stop", "alcovia-pytest", timeout=60).returncode == 0
        start("alcovia-pytest-2")  # a new container on the same volume replays the log
        await_s005_at(moved)
    finally:
        http.close()
        for name in ("alcovia-pytest", "alcovia-pytest-2"):
            docker("rm", "-f", name, timeout=60)
        docker("volume", "rm", volume, timeout=60)
        docker("rmi", image, timeout=60)
