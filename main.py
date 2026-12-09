"""work-wellness MCP server (stdio).

The Host (Claude Desktop / Claude Code / Cursor) starts this file as a child
process and talks JSON-RPC to it over stdin/stdout. This file is the thin
protocol layer only:

    tool function  ->  validate input (Pydantic)  ->  service  ->  ToolResult dict

All logic lives in work_wellness/services and work_wellness/core, which can
be tested without MCP. Logs go to stderr: stdout belongs to the protocol.
"""

from __future__ import annotations

import asyncio
import json
from typing import Annotated, Any, Callable

from pydantic import Field, ValidationError

try:  # mcp 1.x (as taught in class)
    from mcp.server.fastmcp import FastMCP
except ImportError:  # mcp 2.x renamed FastMCP to MCPServer; same decorators
    from mcp.server.mcpserver import MCPServer as FastMCP

from work_wellness.core.db import Database
from work_wellness.models.inputs import BreakIn, BreakKind, DayIn, FocusIn, MoodIn, PeriodIn
from work_wellness.models.result import ToolResult
from work_wellness.services.activity_service import ActivityService
from work_wellness.services.email_service import EmailService
from work_wellness.services.report_service import ReportService
from work_wellness.settings import build_settings
from work_wellness.utils import errors
from work_wellness.utils.logging_setup import setup_logging

log = setup_logging("work-wellness-server")
settings = build_settings()
db = Database(settings.db_path)
db.init()
activity = ActivityService(db, settings)
reports = ReportService(db, settings, EmailService(settings))

mcp = FastMCP(
    "work-wellness",
    instructions=(
        "Tracks the user's computer work rhythm on their own machine (apps used and activity "
        "counts only, never typed content) and helps them work healthily. Use these tools when "
        "the user asks how long they have been working, whether they need a break, how focused "
        "they were, or for a summary of their day. Results contain facts plus a tone_hint: write "
        "the answer yourself, warmly and specifically, praising real achievements. Reply in the "
        "user's language."
        + (" In Hebrew, address the user in the masculine form." if settings.user_gender == "male"
           else " In Hebrew, address the user in the feminine form.")
        + f" A work day starts at {settings.day_start_hour:02d}:00, so work after midnight belongs to "
        "the previous day."
    ),
)


async def _run(build: Callable[[], Any], call: Callable[[Any], ToolResult]) -> dict:
    """Validate input, run the (blocking, SQLite) service in a worker thread,
    and always return a ToolResult dict, never a raw exception."""
    try:
        params = build()
    except ValidationError as exc:
        return ToolResult.failure(errors.INVALID_INPUT, "Invalid arguments.",
                                  {"errors": json.loads(exc.json(include_url=False))}).model_dump()
    try:
        result = await asyncio.to_thread(call, params)
    except Exception as exc:  # last line of defence: keep the server alive
        log.exception("unexpected error")
        result = ToolResult.failure(errors.INTERNAL_ERROR, "Unexpected server error.",
                                    {"exception": f"{type(exc).__name__}: {exc}"})
    return result.model_dump()


# ------------------------------------------------------------------ tools


@mcp.tool(description="""
Return how long the user has been working continuously, without a break.

Use when:
- The user asks "how long have I been working?" or "when did I last take a break?".
- Before answering whether a break is needed (or call suggest_break directly).

Returns (ToolResult):
- ok=true: data.streak_minutes, data.on_break, data.break_minutes,
  data.session_started_at (HH:MM), data.minutes_until_stretch_break,
  data.tracker.running (false means data may be outdated; see warnings).
- ok=false: error.code no_data (tracker never ran) or db_read_failed, with error.hint.
""")
async def get_current_streak() -> dict:
    return await _run(lambda: None, lambda _: activity.current_streak())


@mcp.tool(description="""
Break down where the user's active time went: minutes per application and per kind of work
(code, browser, communication, meeting, documents, design, terminal, other).

Use when:
- The user asks "what did I work on?", "how much time in X?", "where did my day go?".

Inputs:
- hours: look-back window, 1-72 (default 8).
- top_n: maximum rows per list, 1-25 (default 10). data.truncated=true if more exist.

Returns (ToolResult): data.active_minutes, data.by_app[{app, category, minutes}],
data.by_category[{category, label_he, minutes}].
""")
async def get_activity_report(
    hours: Annotated[int, Field(ge=1, le=72, description="Look-back window in hours.")] = 8,
    top_n: Annotated[int, Field(ge=1, le=25, description="Maximum rows per list.")] = 10,
) -> dict:
    return await _run(lambda: PeriodIn(hours=hours, top_n=top_n), activity.activity_report)


@mcp.tool(description="""
Analyse focus quality: deep-work time, app switching, the current and longest focus block,
typing pace and gentle signs of fatigue (slower typing / more corrections than earlier today).

Use when:
- The user asks "how focused was I?", "am I distracted?", "am I getting tired?".

Inputs:
- hours: window to analyse, 1-24 (default 3).

Returns (ToolResult): data.focus_score (0-100), data.deep_work_minutes, data.switches_per_hour,
data.current_focus_block, data.longest_focus_block, data.pace, data.fatigue.
""")
async def get_focus_insights(
    hours: Annotated[int, Field(ge=1, le=24, description="Window to analyse in hours.")] = 3,
) -> dict:
    return await _run(lambda: FocusIn(hours=hours), activity.focus_insights)


