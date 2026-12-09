"""SQLite storage shared by the tracker (writer) and the MCP server (reader).

Why SQLite: the two processes never talk to each other directly. The tracker
runs all day, the server only while Claude is open. The database is their
meeting point, and keeps history across restarts. It ships with Python.

WAL mode lets the server read while the tracker writes, without locking.
Only counts are stored, never what was typed or shown on screen.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS activity (
    ts          REAL    NOT NULL,           -- unix time at the end of the sample
    app         TEXT    NOT NULL,           -- normalized process name
    category    TEXT    NOT NULL,
    keys        INTEGER NOT NULL DEFAULT 0, -- key presses (count only)
    backspaces  INTEGER NOT NULL DEFAULT 0, -- Backspace/Delete presses (count only)
    clicks      INTEGER NOT NULL DEFAULT 0,
    scrolls     INTEGER NOT NULL DEFAULT 0,
    moves       INTEGER NOT NULL DEFAULT 0, -- mouse move events
    locked      INTEGER NOT NULL DEFAULT 0  -- 1 when the screen is locked
);
CREATE INDEX IF NOT EXISTS idx_activity_ts ON activity(ts);

CREATE TABLE IF NOT EXISTS breaks (
    ts      REAL    NOT NULL,
    kind    TEXT    NOT NULL,
    minutes INTEGER NOT NULL,
    source  TEXT    NOT NULL DEFAULT 'manual'
);
CREATE INDEX IF NOT EXISTS idx_breaks_ts ON breaks(ts);

CREATE TABLE IF NOT EXISTS moods (
    ts    REAL    NOT NULL,
    score INTEGER NOT NULL,
    note  TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS notifications (
    ts      REAL NOT NULL,
    kind    TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notifications_ts ON notifications(ts);

CREATE TABLE IF NOT EXISTS report_log (
    day     TEXT PRIMARY KEY,               -- YYYY-MM-DD
    sent_ts REAL NOT NULL,
    status  TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Sample:
    ts: float
    app: str
    category: str
    keys: int = 0
    backspaces: int = 0
    clicks: int = 0
    scrolls: int = 0
    moves: int = 0
    locked: bool = False

    @property
    def active(self) -> bool:
        return not self.locked and (self.keys + self.clicks + self.scrolls + self.moves) > 0


@dataclass(frozen=True)
class BreakRecord:
    ts: float
    kind: str
    minutes: int
    source: str


@dataclass(frozen=True)
class MoodRecord:
    ts: float
    score: int
    note: str


def day_bounds(day: dt.date, start_hour: int = 0) -> tuple[float, float]:
    """Local-time start and end of a *work day* as unix timestamps.

    A work day runs from start_hour to start_hour the next morning, so with
    start_hour=4 a session at 01:30 belongs to the previous day.
    """
    start = dt.datetime.combine(day, dt.time(start_hour)).timestamp()
    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(start_hour)).timestamp()
    return start, end


def work_day_of(ts: float, start_hour: int = 0) -> dt.date:
    """The work day a moment belongs to (see day_bounds)."""
    return (dt.datetime.fromtimestamp(ts) - dt.timedelta(hours=start_hour)).date()


# report_log.status values that mean "this day is settled, do not send automatically again".
# "manual" (sent on request during the day) is deliberately not one of them.
REPORT_DONE_STATUSES = ("sent", "no_data", "too_short", "skipped")


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.path, timeout=10)
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA busy_timeout=10000")
            yield con
            con.commit()
        finally:
            con.close()

    def init(self) -> None:
        with self.connect() as con:
            con.executescript(SCHEMA)

    # ------------------------------------------------------------ writes

    def insert_samples(self, samples: list[Sample]) -> None:
        with self.connect() as con:
            con.executemany(
                "INSERT INTO activity (ts, app, category, keys, backspaces, clicks, scrolls, moves, locked) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                [(s.ts, s.app, s.category, s.keys, s.backspaces, s.clicks, s.scrolls, s.moves,
                  int(s.locked)) for s in samples],
            )

    def add_break(self, kind: str, minutes: int, source: str = "manual", ts: float | None = None) -> None:
        with self.connect() as con:
            con.execute("INSERT INTO breaks (ts, kind, minutes, source) VALUES (?,?,?,?)",
                        (ts or time.time(), kind, minutes, source))

    def add_mood(self, score: int, note: str = "", ts: float | None = None) -> None:
        with self.connect() as con:
            con.execute("INSERT INTO moods (ts, score, note) VALUES (?,?,?)", (ts or time.time(), score, note))

    def add_notification(self, kind: str, message: str, ts: float | None = None) -> None:
        with self.connect() as con:
            con.execute("INSERT INTO notifications (ts, kind, message) VALUES (?,?,?)",
                        (ts or time.time(), kind, message))

    def mark_report(self, day: dt.date, status: str, ts: float | None = None) -> None:
        with self.connect() as con:
            con.execute("INSERT OR REPLACE INTO report_log (day, sent_ts, status) VALUES (?,?,?)",
                        (day.isoformat(), ts or time.time(), status))

    def purge_older_than(self, days: int, now: float | None = None) -> int:
        cutoff = (now or time.time()) - days * 86400
        with self.connect() as con:
            removed = con.execute("DELETE FROM activity WHERE ts < ?", (cutoff,)).rowcount
            for table in ("breaks", "moods", "notifications"):
                con.execute(f"DELETE FROM {table} WHERE ts < ?", (cutoff,))
        return removed

    # ------------------------------------------------------------ reads

    def samples_between(self, start: float, end: float) -> list[Sample]:
        with self.connect() as con:
            rows = con.execute(
                "SELECT ts, app, category, keys, backspaces, clicks, scrolls, moves, locked "
                "FROM activity WHERE ts >= ? AND ts < ? ORDER BY ts",
                (start, end),
            ).fetchall()
        return [Sample(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], bool(r[8])) for r in rows]

    def breaks_between(self, start: float, end: float) -> list[BreakRecord]:
        with self.connect() as con:
            rows = con.execute("SELECT ts, kind, minutes, source FROM breaks WHERE ts >= ? AND ts < ? ORDER BY ts",
                               (start, end)).fetchall()
        return [BreakRecord(*r) for r in rows]

    def moods_between(self, start: float, end: float) -> list[MoodRecord]:
        with self.connect() as con:
            rows = con.execute("SELECT ts, score, note FROM moods WHERE ts >= ? AND ts < ? ORDER BY ts",
                               (start, end)).fetchall()
        return [MoodRecord(*r) for r in rows]

    def last_notification_ts(self) -> float | None:
        with self.connect() as con:
            row = con.execute("SELECT MAX(ts) FROM notifications").fetchone()
        return row[0] if row and row[0] is not None else None

    def notifications_between(self, start: float, end: float) -> int:
        with self.connect() as con:
            return con.execute("SELECT COUNT(*) FROM notifications WHERE ts >= ? AND ts < ?",
                               (start, end)).fetchone()[0]

    def last_sample_ts(self) -> float | None:
        with self.connect() as con:
            row = con.execute("SELECT MAX(ts) FROM activity").fetchone()
        return row[0] if row and row[0] is not None else None

    def report_status(self, day: dt.date) -> str | None:
        with self.connect() as con:
            row = con.execute("SELECT status FROM report_log WHERE day = ?", (day.isoformat(),)).fetchone()
        return row[0] if row else None

    def report_done(self, day: dt.date) -> bool:
        """True once the automatic report was sent, or the day was found to have nothing to send.

        A manual send ("manual") does not count: the full automatic report still goes out.
        """
        return self.report_status(day) in REPORT_DONE_STATUSES
