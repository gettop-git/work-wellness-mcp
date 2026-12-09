"""Daily summary: computed from the database, shown in chat or sent by e-mail.

Used by the MCP tools (get_daily_summary, send_daily_report) and by the
tracker's end-of-day job, so the e-mail and the chat always agree.
"""

from __future__ import annotations

import datetime as dt
import logging
import sqlite3
import time
from dataclasses import asdict
from typing import Callable

from ..core import insights as I
from ..core.categories import LABELS_HE
from ..core.db import Database, day_bounds, work_day_of
from ..core.messages import achievement_label, report_html, report_subject, report_text, tip_label
from ..models.inputs import DayIn
from ..models.result import ToolResult
from ..settings import Settings
from ..utils import errors
from .email_service import EmailService

log = logging.getLogger(__name__)

BEST_FOCUS_LOOKBACK_DAYS = 7


class ReportService:
    def __init__(self, db: Database, settings: Settings, email: EmailService,
                 clock: Callable[[], float] = time.time):
        self.db = db
        self.settings = settings
        self.email = email
        self.clock = clock
        self.th = I.Thresholds.from_settings(settings)

    def today(self) -> dt.date:
        """The current *work* day (at 01:00 this is still yesterday, see DAY_START_HOUR)."""
        return work_day_of(self.clock(), self.settings.day_start_hour)

    def _bounds(self, day: dt.date) -> tuple[float, float]:
        return day_bounds(day, self.settings.day_start_hour)

    def build(self, day: dt.date) -> I.DailySummary:
        start, end = self._bounds(day)
        samples = self.db.samples_between(start, end)
        previous_best = 0.0
        for back in range(1, BEST_FOCUS_LOOKBACK_DAYS + 1):
            p_start, p_end = self._bounds(day - dt.timedelta(days=back))
            blocks = I.focus_blocks(self.db.samples_between(p_start, p_end), self.th)
            previous_best = max([previous_best] + [b.minutes for b in blocks
                                                   if b.minutes >= I.MIN_FOCUS_BLOCK_MIN
                                                   and b.category not in I.NON_FOCUS_CATEGORIES])
        breaks = [b for b in self.db.breaks_between(start, end) if b.source == "manual"]
        moods = [m.score for m in self.db.moods_between(start, end)]
        return I.daily_summary(day, samples, len(breaks), moods, self.db.notifications_between(start, end),
                               self.th, previous_best_focus=round(previous_best, 1),
                               short_day_min=self.settings.short_day_min)

    def to_dict(self, summary: I.DailySummary) -> dict:
        g = self.settings.user_gender
        d = asdict(summary)
        d["top_apps"] = [{"app": a, "minutes": m} for a, m in summary.top_apps]
        d["categories"] = [{"category": c, "label_he": LABELS_HE.get(c, c), "minutes": m}
                           for c, m in summary.categories]
        d["achievements"] = [{"code": a, "label_he": achievement_label(a, g)} for a in summary.achievements]
        d["tips"] = [{"code": t, "label_he": tip_label(t, g)} for t in summary.tips]
        return d

    def get_summary(self, params: DayIn) -> ToolResult:
        day = params.resolved(self.today())
        try:
            summary = self.build(day)
        except sqlite3.Error as exc:
            return ToolResult.failure(errors.DB_READ_FAILED, "Could not read the activity database.",
                                      {"exception": str(exc)})
        if not summary.has_data:
            return ToolResult.failure(errors.NO_DATA, f"No activity recorded on {summary.date}.")
        data = self.to_dict(summary)
        data["work_day_starts_at"] = f"{self.settings.day_start_hour:02d}:00"
        data["is_today"] = day == self.today()
        if summary.short_day:
            data["tone_hint"] = ("A short day (or one that has just started): there is no score on purpose. "
                                 "Do not judge or praise; give the few numbers in one or two friendly sentences.")
        else:
            data["tone_hint"] = ("Open with the achievements and praise them specifically, then the numbers, "
                                 "then at most two gentle tips. Keep it warm and short. active_minutes is the "
                                 "time at work including short pauses; streaks and focus blocks are part of it.")
        return ToolResult.success(data)

    def send(self, params: DayIn, automatic: bool = False) -> ToolResult:
        """E-mail a day's summary.

        automatic=True is the tracker's daily job: it marks the day as done.
        A manual send (the MCP tool) is recorded as "manual" and does NOT stop
        the automatic report, which still goes out with the full day.
        """
        day = params.resolved(self.today())
        try:
            summary = self.build(day)
        except sqlite3.Error as exc:
            return ToolResult.failure(errors.DB_READ_FAILED, "Could not read the activity database.",
                                      {"exception": str(exc)})
        if not summary.has_data:
            return ToolResult.failure(errors.NO_DATA, f"No activity recorded on {summary.date}; nothing to send.")
        name, gender = self.settings.user_name, self.settings.user_gender
        result = self.email.send(report_subject(summary), report_text(summary, name, gender),
                                 report_html(summary, name, gender))
        if result.ok:
            try:
                if automatic or not self.db.report_done(day):
                    self.db.mark_report(day, "sent" if automatic else "manual")
            except sqlite3.Error:
                log.exception("could not record the report")
            result.data["wellness_score"] = summary.wellness_score
            result.data["short_day"] = summary.short_day
        return result
