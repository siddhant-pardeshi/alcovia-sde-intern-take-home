"""The only place a source record becomes a public response: explicit allow-lists."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .records import Faq, ProgressEntry, Roadmap, Session, Student
from .scheduling import effective_status


def student_public(student: Student) -> dict[str, Any]:
    return {
        "student_id": student.student_id,
        # The stray leading space in " aarav khanna" is presentation noise, not identity;
        # the spelling itself is kept exactly as recorded.
        "name": " ".join(student.name.split()),
        "grade": student.grade,
        "coach_id": student.coach_id,
        "status": student.status,
    }


def session_public(session: Session, now: datetime) -> dict[str, Any]:
    return {
        "session_id": session.session_id,
        "student_id": session.student_id,
        "type": session.type,
        "mentor_name": session.mentor_name,
        "start": session.start,
        "duration_min": session.duration_min,
        "status": effective_status(session, now),
        # Only the family-facing summary is ever published, never the internal note.
        "summary": session.summary_for_family or None,
    }


def progress_public(entry: ProgressEntry) -> dict[str, Any]:
    return {
        "log_id": entry.log_id,
        "student_id": entry.student_id,
        "date": entry.date,
        "text": entry.text,
    }


def faq_public(faq: Faq) -> dict[str, Any]:
    return {
        "faq_id": faq.faq_id,
        "question": faq.question,
        "answer": faq.answer,
        "updated_at": faq.updated_at,
    }


def roadmap_public(roadmap: Roadmap) -> dict[str, Any]:
    # Roadmap records hold nothing private, and the typed model has already dropped
    # any undeclared key, so the record itself is the allow-list.
    return roadmap.model_dump()
