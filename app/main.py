"""FastAPI wiring: five routes, one envelope, every failure shaped for a model."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import config
from .errors import INTERNAL_ERROR, ToolError, ok
from .policy import authenticate
from .store import Store
from .tools import TOOLS, TOOLS_BY_NAME, catalog
from .tools.schemas import ToolRequest
from .validation import describe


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
                {
                    "ok": False,
                    "error": {
                        "code": "invalid_request",
                        "message": "Invalid request: the body must be a JSON object.",
                    },
                },
                status_code=400,
            )
        return JSONResponse(
            {
                "ok": False,
                "error": {"code": "invalid_request", "message": describe(errors, root="")},
            },
            status_code=200,
        )

    @app.exception_handler(Exception)
    async def unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            {
                "ok": False,
                "error": {
                    "code": INTERNAL_ERROR,
                    "message": (
                        "The service hit an unexpected error; the request was not completed."
                    ),
                },
            },
            status_code=500,
        )

    @app.get("/", include_in_schema=False)
    async def index() -> dict[str, str]:
        return {
            "service": "Alcovia Assistant Tools",
            "docs": "/docs",
            "tools": "/tools",
            "health": "/health",
        }

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "now": store.now.isoformat(), "tools": len(TOOLS)}

    @app.get("/tools")
    async def tools() -> dict[str, Any]:
        return catalog(store.now.isoformat(), str(store.tz))

    # Plain `def` on purpose: FastAPI runs sync endpoints in its threadpool, so handlers
    # do their (tiny) file I/O off the event loop and the store lock is what serialises
    # actions — the same interleaving a real deployment sees.
    @app.post("/tools/{tool_name}")
    def call_tool(tool_name: str, request: ToolRequest) -> dict[str, Any]:
        tool = TOOLS_BY_NAME.get(tool_name)
        if tool is None:
            raise ToolError(
                "not_found",
                f"No tool named '{tool_name[:64]}'. Available tools: {', '.join(TOOLS_BY_NAME)}.",
            )
        caller = authenticate(store.callers, request.caller_id, request.role)
        args = tool.parse_args(request.args)
        with store.lock:
            return ok(tool.handler(store, caller, args))

    @app.post("/reset")
    def reset() -> dict[str, Any]:
        store.reset()
        return {"ok": True}

    return app


app = create_app()
