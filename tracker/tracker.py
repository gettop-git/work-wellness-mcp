"""The background tracker.

Runs all day (start it with pythonw so there is no console window):
- every SAMPLE_INTERVAL_SEC: read the collector and buffer one sample;
- every 30 seconds: write the buffer to SQLite (fewer disk writes);
- every minute: decide on a break notification, and on the daily e-mail;
- once a day: delete data older than RETENTION_DAYS.

Why the notifications and e-mail live here and not in the MCP server: an MCP
server only answers requests and runs only while the Host is open. Anything
that must happen on its own has to come from this always-on process.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import random
import sqlite3
import sys
import time
from pathlib import Path
from typing import Callable

if __package__ in (None, ""):  # allow "python tracker/tracker.py" as well as "python -m tracker"
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from work_wellness.core import insights as I
from work_wellness.core.categories import categorize, normalize_app
from work_wellness.core.db import Database, Sample
from work_wellness.core.messages import notification_text
from work_wellness.models.inputs import DayIn
from work_wellness.services.email_service import EmailService
from work_wellness.services.report_service import ReportService
from work_wellness.settings import Settings, build_settings
from work_wellness.utils.logging_setup import setup_logging

log = logging.getLogger("tracker")

FLUSH_EVERY_SEC = 30
CHECK_EVERY_SEC = 60
REPORT_RETRY_SEC = 30 * 60
LOOKBACK_SEC = 14 * 3600


class Tracker:
    def __init__(self, settings: Settings, db: Database, collector, notifier, reports: ReportService,
                 clock: Callable[[], float] = time.time, rng: random.Random | None = None):
        self.settings = settings
        self.db = db
        self.collector = collector
        self.notifier = notifier
        self.reports = reports
        self.clock = clock
        self.rng = rng or random.Random()
        self.th = I.Thresholds.from_settings(settings)
        self.ignored = {normalize_app(a) for a in settings.ignored_apps}
        self._buffer: list[Sample] = []
        self._last_flush = self._last_check = self._last_purge_day = None
        self._last_report_attempt: float = 0.0

    # ------------------------------------------------------------ sampling

    def sample(self) -> Sample:
        r = self.collector.read()
        app = normalize_app(r.app)
        if app in self.ignored:
            app, category = "private", "other"  # activity still counts, the app name is hidden
        else:
            category = categorize(app)
        s = Sample(self.clock(), app, category, r.keys, r.backspaces, r.clicks, r.scrolls, r.moves, r.locked)
        self._buffer.append(s)
        return s

    def flush(self) -> None:
        if not self._buffer:
            return
        try:
            self.db.insert_samples(self._buffer)
            self._buffer.clear()
        except sqlite3.Error:
            log.exception("could not write samples; will retry")  # keep the buffer
        self._last_flush = self.clock()

    # ------------------------------------------------------------ periodic checks

    def check_break(self, now: float) -> tuple[str, str] | None:
        """Show a break notification when one is due and the cooldown has passed."""
        if not self.settings.notifications_enabled:
            return None
        last = self.db.last_notification_ts()
        if last is not None and now - last < self.settings.notify_cooldown_min * 60:
            return None
        rec = I.recommend(self.db.samples_between(now - LOOKBACK_SEC, now + 1), now, self.th)
        if rec is None:
            return None
        text = notification_text(rec, self.rng)
        if text is None:
            return None
        self.notifier.notify(*text)
        self.db.add_notification(rec.level, text[1], ts=now)
        return text

    def check_report(self, now: float) -> bool:
        """Send the daily e-mail once a day after REPORT_HOUR.

        Also catches up on yesterday if the computer was off at report time.
        Failed attempts are retried every 30 minutes, not every minute.
        """
        if not self.settings.email_configured or now - self._last_report_attempt < REPORT_RETRY_SEC:
            return False
        today = dt.date.fromtimestamp(now)
        yesterday = today - dt.timedelta(days=1)
        due = []
        if not self.db.report_done(yesterday):
            if self.reports.build(yesterday).has_data:
                due.append(yesterday)
            else:
                self.db.mark_report(yesterday, "no_data")  # don't rebuild it every minute
        if dt.datetime.fromtimestamp(now).hour >= self.settings.report_hour and not self.db.report_done(today):
            due.append(today)
        sent_any = False
        for day in due:
            self._last_report_attempt = now
            result = self.reports.send(DayIn(date=day))
            if result.ok:
                sent_any = True
                log.info("daily report for %s sent", day)
            elif result.error and result.error.code == "no_data":
                if day < today:  # today may still get data (evening work): retry later
                    self.db.mark_report(day, "no_data")
            else:
                log.warning("daily report for %s failed: %s", day, result.error)
        return sent_any

    def maintenance(self, now: float) -> None:
        today = dt.date.fromtimestamp(now)
        if self._last_purge_day != today:
            removed = self.db.purge_older_than(self.settings.retention_days, now)
            if removed:
                log.info("purged %d old samples", removed)
            self._last_purge_day = today

    def step(self) -> None:
        """One loop iteration (called every sample interval)."""
        self.sample()
        now = self.clock()
        if self._last_flush is None or now - self._last_flush >= FLUSH_EVERY_SEC:
            self.flush()
        if self._last_check is None or now - self._last_check >= CHECK_EVERY_SEC:
            self._last_check = now
            self.flush()  # decisions must see the newest samples
            for job in (self.check_break, self.check_report, self.maintenance):
                try:
                    job(now)
                except Exception:
                    log.exception("%s failed", job.__name__)

    def run(self) -> None:
        self.db.init()
        self.collector.start()
        log.info("tracker started (db=%s)", self.db.path)
        try:
            while True:
                started = time.monotonic()
                self.step()
                time.sleep(max(0.0, self.settings.sample_interval_sec - (time.monotonic() - started)))
        except KeyboardInterrupt:
            log.info("stopping")
        finally:
            self.flush()
            self.collector.stop()


# ---------------------------------------------------------------- single instance


def acquire_lock(path: Path) -> bool:
    """Allow only one tracker at a time (two would double-count everything)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            pid = int(path.read_text().strip())
            import psutil

            if psutil.pid_exists(pid) and pid != os.getpid():
                return False
        except (ValueError, ImportError, OSError):
            pass
    path.write_text(str(os.getpid()))
    return True


def main() -> None:
    settings = build_settings()
    setup_logging("tracker", log_file=settings.db_path.parent / "tracker.log")
    if sys.platform != "win32":
        log.error("the activity collector currently supports Windows only. "
                  "Use scripts/seed_demo_data.py to try the MCP server on this OS.")
        sys.exit(2)
    lock = settings.db_path.parent / "tracker.lock"
    if not acquire_lock(lock):
        log.error("another tracker is already running (see %s)", lock)
        sys.exit(1)

    from tracker.collectors import WindowsCollector
    from tracker.notifier import Notifier

    db = Database(settings.db_path)
    reports = ReportService(db, settings, EmailService(settings))
    try:
        Tracker(settings, db, WindowsCollector(), Notifier(), reports).run()
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
