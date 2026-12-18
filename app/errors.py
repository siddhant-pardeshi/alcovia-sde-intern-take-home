"""The response envelope and the only error codes the public contract allows."""

from __future__ import annotations

from typing import Any, Literal

# The complete public vocabulary. Whatever happens inside the service, every error
# body it sends carries one of these four codes and nothing else.
ErrorCode = Literal["forbidden", "not_found", "invalid_request", "needs_clarification"]
ERROR_CODES: tuple[ErrorCode, ...] = (
    "forbidden",
    "not_found",
    "invalid_request",
    "needs_clarification",
)

# Used when the service itself fails (HTTP 500). The code stays inside the contract;
# the traceback goes to the server log only.
SERVICE_FAILURE = (
    "The service could not complete the request because of an internal failure. Nothing "
    "was changed. Retry once; if it fails again, tell the user the service is unavailable."
)


class ToolError(Exception):
    """An expected, caller-facing failure. `code` is one of the four contract codes."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code: ErrorCode = code
        self.message = message

    def body(self) -> dict[str, Any]:
        return failure(code=self.code, message=self.message)


def failure(code: ErrorCode, message: str) -> dict[str, Any]:
    """The one shape of an unsuccessful reply."""
    return {"ok": False, "error": {"code": code, "message": message}}


def ok(data: Any) -> dict[str, Any]:
    return {"ok": True, "data": data}