@mcp.tool(description="""
Decide whether the user should take a break now, what kind and for how long, and what they
deserve praise for.

Use when:
- The user asks "should I take a break?", "what should I do now?", "do I deserve a break?".
- After get_current_streak shows a long streak.

Returns (ToolResult):
- data.break_level: none | defer (deep focus or meeting, do not interrupt) | eyes | stretch | walk | meal
- data.suggested_break_minutes, data.deserves_break, data.achievements (e.g. deep_focus),
  data.reasons, data.streak_minutes, data.current_focus_minutes
- data.tone_hint: how to phrase the answer. data.example_message_he: a sample Hebrew text.
Write the final message yourself: praise first when deserves_break is true, then the break.
""")
async def suggest_break() -> dict:
    return await _run(lambda: None, lambda _: activity.suggest_break())


@mcp.tool(description="""
Record that the user took (or is taking) a break. Breaks are also detected automatically after
5 idle minutes; use this when the user says they are taking or took one.

Inputs:
- kind: stretch | walk | meal | eyes | water | rest | other (default other).
- minutes: 1-180 (default 5).

Returns (ToolResult): data.logged, data.break_was_on_time, data.breaks_logged_today, data.tone_hint.
""")
async def log_break(
    kind: Annotated[BreakKind, Field(description="Kind of break.")] = "other",
    minutes: Annotated[int, Field(ge=1, le=180, description="Break length in minutes.")] = 5,
) -> dict:
    return await _run(lambda: BreakIn(kind=kind, minutes=minutes), activity.log_break)


@mcp.tool(description="""
Record how the user feels right now, on a 1-5 scale (1 = exhausted, 5 = excellent).
Used in the daily summary to connect mood with work rhythm.

Use when:
- The user tells you how they feel, or answers a check-in question. Ask for the score if unclear;
  do not guess it.

Inputs:
- score: 1-5 (required).
- note: optional short note, up to 200 characters.

Returns (ToolResult): data.logged, data.mood_average_today, data.entries_today.
""")
async def log_mood(
    score: Annotated[int, Field(ge=1, le=5, description="1 = exhausted, 5 = excellent.")],
    note: Annotated[str, Field(max_length=200, description="Optional short note.")] = "",
) -> dict:
    return await _run(lambda: MoodIn(score=score, note=note), activity.log_mood)


@mcp.tool(description="""
Summarise a whole work day: hours, active time, longest streak, breaks, focus blocks, top apps,
wellness score (0-100), achievements to praise and gentle tips.

Use when:
- The user asks "how was my day?", "summarise my work today/yesterday".

Inputs:
- date: YYYY-MM-DD within the last year; empty for the current work day (which starts at
  DAY_START_HOUR, so at 01:00 it is still yesterday).

Returns (ToolResult): data.wellness_score (null when data.short_day is true: too little work to
judge), data.active_minutes (time at work incl. short pauses; every streak and focus block is part
of it), data.input_minutes, data.longest_streak_minutes, data.focus_blocks and
data.longest_focus_minutes (only blocks of 25+ minutes), data.achievements[{code,label_he}],
data.tips[{code,label_he}], data.top_apps (max 5), data.tone_hint.
ok=false with no_data when nothing was recorded that day.
""")
async def get_daily_summary(
    date: Annotated[str, Field(description="YYYY-MM-DD, empty for today.", max_length=10)] = "",
) -> dict:
    return await _run(lambda: DayIn(date=date), reports.get_summary)


@mcp.tool(description="""
E-mail the daily summary to the address configured in REPORT_TO_EMAIL. The tracker also sends
it automatically once a day; use this only when the user explicitly asks to send it now.
A manual send does not cancel the automatic report: that one still goes out with the full day.

Inputs:
- date: YYYY-MM-DD within the last year; empty for today.

Returns (ToolResult): data.sent_to on success; error.code email_not_configured or
email_send_failed (see error.hint and error.details) on failure.
""")
async def send_daily_report(
    date: Annotated[str, Field(description="YYYY-MM-DD, empty for today.", max_length=10)] = "",
) -> dict:
    return await _run(lambda: DayIn(date=date), reports.send)


# ------------------------------------------------------------------ resource & prompt


@mcp.resource("wellness://settings")
def current_settings() -> str:
    """Thresholds in use (no secrets): when breaks are suggested and how activity is sampled."""
    keys = ("sample_interval_sec", "idle_gap_min", "stretch_after_min", "walk_after_min",
            "meal_after_min", "deep_focus_min", "notify_cooldown_min", "notify_max_per_streak",
            "day_start_hour", "report_mode", "report_hour", "min_report_active_min", "short_day_min",
            "user_gender")
    data = {k: getattr(settings, k) for k in keys}
    data["email_configured"] = settings.email_configured
    return json.dumps(data, ensure_ascii=False, indent=2)


@mcp.prompt()
def end_of_day_review() -> str:
    """A warm end-of-day review of the user's work rhythm."""
    return ("Call get_daily_summary for today. Write me a short, warm review in my language: start "
            "with what I did well (be specific, use the numbers), then the key numbers, then at most "
            "two practical tips for tomorrow. Finally ask how I feel from 1 to 5 and log it with log_mood.")


def main() -> None:
    log.info("starting on stdio, db=%s", settings.db_path)
    mcp.run()  # stdio by default


if __name__ == "__main__":
    main()
