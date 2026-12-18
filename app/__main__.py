"""`python -m app` serves the tool layer on 0.0.0.0:$PORT (default 8000)."""

from __future__ import annotations

import os

import uvicorn

from .store import ActionLogCorrupt


def main() -> None:
    # Importing builds the service, which replays the action log. When that cannot be
    # done the start stops with one clear line for the operator, not a traceback.
    try:
        from .main import app
    except ActionLogCorrupt as error:
        raise SystemExit(str(error)) from None
    except OSError as error:
        raise SystemExit(f"The service could not start: {error}") from None
    uvicorn.run(
        app,
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8000")),
    )


if __name__ == "__main__":
    main()
