"""Project rules that are easy to break by accident."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_no_print_in_server_or_tracker_code():
    """stdout is the MCP protocol channel: print() would corrupt it. Log to stderr instead."""
    offenders = []
    files = [ROOT / "main.py", *(ROOT / "work_wellness").rglob("*.py"), *(ROOT / "tracker").rglob("*.py")]
    for path in files:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "print":
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not offenders, offenders


def test_server_does_not_import_windows_only_packages():
    """The MCP server must start on any OS, without the tracker's dependencies."""
    text = (ROOT / "main.py").read_text(encoding="utf-8")
    for pkg in ("win32", "pynput", "plyer"):
        assert pkg not in text
