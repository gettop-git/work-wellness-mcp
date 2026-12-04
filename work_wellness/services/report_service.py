"""Daily summary: computed from the database, shown in chat or sent by e-mail.

Used by the MCP tools (get_daily_summary, send_daily_report) and by the
tracker's end-of-day job, so the e-mail and the chat always agree.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import logging
from dataclasses import asdict

from ..core import insights as I
from ..core.categories import LABELS_HE
from ..core.db import Database, day_bounds
from ..core.messages import ACHIEVEMENT_LABELS, TIP_LABELS, report_html, report_subject, report_text
from ..models.inputs import DayIn
from ..models.result import ToolResult
from ..settings import Settings
from ..utils import errors
from .email_service import EmailService

log = logging.getLogger(__name__)

BEST_FOCUS_LOOKBACK_DAYS = 7


class ReportService:
    def __init__(self, db: Database, settings: Settings, email: EmailService):
        self.db = db
        self.settings = settings
        self.email = email
        self.th = I.Thresholds.from_settings(settings)

    def build(self, day: dt.date) -> I.DailySummary:
        start, end = day_bounds(day)
        samples = self.db.samples_between(start, end)
        previous_best = 0.0
        for back in range(1, BEST_FOCUS_LOOKBACK_DAYS + 1):
            p_start, p_end = day_bounds(day - dt.timedelta(days=back))
            blocks = I.focus_blocks(self.db.samples_between(p_start, p_end), self.th)
            previous_best = max([previous_best] + [b.minutes for b in blocks
                                                   if b.category not in I.NON_FOCUS_CATEGORIES])
        breaks = [b for b in self.db.breaks_between(start, end) if b.source == "manual"]
        moods = [m.score for m in self.db.moods_between(start, end)]
        return I.daily_summary(day, samples, len(breaks), moods, self.db.notifications_between(start, end),
                               self.th, previous_best_focus=round(previous_best, 1))

    @staticmethod
    def to_dict(summary: I.DailySummary) -> dict:
        d = asdict(summary)
        d["top_apps"] = [{"app": a, "minutes": m} for a, m in summary.top_apps]
        d["categories"] = [{"category": c, "label_he": LABELS_HE.get(c, c), "minutes": m}
                           for c, m in summary.categories]
        d["achievements"] = [{"code": a, "label_he": ACHIEVEMENT_LABELS.get(a, a)} for a in summary.achievements]
        d["tips"] = [{"code": t, "label_he": TIP_LABELS.get(t, t)} for t in summary.tips]
        return d

    def get_summary(self, params: DayIn) -> ToolResult:
        try:
            summary = self.build(params.resolved())
        except sqlite3.Error as exc:
            return ToolResult.failure(errors.DB_READ_FAILED, "Could not read the activity database.",
                                      {"exception": str(exc)})
        if not summary.has_data:
            return ToolResult.failure(errors.NO_DATA, f"No activity recorded on {summary.date}.")
        data = self.to_dict(summary)
        data["tone_hint"] = ("Open with the achievements and praise them specifically, then the numbers, "
                             "then at most two gentle tips. Keep it warm and short.")
        return ToolResult.success(data)

    def send(self, params: DayIn) -> ToolResult:
        day = params.resolved()
        try:
            summary = self.build(day)
        except sqlite3.Error as exc:
            return ToolResult.failure(errors.DB_READ_FAILED, "Could not read the activity database.",
                                      {"exception": str(exc)})
        if not summary.has_data:
            return ToolResult.failure(errors.NO_DATA, f"No activity recorded on {summary.date}; nothing to send.")
        name = self.settings.user_name
        result = self.email.send(report_subject(summary), report_text(summary, name), report_html(summary, name))
        if result.ok:
            try:
                self.db.mark_report(day, "sent")
            except sqlite3.Error:
                log.exception("could not mark report as sent")
            result.data["wellness_score"] = summary.wellness_score
        return result
