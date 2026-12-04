# work-wellness-mcp

A local MCP server that knows how you have been working, and helps Claude tell you when you have **honestly earned a break**.

A small background tracker records *how much* you work (foreground app, keystroke/click counts, never what you type). The MCP server turns that into facts Claude can use: how long you have been working continuously, how focused you were, whether a break is due, and what deserves praise. The tracker also pops up break reminders and e-mails a daily summary every evening.

> "You've been coding for 1 h 02 min with almost no distractions, impressive focus. You've earned a 5-minute break: stand up, stretch your neck and shoulders."

---

## Architecture

```
            your computer (Windows)
 ┌───────────────────────────────────────────────────────────────┐
 │                                                               │
 │  tracker (always on)          SQLite             MCP server    │
 │  python -m tracker  ──writes──▶ activity.db ◀──reads── main.py │◀──stdio──▶ Claude (Host)
 │      │                            ▲                            │
 │      │ pop-up + daily e-mail      │ both use the same          │
 │      ▼                            │ insight engine (core/)     │
 │  Windows notification / SMTP      │                            │
 └───────────────────────────────────────────────────────────────┘
```

| | Tracker | MCP server |
|---|---|---|
| Runs | all day, started with Windows | only while the Host (Claude) runs it |
| Initiates? | yes: notifications, daily e-mail | no: answers requests only |
| Talks to you | fixed, varied templates | through Claude, in its own words |

**Why two processes?** An MCP server is passive: it only answers `tools/call` requests from the Host and lives only while the Host is open. Anything that must happen *on its own* (a reminder after 50 minutes, the 18:00 e-mail) must come from an always-on process. The SQLite file is the meeting point: the tracker writes, the server reads (WAL mode lets both work at the same time).

**Code computes, the model phrases.** Tools return structured facts (`streak_minutes`, `achievements`, `deserves_break`, …) plus a `tone_hint`. Claude writes the personal, warm message. The tracker's pop-ups use templates, because no model is involved there.

### Layers

```
main.py                       MCP layer: tool definitions + descriptions, input validation, asyncio.to_thread
work_wellness/
  services/                   business layer: returns ToolResult, never raises
    activity_service.py         streak, usage, focus, break advice, logging
    report_service.py           daily summary (chat + e-mail)
    email_service.py            SMTP (injectable for tests)
  core/                       pure logic, no MCP
    insights.py                 sessions, focus blocks, fatigue, recommendation rules, daily summary
    messages.py                 Hebrew notification and e-mail texts
    db.py                       SQLite schema and queries
    categories.py               process name → kind of work
    demo_data.py                realistic synthetic activity
  models/
    result.py                   ToolResult / ErrorInfo: one shape for every tool
    inputs.py                   Pydantic input models (ranges, dates)
  settings.py                 configuration from .env
  utils/errors.py             stable error codes + hints
tracker/
  tracker.py                  the loop: sample, flush, notify, report, purge
  collectors.py               WindowsCollector (Win32 + pynput) behind a Collector interface
  notifier.py                 Windows toast via plyer, safe fallback
scripts/seed_demo_data.py     try everything without the tracker
tests/                        40 tests, including a real stdio end-to-end test
```

---

## Tools

| Tool | Inputs | What it answers |
|---|---|---|
| `get_current_streak` | none | How long have I been working without a break? |
| `get_activity_report` | `hours` 1-72, `top_n` 1-25 | Where did my time go (per app / kind of work)? |
| `get_focus_insights` | `hours` 1-24 | How focused was I? Am I getting tired? |
| `suggest_break` | none | Do I need (or deserve) a break, what kind, for how long? |
| `log_break` | `kind`, `minutes` 1-180 | Record a break (also detected automatically after 5 idle minutes) |
| `log_mood` | `score` 1-5, `note` | Record how I feel |
| `get_daily_summary` | `date` (YYYY-MM-DD, empty = today) | How was my day? Score, achievements, tips |
| `send_daily_report` | `date` | E-mail the summary now |

Also exposed: the resource `wellness://settings` (current thresholds, no secrets) and the prompt `end_of_day_review`.

Every tool returns the same shape:

```json
{ "ok": true,  "data": { "...": "..." }, "error": null, "warnings": [] }
{ "ok": false, "data": null, "error": { "code": "no_data", "message": "...", "hint": "Start the tracker ..." } }
```

Error codes: `invalid_input`, `no_data`, `db_read_failed`, `db_write_failed`, `email_not_configured`, `email_send_failed`, `internal_error`.

### What the tracker notices

- **Continuous work and breaks.** More than 5 idle minutes, or 2+ minutes with the screen locked, is a break.
- **Kinds of work.** Code, terminal, browser, communication, meetings, documents, design.
- **Focus blocks.** Long stretches of one kind of work. A quick glance at the browser (under 90 seconds) does not break them. Meetings never count as focus.
- **Context switching.** App switches per hour.
- **Gentle fatigue signs.** Typing 35% slower than earlier today, or noticeably more corrections (Backspace/Delete counts).
- **Break rules.** Stretch after 50 min, walk after 2 h, meal after 3 h. Stretches are *deferred* while a focus block is building (25-60 min) and during meetings. Once focus reaches 60 min, the reminder becomes **praise + an earned break**.
- **Daily achievements.** Deep focus, personal best (vs. the last 7 days), healthy rhythm with no marathons, logged breaks, great day.

