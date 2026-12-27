"""Launch the music-notation-extractor FastAPI backend as a standalone process.

Used by the Electron desktop shell and by the bundled backend runtime:

    .venv/Scripts/python backend/serve.py

Environment variables:
    SC_HOST            bind address (default 127.0.0.1)
    SC_PORT            port (default 8000)
    SC_DATA_DIR        job storage folder
    SC_FRONTEND_DIST   built frontend folder to serve
    SC_LOG_LEVEL       uvicorn log level (default warning)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if not getattr(sys, "frozen", False):
    for entry in (HERE, HERE.parent / "engine"):
        if entry.is_dir() and str(entry) not in sys.path:
            sys.path.insert(0, str(entry))

import uvicorn  # noqa: E402

from app.main import app  # noqa: E402


def main() -> None:
    host = os.environ.get("SC_HOST", "127.0.0.1")
    port = int(os.environ.get("SC_PORT", "8000"))
    log_level = os.environ.get("SC_LOG_LEVEL", "warning")
    uvicorn.run(app, host=host, port=port, log_level=log_level, access_log=False)


if __name__ == "__main__":
    main()
