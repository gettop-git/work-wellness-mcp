"""End to end: start main.py as a real stdio MCP server, like a Host does,
and talk to it with the official MCP client."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from work_wellness.core.db import Database

from .conftest import DAY, T0, work

ROOT = Path(__file__).resolve().parent.parent
EXPECTED_TOOLS = {"get_current_streak", "get_activity_report", "get_focus_insights", "suggest_break",
                  "log_break", "log_mood", "get_daily_summary", "send_daily_report"}


async def _session(db_path: Path, steps):
    env = {**os.environ, "DB_PATH": str(db_path), "SMTP_HOST": "", "REPORT_TO_EMAIL": ""}
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "main.py")], env=env, cwd=str(ROOT))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await steps(session)


def _payload(result) -> dict:
    return json.loads(result.content[0].text)


def test_tools_are_discoverable_with_rich_descriptions(tmp_path):
    async def steps(s):
        return (await s.list_tools()).tools

    tools = asyncio.run(_session(tmp_path / "a.db", steps))
    assert {t.name for t in tools} == EXPECTED_TOOLS
    for t in tools:
        assert "Returns" in t.description, t.name
    hours = next(t for t in tools if t.name == "get_activity_report")
    schema = getattr(hours, "inputSchema", None) or getattr(hours, "input_schema")
    assert schema["properties"]["hours"]["maximum"] == 72


def test_calls_return_tool_results(tmp_path):
    db = Database(tmp_path / "b.db")
    db.init()
    db.insert_samples(work(T0, 30))

    async def steps(s):
        return (_payload(await s.call_tool("get_daily_summary", {"date": DAY.isoformat()})),
                _payload(await s.call_tool("send_daily_report", {"date": DAY.isoformat()})),
                _payload(await s.call_tool("log_mood", {"score": 5})),
                (await s.list_prompts()).prompts,
                (await s.list_resources()).resources)

    summary, send, mood, prompts, resources = asyncio.run(_session(tmp_path / "b.db", steps))
    assert summary["ok"] and summary["data"]["active_minutes"] > 0
    assert not send["ok"] and send["error"]["code"] == "email_not_configured"
    assert mood["ok"] and mood["data"]["mood_average_today"] == 5
    assert [p.name for p in prompts] == ["end_of_day_review"]
    assert str(resources[0].uri) == "wellness://settings"
