"""Runtime state: an immutable copy of the fixtures plus everything actions change.

The JSON files are read once and never written. Every reset rebuilds the runtime
objects from that pristine copy, so reset is exact and idempotent.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from .errors import ToolError
from .policy import Caller, ReschedulePolicy, build_registry, collapse_superseded
from .records import Coach, Faq, Parent, ProgressEntry, Roadmap, Session, Student
from .scheduling import start_of
from .timeutil import parse_instant, parse_log_date

FIXTURES = ("students", "parents", "coaches", "sessions", "progress_logs", "faqs", "roadmaps")
ID_PREFIXES = {"escalate_to_coach": "T", "log_feedback": "FB"}
T = TypeVar("T", bound=BaseModel)


def _read_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _rows(model: type[T], raw: Iterable[Any]) -> list[T]:
    return [model.model_validate(row) for row in raw]


def _load_sessions(rows: list[Session]) -> tuple[dict[str, Session], set[str]]:
    """Collapse exact duplicate rows; flag ids whose rows disagree.

    S057 appears twice with identical content, so families see it once. An id whose
    rows differ cannot be resolved without guessing, so it is withdrawn from reads and
    any action on it asks for clarification.
    """
    sessions: dict[str, Session] = {}
    ambiguous: set[str] = set()
    for row in rows:
        seen = sessions.get(row.session_id)
        if seen is None:
            sessions[row.session_id] = row
        elif seen != row:
            ambiguous.add(row.session_id)
    for session_id in ambiguous:
        del sessions[session_id]
    return sessions, ambiguous


def _load_progress(
    rows: list[ProgressEntry], students: dict[str, Student]
) -> dict[str, list[tuple[date, ProgressEntry]]]:
    """Group entries by canonical student id, earliest first.

    An entry whose student_id is not a canonical id (the lowercase ``st003`` row) or
    whose date is unreadable cannot be attributed to anyone, so it is left out rather
    than merged into a student it merely resembles.
    """
    grouped: dict[str, list[tuple[date, ProgressEntry]]] = {}
    for row in rows:
        day = parse_log_date(row.date)
        if row.student_id in students and day is not None:
            grouped.setdefault(row.student_id, []).append((day, row))
    for entries in grouped.values():
        entries.sort(key=lambda entry: entry[0])  # stable: equal dates keep source order
    return grouped


class Store:
    def __init__(self, data_dir: Path, log_path: Path) -> None:
        self.lock = threading.RLock()
        self.log_path = log_path
        log_path.parent.mkdir(parents=True, exist_ok=True)

        meta = _read_json(data_dir / "meta.json")
        self.now = parse_instant(meta["now"])
        self.tz = ZoneInfo(meta["timezone"])
        local_now = self.now.astimezone(self.tz)
        self._month = (local_now.year, local_now.month)

        self._fixtures = {name: _read_json(data_dir / f"{name}.json") for name in FIXTURES}
        current_faqs = collapse_superseded(_rows(Faq, self._fixtures["faqs"]))
        self.policy = ReschedulePolicy.from_faqs(current_faqs, local_now.year)

        self._load()
        self._seed_counters()

    # ------------------------------------------------------------------ state

    def _load(self) -> None:
        fx = self._fixtures
        self.students = {s.student_id: s for s in _rows(Student, fx["students"])}
        self.coaches = {c.coach_id: c for c in _rows(Coach, fx["coaches"])}
        self.callers = build_registry(
            self.students.values(),
            _rows(Parent, fx["parents"]),
            self.coaches.values(),
        )
        self.sessions, self.ambiguous_session_ids = _load_sessions(_rows(Session, fx["sessions"]))
        self.roadmaps = {r.student_id: r for r in _rows(Roadmap, fx["roadmaps"])}
        self.faqs = collapse_superseded(_rows(Faq, fx["faqs"]))
        self.progress_by_student = _load_progress(
            _rows(ProgressEntry, fx["progress_logs"]), self.students
        )
        self.action_log: list[dict[str, Any]] = []
        self._counters: dict[str, int] = {}

    def reset(self) -> None:
        """Restore the original dataset and clear the action log. Safe to repeat."""
        with self.lock:
            self._load()
            self.log_path.write_bytes(b"")

    def _seed_counters(self) -> None:
        """After a restart, keep generated ids unique with respect to the existing log."""
        highest: dict[str, int] = {}
        for entry in self._read_log():
            for action, field in (
                ("escalate_to_coach", "task_id"),
                ("log_feedback", "feedback_id"),
            ):
                value = entry.get(field, "")
                if isinstance(value, str) and value.rsplit("-", 1)[-1].isdigit():
                    highest[action] = max(highest.get(action, 0), int(value.rsplit("-", 1)[-1]))
        self._counters = highest

    def _read_log(self) -> list[dict[str, Any]]:
        if not self.log_path.exists():
            return []
        entries = []
        for line in self.log_path.read_text(encoding="utf-8").splitlines():
            try:
                parsed = json.loads(line)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                entries.append(parsed)
        return entries

    # ------------------------------------------------------------------ reads

    def students_in_scope(self, caller: Caller) -> list[Student]:
        return [self.students[student_id] for student_id in sorted(caller.student_ids)]

    def sessions_of(self, student_id: str) -> list[Session]:
        rows = [s for s in self.sessions.values() if s.student_id == student_id]
        rows.sort(key=lambda session: (start_of(session), session.session_id))
        return rows

    def session(self, session_id: str) -> Session:
        if session_id in self.ambiguous_session_ids:
            raise ToolError(
                "needs_clarification",
                "This session_id matches more than one different session record, so it "
                "cannot be used until the records are cleaned up.",
            )
        session = self.sessions.get(session_id)
        if session is None:
            raise ToolError("not_found", "No session matches this session_id.")
        return session

    def faqs_visible_to(self, caller: Caller) -> list[Faq]:
        """Public FAQs for everyone; anything not marked public is coach-only."""
        if caller.role == "coach":
            return list(self.faqs)
        return [faq for faq in self.faqs if faq.audience == "all"]

    def reschedules_this_month(self, student_id: str) -> int:
        """Successful reschedules logged for this student in the current programme month."""
        return sum(
            1
            for entry in self.action_log
            if entry["action"] == "reschedule_session"
            and entry["student_id"] == student_id
            and self._month_of(entry["timestamp"]) == self._month
        )

    def _month_of(self, timestamp: str) -> tuple[int, int]:
        local = parse_instant(timestamp).astimezone(self.tz)
        return (local.year, local.month)

    # ------------------------------------------------------------------ writes

    def put_session(self, session: Session) -> None:
        self.sessions[session.session_id] = session

    def record(
        self, action: str, actor: Caller, *, id_field: str | None = None, **details: Any
    ) -> dict[str, Any]:
        """Append one audit entry to the in-memory log and to ``actions_log.jsonl``.

        Nothing is committed until the line is on disk: if the write fails, the log,
        the id counters and (because the caller rolls back) the dataset are untouched.
        """
        number = self._counters.get(action, 0) + 1
        entry: dict[str, Any] = {
            "action": action,
            "timestamp": self.now.isoformat(),
            "actor_id": actor.caller_id,
            "role": actor.role,
        }
        if id_field is not None:
            entry[id_field] = f"{ID_PREFIXES[action]}-{number:04d}"
        entry.update(details)
        with self.log_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry) + "\n")
        self._counters[action] = number
        self.action_log.append(entry)
        return entry
