"""Logging that never touches stdout.

In a stdio MCP server stdout carries the JSON-RPC protocol, so any stray
print() would corrupt it. All logs therefore go to stderr (and, for the
tracker, optionally to a file).
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path


def setup_logging(name: str, log_file: Path | None = None, level: int = logging.INFO) -> logging.Logger:
    handlers: list[logging.Handler] = []
    if sys.stderr is not None:  # pythonw.exe has no console, so stderr can be None
        handlers.append(logging.StreamHandler(sys.stderr))
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
        handlers=handlers or [logging.NullHandler()],
        force=True,
    )
    return logging.getLogger(name)
