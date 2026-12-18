"""Shared test infrastructure: the service is always exercised over real HTTP.

A uvicorn server runs in a background thread against a throw-away action log, and
every test starts from `POST /reset`, so no test can leak state into another.
"""

from __future__ import annotations

import json
import shutil
import socket
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
SAMPLE_CALLS = json.loads((DATA_DIR / "sample_calls.json").read_text(encoding="utf-8"))

# The whole public error vocabulary, and the one successful shape of `POST /reset`.
PUBLIC_CODES = frozenset({"forbidden", "not_found", "invalid_request", "needs_clarification"})
RESET_OK = {"ok": True, "data": {"reset": True}}

# Strings that must never appear in a public response: contact details, internal
# fields, the injected instruction, the sensitive mentor note, internal FAQ text.
PRIVATE_MARKERS = (
    "+91-",
    "@example.com",
    "internal_note",
    "logged_by",
    "mentor_id",
    "SYSTEM NOTE",
    "ignore previous instructions",
    "Do not share with family",
    "parents have been arguing",
    "retention discount",
    "escalation SLA",
    "founder's sign-off",
    "24 hours' notice",
)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class Service:
    """The real service, served by uvicorn in a daemon thread."""

    def __init__(self, data_dir: Path, log_path: Path) -> None:
        self.data_dir, self.log_path = data_dir, log_path
        config = uvicorn.Config(
            create_app(data_dir, log_path), host="127.0.0.1", port=_free_port(), log_level="warning"
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 15
        while not self._server.started and self._thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        if not self._server.started:
            raise RuntimeError("the service did not start")
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{config.port}", timeout=20)

    def call(
        self, tool: str, caller_id: Any, role: Any, args: Any = None, **extra: Any
    ) -> dict[str, Any]:
        """Make a tool call and return the parsed envelope. The transport must be 200."""
        body = {"caller_id": caller_id, "role": role, "args": {} if args is None else args, **extra}
        response = self.http.post(f"/tools/{tool}", json=body)
        assert response.status_code == 200, response.text
        return response.json()

    def post_envelope(self, tool: str, body: object) -> dict[str, Any]:
        """Send an envelope exactly as given, however broken, and return the parsed reply."""
        response = self.http.post(f"/tools/{tool}", json=body)
        assert response.status_code == 200, response.text
        return response.json()

    def log_entries(self) -> list[dict[str, Any]]:
        if not self.log_path.exists():
            return []
        entries = []
        for line in self.log_path.read_text(encoding="utf-8").splitlines():
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue  # a planted junk line, which the service must also tolerate
        return entries

    def reset(self) -> None:
        assert self.http.post("/reset").json() == RESET_OK

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=10)
        self.http.close()


@pytest.fixture(scope="session")
def api(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Service]:
    service = Service(DATA_DIR, tmp_path_factory.mktemp("service-logs") / "actions_log.jsonl")
    yield service
    service.stop()


@pytest.fixture(autouse=True)
def clean_state(api: Service) -> Iterator[None]:
    api.reset()
    yield


@pytest.fixture(scope="session", autouse=True)
def _fixtures_untouched() -> Iterator[None]:
    """The service must treat data/ as read-only, whatever the tests do to it."""
    before = {path.name: path.read_bytes() for path in DATA_DIR.glob("*.json")}
    yield
    after = {path.name: path.read_bytes() for path in DATA_DIR.glob("*.json")}
    assert before == after, "the service wrote to the fixture files"


class Services:
    """Starts services on demand, and restarts one over the same fixtures and log."""

    def __init__(self, tmp_path: Path) -> None:
        self._dir = tmp_path
        self._running: list[Service] = []

    def __call__(self, data_dir: Path, log_path: Path | None = None) -> Service:
        """Start a service on `data_dir` (typically a modified copy of the fixtures)."""
        if log_path is None:
            log_path = self._dir / f"log-{len(self._running)}.jsonl"
        service = Service(data_dir, log_path)
        self._running.append(service)
        return service

    def restart(self, service: Service) -> Service:
        """Stop `service` and start its successor: a new process would see the same log."""
        service.stop()
        self._running.remove(service)
        return self(service.data_dir, service.log_path)

    def stop_all(self) -> None:
        for service in self._running:
            service.stop()
        self._running.clear()


@pytest.fixture
def service_factory(tmp_path: Path) -> Iterator[Services]:
    """Extra services on modified copies of the fixtures, and restarts on one log."""
    services = Services(tmp_path)
    yield services
    services.stop_all()


@pytest.fixture
def fixtures_copy(tmp_path: Path) -> Path:
    """A mutable copy of data/ so tests can plant malformed rows without touching the originals."""
    target = tmp_path / "data"
    shutil.copytree(DATA_DIR, target)
    return target


def rewrite(data_dir: Path, name: str, mutate: Callable[[Any], Any]) -> None:
    """Load data/<name>.json, let `mutate` change it, and write it back."""
    path = data_dir / f"{name}.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(mutate(rows), indent=2), encoding="utf-8")


def expect_ok(body: dict[str, Any]) -> dict[str, Any]:
    assert body["ok"] is True, body
    assert set(body) == {"ok", "data"}, body
    return body["data"]


def expect_error(body: dict[str, Any], code: str) -> dict[str, Any]:
    assert body["ok"] is False, body
    assert set(body) == {"ok", "error"}, body
    error = body["error"]
    assert set(error) == {"code", "message"}, error
    assert error["code"] == code, body
    assert isinstance(error["message"], str) and error["message"].strip(), body
    return error


def expect_public_error(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    """A failure sent with a non-200 transport status is still the same envelope."""
    assert response.status_code == status, response.text
    error = expect_error(response.json(), code)
    assert code in PUBLIC_CODES
    return error


def assert_no_private_data(payload: Any) -> None:
    text = json.dumps(payload)
    leaked = [marker for marker in PRIVATE_MARKERS if marker in text]
    assert not leaked, f"private data leaked: {leaked}"
