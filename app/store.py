"""Runtime state: the immutable fixtures plus a replay of everything actions changed.

The JSON files are read once and never written. Every successful action appends one
line to an append-only event log, and that log is the record of what happened: at
startup it is validated record by record and replayed over the pristine fixtures, so a
moved session is still moved and a used reschedule is still used after a restart.

The log is treated as untrusted input. A final line that is not complete JSON is an
interrupted write and is dropped. Anything else that is malformed, out of order,
duplicated or contrary to the programme rules makes the whole log untrustworthy, and
the service refuses to start rather than serve a schedule or an allowance it cannot
vouch for. ``reset`` empties the log and returns to the pristine fixtures.
"""

from __future__ import annotations

import errno
import json
import os
import re
import threading
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any, BinaryIO, TypeVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from .errors import ToolError
from .policy import (
    OUT_OF_SCOPE_SESSION,
    ROLES,
    Caller,
    ReschedulePolicy,
    build_registry,
    collapse_superseded,
)
from .records import Coach, Faq, Parent, ProgressEntry, Roadmap, Session, Student
from .rescheduling import Move, plan_move
from .scheduling import start_of
from .timeutil import parse_instant, parse_log_date

FIXTURES = ("students", "parents", "coaches", "sessions", "progress_logs", "faqs", "roadmaps")
ID_PREFIXES = {"escalate_to_coach": "T", "log_feedback": "FB"}
T = TypeVar("T", bound=BaseModel)

# Exactly the fields the service writes for each kind of action, and the field that
# carries a generated id (whose numbers must run 1, 2, 3… through the log).
_RECORD_FIELDS = {
    "reschedule_session": frozenset(
        {
            "action",
            "timestamp",
            "actor_id",
            "role",
            "session_id",
            "student_id",
            "old_start",
            "new_start",
        }
    ),
    "escalate_to_coach": frozenset(
        {
            "action",
            "timestamp",
            "actor_id",
            "role",
            "task_id",
            "student_id",
            "coach_id",
            "reason",
            "summary",
        }
    ),
    "log_feedback": frozenset(
        {"action", "timestamp", "actor_id", "role", "feedback_id", "student_id", "text"}
    ),
}
_GENERATED_ID = {"escalate_to_coach": "task_id", "log_feedback": "feedback_id"}


class ActionLogCorrupt(Exception):
    """The action log on disk is not a trustworthy history, so the service cannot start."""


def _read_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _rows(model: type[T], raw: Iterable[Any]) -> list[T]:
    return [model.model_validate(row) for row in raw]


def _load_sessions(rows: list[Session]) -> tuple[dict[str, Session], dict[str, set[str]]]:
    """Collapse exact duplicate rows; withdraw ids whose rows disagree.

    S057 appears twice with identical content, so families see it once. An id whose
    rows differ cannot be resolved without guessing, so it is withdrawn from reads and
    mapped to the students its rows name, so scope can still be decided for it.
    """
    sessions: dict[str, Session] = {}
    conflicting: dict[str, set[str]] = {}
    for row in rows:
        seen = sessions.get(row.session_id)
        if seen is None:
            sessions[row.session_id] = row
        elif seen != row:
            conflicting[row.session_id] = {seen.student_id, row.student_id}
    for session_id in conflicting:
        del sessions[session_id]
    return sessions, conflicting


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


def _well_formed(action: str, entry: dict[str, Any]) -> bool:
    """Instants parse; a generated id has its action's prefix and at least four digits."""
    for field in ("old_start", "new_start"):
        if field in entry:
            try:
                parse_instant(entry[field])
            except ValueError:
                return False
    prefix = ID_PREFIXES.get(action)
    if prefix is not None:
        return re.fullmatch(rf"{prefix}-\d{{4,}}", entry[_GENERATED_ID[action]]) is not None
    return True


def _sync(handle: BinaryIO) -> None:
    """Make the line durable before the caller is told it happened."""
    try:
        os.fsync(handle.fileno())
    except OSError as error:
        if error.errno not in (errno.EINVAL, errno.ENOTSUP):
            raise  # a filesystem that cannot fsync a file is not allowed to stop actions


