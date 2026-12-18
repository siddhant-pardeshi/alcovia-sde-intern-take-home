"""FastAPI wiring: five routes, one envelope, every failure shaped for a model."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import config
from .errors import SERVICE_FAILURE, ErrorCode, ToolError, failure, ok
from .policy import authenticate
from .store import Store
from .tools import TOOLS_BY_NAME, catalog
from .tools.schemas import ToolRequest
from .validation import describe

# The largest legitimate request is a few KiB (a 2000-character summary, JSON-escaped).
MAX_BODY_BYTES = 64 * 1024
# How much of a body the service has already refused it will still read and throw away.
DRAIN_LIMIT_BYTES = 16 * 1024 * 1024
_TOO_LARGE = f"Invalid request: the body is larger than {MAX_BODY_BYTES // 1024} KiB."
_ROUTE_ERRORS: dict[int, tuple[ErrorCode, str]] = {
    404: (
        "not_found",
        "There is no route at this path. Tools are called at POST /tools/<name>; see GET /tools.",
    ),
    405: (
        "invalid_request",
        "This route does not accept that method. Tools are called with POST.",
    ),
}


class BodySizeLimit:
    """Refuse an oversized body with a declared limit, before it is parsed.

    A declared Content-Length is checked up front. A streamed body is counted as it
    arrives; the moment the limit is passed the body is cut short and whatever the app
    replies to that truncated body is replaced by the refusal, so nothing downstream
    ever handles more than `limit` bytes. The remainder of a refused body is read and
    discarded first, so the sender can finish and read the reply instead of meeting a
    closed socket — up to a bound, after which the connection is simply dropped.
    """

    def __init__(self, app: ASGIApp, limit: int = MAX_BODY_BYTES) -> None:
        self.app, self.limit = app, limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        for name, value in scope.get("headers") or ():
            if name == b"content-length":
                if value.isdigit() and int(value) > self.limit:
                    return await self._refuse(scope, receive, send)
                break
        seen, overflow = 0, False

        async def counted() -> Message:
            nonlocal seen, overflow
            if overflow:
                return {"type": "http.request", "body": b"", "more_body": False}
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                overflow = seen > self.limit
            return message

        async def guarded(message: Message) -> None:
            if not overflow:  # the app's reply to a body it never fully saw is discarded
                await send(message)

        await self.app(scope, counted, guarded)
        if overflow:
            await self._refuse(scope, receive, send)

    async def _refuse(self, scope: Scope, receive: Receive, send: Send) -> None:
        drained = 0
        while drained < DRAIN_LIMIT_BYTES:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            drained += len(message.get("body", b""))
            if message["type"] == "http.request" and not message.get("more_body", False):
                break
        response = JSONResponse(
            failure("invalid_request", _TOO_LARGE),
            status_code=413,
            headers={"connection": "close"},
        )
        await response(scope, receive, send)


def create_app(data_dir: Path | None = None, log_path: Path | None = None) -> FastAPI:
    store = Store(data_dir or config.data_dir(), log_path or config.actions_log_path())

    app = FastAPI(
        title="Alcovia Assistant Tools",
        version="1.0.0",
        description=(
            "HTTP tool layer for the in-app AI assistant. Start with `GET /tools`; "
            "call tools with `POST /tools/<name>`; restore a clean dataset with `POST /reset`."
        ),
    )
    app.state.store = store
    app.add_middleware(BodySizeLimit)

    @app.exception_handler(ToolError)
    async def tool_error(_: Request, exc: ToolError) -> JSONResponse:
        # Tool outcomes travel in the envelope. The transport stays 200 so a
        # model-driven client can always read the body instead of handling HTTP errors.
        return JSONResponse(exc.body(), status_code=200)

    @app.exception_handler(RequestValidationError)
    async def malformed_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        if any(error["type"] == "json_invalid" for error in errors):
            return JSONResponse(
                failure("invalid_request", "Invalid request: the body must be a JSON object."),
                status_code=400,
            )
        return JSONResponse(failure("invalid_request", describe(errors, root="")), status_code=200)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code, message = _ROUTE_ERRORS.get(
            exc.status_code, ("invalid_request", "The request could not be served.")
        )
        return JSONResponse(
            failure(code, message), status_code=exc.status_code, headers=exc.headers
        )

    @app.exception_handler(Exception)
    async def unexpected_error(_: Request, __: Exception) -> JSONResponse:
        # Starlette re-raises afterwards, so the traceback reaches the server log and the
        # server closes the connection. Saying so here spares a keep-alive client from
        # reusing a socket that is already gone. The caller gets one of the four public
        # codes and no detail about the failure.
        return JSONResponse(
            failure("invalid_request", SERVICE_FAILURE),
            status_code=500,
            headers={"connection": "close"},
        )

    @app.get("/", include_in_schema=False)
    async def index(request: Request) -> Response:
        pointers = {
            "service": "Alcovia Assistant Tools",
            "docs": "/docs",
            "tools": "/tools",
            "health": "/health",
        }
        # A browser opening the base URL (a person following a link to a hosted demo) goes
        # straight to the interactive docs. A script, which asks for anything, gets the
        # same pointers as JSON.
        if "text/html" in request.headers.get("accept", ""):
            return RedirectResponse("/docs")
        return JSONResponse(pointers)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "now": store.now.isoformat(), "tools": len(TOOLS_BY_NAME)}

    @app.get("/tools")
    async def tools() -> dict[str, Any]:
        return catalog(store.now.isoformat(), str(store.tz), store.policy)

    # Plain `def` on purpose: FastAPI runs sync endpoints in its threadpool, so handlers
    # do their (tiny) file I/O off the event loop and the store lock is what serialises
    # actions — the same interleaving a real deployment sees.
    @app.post("/tools/{tool_name}")
    def call_tool(tool_name: str, request: ToolRequest) -> dict[str, Any]:
        tool = TOOLS_BY_NAME.get(tool_name)
        if tool is None:
            # The unknown name is deliberately not repeated: whatever a caller put there
            # would otherwise travel verbatim into the model's context.
            raise ToolError(
                "not_found", f"No tool has this name. Available tools: {', '.join(TOOLS_BY_NAME)}."
            )
        caller = authenticate(store.callers, request.caller_id, request.role)
        args = tool.parse_args(request.args)
        with store.lock:
            return ok(tool.handler(store, caller, args))

    @app.post("/reset")
    def reset() -> dict[str, Any]:
        store.reset()
        return ok({"reset": True})

    return app


app = create_app()