### Privacy

Only counts and the foreground process name are stored: never keys typed, window titles, URLs or screenshots. Apps listed in `IGNORED_APPS` are stored as `private`. Data stays on your computer in `data/activity.db` and is deleted after `RETENTION_DAYS` (60).

---

## Installation (Windows)

Requires Python 3.10+.

```powershell
cd C:\work-wellness-mcp
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -r requirements-tracker.txt
copy .env.example .env
notepad .env
```

In `.env`, fill in the e-mail settings (optional; everything else works without them). For Gmail, create an **App Password** (Google account → Security → 2-Step Verification → App passwords). Do not use your normal password.

### Run the tracker

```powershell
python -m tracker          # first time: with a console, to see any errors (Ctrl+C to stop)
pythonw -m tracker         # normal use: in the background, no window
```

Logs: `data\tracker.log`. To start it with Windows, press `Win+R`, type `shell:startup` and create a shortcut with:

- Target: `C:\work-wellness-mcp\.venv\Scripts\pythonw.exe -m tracker`
- Start in: `C:\work-wellness-mcp`

### Try it without waiting for real data

```powershell
python scripts\seed_demo_data.py --reset --days 3
```

This creates two full past days plus a "live" day that ends right now, an hour into a deep-focus coding block. `suggest_break` will praise it and offer an earned break.

---

## Connecting to a Host

The server is the same for every Host. Only the Host's config changes. Use the **full path to the venv's Python**, so the installed packages are found.

### Claude Desktop

`%APPDATA%\Claude\claude_desktop_config.json` (or Settings → Developer → Edit Config):

```json
{
  "mcpServers": {
    "work-wellness": {
      "command": "C:\\work-wellness-mcp\\.venv\\Scripts\\python.exe",
      "args": ["C:\\work-wellness-mcp\\main.py"]
    }
  }
}
```

Quit Claude Desktop completely (including from the tray) and reopen it. Server logs: `%APPDATA%\Claude\logs\mcp-server-work-wellness.log`.

### Claude Code

```powershell
claude mcp add work-wellness -- C:\work-wellness-mcp\.venv\Scripts\python.exe C:\work-wellness-mcp\main.py
claude mcp list
```

Inside a session, `/mcp` shows the server and its tools.

### Cursor

`.cursor/mcp.json` (project) or `~/.cursor/mcp.json` (global), with the same `mcpServers` block as Claude Desktop.

### Things to ask

- "How long have I been working without a break?"
- "Do I deserve a break?"
- "How focused was I in the last 3 hours?"
- "I took a 10-minute walk." (logs the break)
- "How was my day?" / "Send me today's summary by e-mail."

---

## Testing

### MCP Inspector (no AI needed)

```powershell
npx @modelcontextprotocol/inspector C:\work-wellness-mcp\.venv\Scripts\python.exe C:\work-wellness-mcp\main.py
```

Then **Connect → Tools → List Tools**, pick a tool, fill in the arguments, **Run Tool**. Try an invalid value (e.g. `hours: 500`) to see the validation.

### Automated tests

```powershell
pip install -r requirements-dev.txt
python -m pytest
```

40 tests: insight rules on synthetic data, services (including DB and SMTP failures), the tracker loop with a fake collector and clock, a **real stdio end-to-end test** that starts `main.py` like a Host does, and a guard that fails if anyone adds `print()` (it would corrupt the stdio protocol).

---

## Design decisions

- **Thin MCP layer.** `main.py` only validates, dispatches and serializes. All logic is testable without MCP.
- **Validation in two places.** `Annotated[int, Field(ge=1, le=72)]` in the tool signature puts the limits into the `inputSchema`, so the model knows them before calling. The Pydantic models in `models/inputs.py` validate again for callers that are not MCP (tracker, tests) and for business rules (a date cannot be in the future).
- **Structured errors instead of exceptions.** A stable `code`, a `message` and a `hint` let the model explain the problem or fix its call. A last-resort handler turns any unexpected exception into `internal_error`, so the server never crashes.
- **Bounded output.** Lists are capped (`top_n`, top 5 apps in summaries) so results do not flood the model's context.
- **No stdout.** Logs go to stderr (and to a file for the tracker). A test enforces it.
- **Blocking work off the event loop.** SQLite and SMTP run in `asyncio.to_thread`.
- **Injected dependencies** (clock, SMTP class, collector, notifier) make every component testable.
- **mcp 1.x and 2.x.** The class taught as `FastMCP` was renamed `MCPServer` in mcp 2.x. `main.py` imports whichever exists.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `no_data` | The tracker is not running, or has not collected anything yet. Check `data\tracker.log`, or run the demo seeder. |
| `warnings` says data is outdated | The tracker stopped. Look for `pythonw.exe` in Task Manager. |
| Tracker and server see different data | Both read `DB_PATH` from the same `.env`. Do not set a different `DB_PATH` for only one of them. |
| `email_send_failed` | Wrong App Password or port. `error.details` holds the SMTP message. |
| Server missing in Claude | Invalid JSON (trailing comma), wrong path, or packages installed outside the venv. Run `.venv\Scripts\python.exe main.py`: it should start silently and wait. Press Ctrl+C. |
| UWP apps show as `applicationframehost` | A Windows limitation for some Store apps. Add it to `IGNORED_APPS` if needed. |
