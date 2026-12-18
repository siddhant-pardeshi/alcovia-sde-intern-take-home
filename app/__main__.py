"""`python -m app` serves the tool layer on 0.0.0.0:$PORT (default 8000)."""

from __future__ import annotations

import os

import uvicorn

from .main import app


def main() -> None:
    uvicorn.run(
        app,
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8000")),
    )


if __name__ == "__main__":
    main()
