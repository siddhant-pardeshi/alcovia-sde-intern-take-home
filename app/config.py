"""Filesystem locations. Both can be overridden by environment when hosting."""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    return Path(os.environ.get("DATA_DIR") or REPO_ROOT / "data")


def actions_log_path() -> Path:
    return Path(os.environ.get("ACTIONS_LOG_PATH") or REPO_ROOT / "actions_log.jsonl")