class Store:
    def __init__(self, data_dir: Path, log_path: Path) -> None:
        self.lock = threading.RLock()
        self.log_path = log_path
        log_path.parent.mkdir(parents=True, exist_ok=True)

        meta = _read_json(data_dir / "meta.json")
        self.now = parse_instant(meta["now"])
        self.tz = ZoneInfo(meta["timezone"])

        self._fixtures = {name: _read_json(data_dir / f"{name}.json") for name in FIXTURES}
        self.policy = ReschedulePolicy.from_faqs(
            collapse_superseded(_rows(Faq, self._fixtures["faqs"]))
        )

        self._load()
        self._recover()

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
        self.sessions, self.ambiguous_sessions = _load_sessions(_rows(Session, fx["sessions"]))
        self.roadmaps = {r.student_id: r for r in _rows(Roadmap, fx["roadmaps"])}
        self.faqs = collapse_superseded(_rows(Faq, fx["faqs"]))
        self.progress_by_student = _load_progress(
            _rows(ProgressEntry, fx["progress_logs"]), self.students
        )
        self.action_log: list[dict[str, Any]] = []
        self._counters: dict[str, int] = {}

    def reset(self) -> None:
        """Return to the original dataset with an empty log. Safe to repeat."""
        with self.lock:
            # The log goes first. If the process died between these two steps, a restart
            # would replay nothing, which is exactly what a reset means.
            self.log_path.write_bytes(b"")
            self._load()

    # ------------------------------------------------------------------ recovery

    def _recover(self) -> None:
        """Rebuild what earlier runs did, in the order they did it."""
        for number, entry in self._history():
            actor = self.callers.get(entry["actor_id"])
            if actor is None or actor.role != entry["role"]:
                raise self._corrupt(number, "names an actor who is not signed in")
            if entry["action"] == "reschedule_session":
                self._replay_move(number, entry, actor)
            elif entry["action"] == "escalate_to_coach":
                self._replay_task(number, entry, actor)
            else:
                self._replay_feedback(number, entry, actor)

    def _history(self) -> list[tuple[int, dict[str, Any]]]:
        """Every record in the log, oldest first, each one checked before it is trusted.

        The log is left ending on a line boundary, so the next record appended cannot
        be glued onto a fragment.
        """
        if not self.log_path.exists():
            return []
        raw = self.log_path.read_bytes()
        cut = raw.rfind(b"\n") + 1  # the byte after the last complete line
        lines = raw[:cut].split(b"\n")[:-1]
        history = [
            (number, self._record(number, line))
            for number, line in enumerate(lines, 1)
            if line.strip()  # a blank line holds no record and hides none
        ]
        tail = raw[cut:]
        if not tail.strip():
            return history
        try:
            # A complete record that lost its newline is kept; it just gets one back.
            history.append((len(lines) + 1, self._record(len(lines) + 1, tail)))
        except ActionLogCorrupt:
            # An interrupted write: the call it belonged to was never answered, so the
            # fragment is cut away and the previous state stands.
            self.log_path.write_bytes(raw[:cut])
            return history
        with self.log_path.open("ab") as handle:
            handle.write(b"\n")
        return history

    def _record(self, number: int, piece: bytes) -> dict[str, Any]:
        try:
            entry: Any = json.loads(piece)
        except ValueError:
            raise self._corrupt(number, "is not a complete JSON record") from None
        if not isinstance(entry, dict):
            raise self._corrupt(number, "is not a JSON object")
        action = entry.get("action")
        if not isinstance(action, str) or action not in _RECORD_FIELDS:
            raise self._corrupt(number, "records an action the service never writes")
        if set(entry) != _RECORD_FIELDS[action]:
            raise self._corrupt(number, "does not have exactly the fields the service writes")
        if not all(isinstance(value, str) and value.strip() for value in entry.values()):
            raise self._corrupt(number, "has a field that is not a non-empty string")
        if entry["timestamp"] != self.now.isoformat() or entry["role"] not in ROLES:
            raise self._corrupt(number, "does not carry this programme's clock and a known role")
        if not _well_formed(action, entry):
            raise self._corrupt(number, "has a malformed id or timestamp")
        return entry

    def _corrupt(self, number: int, reason: str) -> ActionLogCorrupt:
        # The message names the line and the defect, never the record's own text.
        return ActionLogCorrupt(
            f"{self.log_path.name} line {number} {reason}. The action log is not a "
            "trustworthy history: restore a good copy, or delete the file to start again "
            "from the original dataset."
        )

    def _replay_move(self, number: int, entry: dict[str, Any], actor: Caller) -> None:
        session = self.sessions.get(entry["session_id"])
        if session is None or session.student_id != entry["student_id"]:
            raise self._corrupt(number, "moves a session that is not where the log says")
        if session.student_id not in actor.student_ids:
            raise self._corrupt(number, "was recorded for a caller outside the student's circle")
        if session.start != entry["old_start"]:
            raise self._corrupt(
                number, "is out of order or duplicated: the session was not at that time"
            )
        try:
            move = plan_move(
                self.sessions,
                session,
                entry["new_start"],
                self.now,
                self.tz,
                self.policy,
                self.reschedules_this_month(session.student_id),
            )
        except ToolError as error:
            raise self._corrupt(
                number, f"describes a move the programme rules refuse ({error.code})"
            ) from None
        self.sessions[session.session_id] = move.moved
        self.action_log.append(entry)

    def _replay_task(self, number: int, entry: dict[str, Any], actor: Caller) -> None:
        student = self._replayed_student(number, entry, actor)
        coach = self.coaches.get(student.coach_id)
        if coach is None or coach.coach_id != entry["coach_id"]:
            raise self._corrupt(number, "names a coach who is not the student's assigned coach")
        self._take_number(number, entry, "escalate_to_coach")
        self.action_log.append(entry)

    def _replay_feedback(self, number: int, entry: dict[str, Any], actor: Caller) -> None:
        self._replayed_student(number, entry, actor)
        self._take_number(number, entry, "log_feedback")
        self.action_log.append(entry)

    def _replayed_student(self, number: int, entry: dict[str, Any], actor: Caller) -> Student:
        student = self.students.get(entry["student_id"])
        if student is None or student.student_id not in actor.student_ids:
            raise self._corrupt(number, "was recorded for a caller outside the student's circle")
        return student

    def _take_number(self, number: int, entry: dict[str, Any], action: str) -> None:
        """Generated ids run 1, 2, 3… through the log; a gap or a repeat means tampering."""
        field = _GENERATED_ID[action]
        expected = f"{ID_PREFIXES[action]}-{self._counters.get(action, 0) + 1:04d}"
        if entry[field] != expected:
            raise self._corrupt(number, f"breaks the {field} sequence")
        self._counters[action] = self._counters.get(action, 0) + 1

    # ------------------------------------------------------------------ reads

    def students_in_scope(self, caller: Caller) -> list[Student]:
        return [self.students[student_id] for student_id in sorted(caller.student_ids)]

    def sessions_of(self, student_id: str) -> list[Session]:
        rows = [s for s in self.sessions.values() if s.student_id == student_id]
        rows.sort(key=lambda session: (start_of(session), session.session_id))
        return rows

    def session_in_scope(self, caller: Caller, session_id: str) -> Session:
        """Resolve a session id without revealing which ids exist.

        An id that is unknown, belongs to another family, or is ambiguous between
        records of other students all get the same refusal. Only a caller inside the
        student's circle is told that an id is ambiguous.
        """
        session = self.sessions.get(session_id)
        if session is not None and session.student_id in caller.student_ids:
            return session
        owners = self.ambiguous_sessions.get(session_id, frozenset())
        if owners & caller.student_ids:
            raise ToolError(
                "needs_clarification",
                "This session_id matches more than one different session record, so it "
                "cannot be used until the records are cleaned up.",
            )
        raise ToolError("forbidden", OUT_OF_SCOPE_SESSION)

    def faqs_visible_to(self, caller: Caller) -> list[Faq]:
        """Public FAQs for everyone; anything not marked public is coach-only."""
        if caller.role == "coach":
            return list(self.faqs)
        return [faq for faq in self.faqs if faq.audience == "all"]

    def reschedules_this_month(self, student_id: str) -> int:
        """Successful reschedules logged for this student in the current programme month.

        The programme clock is fixed, so every logged move happened this month.
        """
        return sum(
            1
            for entry in self.action_log
            if entry["action"] == "reschedule_session" and entry["student_id"] == student_id
        )

    # ------------------------------------------------------------------ writes

    def commit_move(self, actor: Caller, move: Move) -> Session:
        """Apply a planned move and write its audit line — or do neither."""
        self.sessions[move.session.session_id] = move.moved
        try:
            self.record(
                "reschedule_session",
                actor,
                session_id=move.session.session_id,
                student_id=move.session.student_id,
                old_start=move.session.start,
                new_start=move.new_start,
            )
        except OSError:
            self.sessions[move.session.session_id] = move.session  # no log line, no move
            raise
        return move.moved

    def record(
        self, action: str, actor: Caller, *, id_field: str | None = None, **details: Any
    ) -> dict[str, Any]:
        """Append one audit entry. Nothing is committed until the line is safely on disk."""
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
        self._append(entry)
        if id_field is not None:
            # Only id-issuing actions are counted, live and at recovery alike.
            self._counters[action] = number
        self.action_log.append(entry)
        return entry

    def _append(self, entry: dict[str, Any]) -> None:
        line = (json.dumps(entry) + "\n").encode("utf-8")
        size = self.log_path.stat().st_size if self.log_path.exists() else 0
        try:
            with self.log_path.open("ab") as handle:
                handle.write(line)
                handle.flush()
                _sync(handle)
        except OSError:
            self._truncate(size)  # a half-written line must not outlive this process
            raise

    def _truncate(self, size: int) -> None:
        try:
            with self.log_path.open("r+b") as handle:
                handle.truncate(size)
        except OSError:
            pass  # the next start-up will then refuse the torn log rather than replay it
