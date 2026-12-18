"""The response envelope and the only error codes the public contract allows."""

from __future__ import annotations

from typing import Any, Literal

ErrorCode = Literal["forbidden", "not_found", "invalid_request", "needs_clarification"]

# The one code outside the contract. It is only used for failures the service did not
# expect (a crashed action, an unwritable log); nothing any caller can ask for produces it.
INTERNAL_ERROR = "internal_error"


class ToolError(Exception):
    """An expected, caller-facing failure. `code` is one of the four contract codes."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code: ErrorCode = code
        self.message = message

    def body(self) -> dict[str, Any]:
        return {"ok": False, "error": {"code": self.code, "message": self.message}}


def ok(data: Any) -> dict[str, Any]:
    return {"ok": True, "data": data}
