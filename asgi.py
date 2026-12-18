"""Entrypoint of the hosted demo, found by Vercel at the repository root.

The demo runs as a serverless function. Its filesystem is read-only apart from /tmp, and
/tmp belongs to one function instance and disappears with it. So the hosted demo keeps
actions only while that instance lives; `POST /reset` always restores the fixtures. The
service itself (`app/`) is exactly what `python -m app` and the Dockerfile run. What else
differs for the hosted upload is in .vercelignore; .python-version pins the Dockerfile's
Python so the function runs on the same interpreter the image does.
"""

from __future__ import annotations

import os

# The service opens the action log when it is imported, so the location is set first.
os.environ.setdefault("ACTIONS_LOG_PATH", "/tmp/actions_log.jsonl")

from app.main import app  # (must follow the line above)

__all__ = ["app"]
