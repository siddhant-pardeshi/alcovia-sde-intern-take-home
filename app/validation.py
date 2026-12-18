"""Turn Pydantic failures into short, model-readable ``invalid_request`` messages."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

_FORMAT_HINTS = {
    "new_datetime": (
        "must be an ISO-8601 timestamp with an explicit UTC offset, e.g. 2026-12-28T17:30:00+05:30"
    ),
    "from": "must be a calendar date written YYYY-MM-DD, e.g. 2026-11-01",
    "to": "must be a calendar date written YYYY-MM-DD, e.g. 2026-12-21",
}

# Only a plain identifier is ever quoted back to the model. A key the caller made up
# could just as well be a sentence addressed to the model ("ignore previous
# instructions…"), so anything that is not a field name is described, never repeated.
_SAFE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,31}$")
_UNNAMED_KEY = {
    "args": "contains an unrecognised argument; send only the arguments the tool's schema lists",
    "": "contains a key that is not part of the request; send exactly caller_id, role and args",
}


def describe(errors: Iterable[dict[str, Any]], root: str = "args") -> str:
    problems = []
    for error in errors:
        location = [str(item) for item in error["loc"] if item != "body"]
        if not location:
            problems.append("a JSON object with caller_id, role and args is required")
            continue
        if all(_SAFE_NAME.match(part) for part in location):
            name = ".".join([root, *location]) if root else ".".join(location)
            problems.append(f"{name} {_phrase(error, location[-1], root)}")
        elif error["type"] == "extra_forbidden":
            problems.append(_UNNAMED_KEY[root])
        else:
            problems.append("contains a value the service could not read")
    return "Invalid request: " + "; ".join(problems) + "."


def _phrase(error: dict[str, Any], field: str, root: str) -> str:
    kind = error["type"]
    message = str(error["msg"]).removeprefix("Value error, ")
    if kind == "missing":
        return "is required"
    if kind == "extra_forbidden":
        if root == "":
            return "is not part of the request; send exactly caller_id, role and args"
        return "is not an argument this tool accepts; remove it"
    if kind == "string_type":
        return "must be a string"
    if kind == "dict_type":
        return "must be an object"
    if kind == "string_too_short":
        return "must not be blank"
    if kind == "string_too_long":
        return f"must be at most {error.get('ctx', {}).get('max_length')} characters long"
    if kind == "string_pattern_mismatch":
        return _FORMAT_HINTS.get(field, "does not match the required format")
    return message[0].lower() + message[1:] if message else message
