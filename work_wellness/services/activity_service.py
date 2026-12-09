"""Business layer for the live tools: streak, usage, focus, break advice, logging.

Each public method returns a ToolResult and never raises: database errors
become db_read_failed / db_write_failed with a hint, so the model can explain
the problem instead of seeing a raw traceback. The clock is injected so tests
can freeze time.
"""

from __future__ import annotations

import datetime as dt
import logging
import sqlite3
import time
from typing import Callable

from ..core import insights as I
from ..core.categories import LABELS_HE
from ..core.db import Database, day_bounds, work_day_of
from ..core.messages import notification_text
from ..models.inputs import BreakIn, FocusIn, MoodIn, PeriodIn
from ..models.result import ToolResult
from ..settings import Settings
from ..utils import errors

log = logging.getLogger(__name__)

TRACKER_STALE_SEC = 120
STREAK_LOOKBACK_SEC = 14 * 3600  # long enough for any realistic work streak

TONE_HINTS = {
    "earned": "The user has honestly earned this break. Start by praising the specific achievement "
              "(use the numbers), then suggest the break warmly. Do not lecture.",
    "due": "A break is due. Suggest it kindly and concretely (what to do, for how long).",
    "defer": "Do not interrupt now (deep focus or a meeting). Say they are doing well and that "
             "a break will be suggested when the focus block or meeting ends.",
    "fine": "No break needed yet. Encourage the user briefly; mention when the next break is due.",
    "on_break": "The user is on a break right now. Acknowledge it positively.",
}


def _hhmm(ts: float | None) -> str | None:
    return dt.datetime.fromtimestamp(ts).strftime("%H:%M") if ts else None


class ActivityService:
    def __init__(self, db: Database, settings: Settings, clock: Callable[[], float] = time.time):
        self.db = db
        self.settings = settings
        self.th = I.Thresholds.from_settings(settings)
        self.clock = clock

    # ------------------------------------------------------------ helpers

    def _tracker_status(self, now: float) -> tuple[dict, list[str]]:
        last = self.db.last_sample_ts()
        if last is None:
            return {"running": False, "last_sample": None}, []
        age = round(now - last)
        running = age <= TRACKER_STALE_SEC
        warnings = [] if running else [
            f"No new activity recorded for {age // 60} minutes: the tracker may be stopped "
            "or the computer was idle/off. Data may be outdated."
        ]
        return {"running": running, "last_sample": _hhmm(last), "seconds_since_last_sample": age}, warnings

    def _no_data(self, hours: float | None = None) -> ToolResult:
        if self.db.last_sample_ts() is None:
            return ToolResult.failure(errors.NO_DATA, "No activity has been recorded yet.")
        return ToolResult.failure(errors.NO_DATA, f"No activity in the last {hours:g} hours.",
                                  hint="Ask for a longer window, or for get_daily_summary of an earlier date.")

    def _long_break(self, now: float) -> dict | None:
        """Data exists but nothing recent: the user is on a long break (or the day is over)."""
        last = self.db.last_sample_ts()
        if last is None:
            return None
        return {"last_activity_at": _hhmm(last), "break_minutes": round((now - last) / 60, 1)}

    def _today_bounds(self, now: float) -> tuple[float, float]:
        """Start and end of the current work day (see DAY_START_HOUR)."""
        h = self.settings.day_start_hour
        return day_bounds(work_day_of(now, h), h)

    def _guard(self, fn, write: bool = False) -> ToolResult:
        try:
            return fn()
        except sqlite3.Error as exc:
            log.exception("database error")
            code = errors.DB_WRITE_FAILED if write else errors.DB_READ_FAILED
            return ToolResult.failure(code, "Could not access the activity database.",
                                      {"exception": str(exc), "db_path": str(self.db.path)})

    # ------------------------------------------------------------ tools

    def current_streak(self) -> ToolResult:
        def run():
            now = self.clock()
            samples = self.db.samples_between(now - STREAK_LOOKBACK_SEC, now + 1)
            state = I.current_streak(samples, now, self.th)
            tracker, warnings = self._tracker_status(now)
            if state is None:
                away = self._long_break(now)
                if away is None:
                    return self._no_data()
                return ToolResult.success({"streak_minutes": 0.0, "on_break": True, **away,
                                           "session_started_at": None, "minutes_until_stretch_break": None,
                                           "tracker": tracker}, warnings)
            return ToolResult.success({
                "streak_minutes": state.streak_minutes,
                "on_break": state.on_break,
                "break_minutes": state.break_minutes,
                "session_started_at": _hhmm(state.session_start),
                "last_activity_at": _hhmm(state.last_activity),
                "minutes_until_stretch_break": max(0, round(self.th.stretch_min - state.streak_minutes))
                if not state.on_break else None,
                "tracker": tracker,
            }, warnings)
        return self._guard(run)

    def activity_report(self, params: PeriodIn) -> ToolResult:
        def run():
            now = self.clock()
            samples = self.db.samples_between(now - params.hours * 3600, now + 1)
            if not any(s.active for s in samples):
                return self._no_data(params.hours)
            # Ask for one extra row to know whether the list was cut.
            use = I.usage(samples, self.th, top_n=params.top_n + 1)
            app_cat = {s.app: s.category for s in samples}
            apps, cats = use.by_app[: params.top_n], use.by_category[: params.top_n]
            _, warnings = self._tracker_status(now)
            return ToolResult.success({
                "hours": params.hours,
                "active_minutes": use.active_minutes,
                "by_app": [{"app": a, "category": app_cat.get(a, "other"), "minutes": m} for a, m in apps],
                "by_category": [{"category": c, "label_he": LABELS_HE.get(c, c), "minutes": m} for c, m in cats],
                "truncated": len(use.by_app) > params.top_n,
            }, warnings)
        return self._guard(run)

    def focus_insights(self, params: FocusIn) -> ToolResult:
        def run():
            now = self.clock()
            samples = self.db.samples_between(now - params.hours * 3600, now + 1)
            if not any(s.active for s in samples):
                return self._no_data(params.hours)
            f = I.focus_report(samples, now, self.th)
            day_start, _ = self._today_bounds(now)
            tired = I.fatigue(self.db.samples_between(day_start, now + 1), now, self.th)
            block = lambda b: None if b is None else {  # noqa: E731
                "category": b.category, "label_he": LABELS_HE.get(b.category, b.category),
                "main_app": b.main_app, "minutes": round(b.minutes, 1),
                "started_at": _hhmm(b.start), "ended_at": _hhmm(b.end)}
            _, warnings = self._tracker_status(now)
            return ToolResult.success({
                "hours": params.hours,
                "focus_score": f.focus_score,
                "active_minutes": f.active_minutes,
                "deep_work_minutes": f.deep_work_minutes,
                "app_switches": f.app_switches,
                "switches_per_hour": f.switches_per_hour,
                "longest_focus_block": block(f.longest_block),
                "current_focus_block": block(f.current_block),
                "pace": {"keys_per_min": f.keys_per_min, "clicks_per_min": f.clicks_per_min,
                         "backspace_ratio": f.backspace_ratio},
                "fatigue": {"signs_of_fatigue": tired.tired, "reasons": list(tired.reasons),
                            "recent_keys_per_min": tired.recent_keys_per_min,
                            "usual_keys_per_min_today": tired.baseline_keys_per_min},
            }, warnings)
        return self._guard(run)

    def suggest_break(self) -> ToolResult:
        def run():
            now = self.clock()
            samples = self.db.samples_between(now - STREAK_LOOKBACK_SEC, now + 1)
            rec = I.recommend(samples, now, self.th)
            if rec is None:
                if self._long_break(now) is None:
                    return self._no_data()
                rec = I.Recommendation("none", 0, ("on_break",), (), False, 0.0, 0.0, None)
            if "on_break" in rec.reasons:
                tone = "on_break"
            elif rec.deserves_break:
                tone = "earned"
            elif rec.level == "defer":
                tone = "defer"
            elif rec.level == "none":
                tone = "fine"
            else:
                tone = "due"
            note = notification_text(rec, gender=self.settings.user_gender)
            _, warnings = self._tracker_status(now)
            return ToolResult.success({
                "break_level": rec.level,
                "suggested_break_minutes": rec.minutes,
                "deserves_break": rec.deserves_break,
                "reasons": list(rec.reasons),
                "achievements": list(rec.achievements),
                "streak_minutes": rec.streak_minutes,
                "current_focus_minutes": rec.focus_block_minutes,
                "current_focus_category": rec.focus_category,
                "tone_hint": TONE_HINTS[tone],
                "example_message_he": note[1] if note else None,
            }, warnings)
        return self._guard(run)

    def log_break(self, params: BreakIn) -> ToolResult:
        def run():
            now = self.clock()
            samples = self.db.samples_between(now - STREAK_LOOKBACK_SEC, now + 1)
            state = I.current_streak(samples, now, self.th)
            worked = state.streak_minutes if state and not state.on_break else 0.0
            self.db.add_break(params.kind, params.minutes, ts=now)
            start, end = self._today_bounds(now)
            today = len(self.db.breaks_between(start, end))
            on_time = 0 < worked <= self.th.stretch_min + 15
            return ToolResult.success({
                "logged": {"kind": params.kind, "minutes": params.minutes, "at": _hhmm(now)},
                "worked_minutes_before_break": worked,
                "break_was_on_time": on_time,
                "breaks_logged_today": today,
                "tone_hint": "Thank the user and praise the habit." + (
                    " The break came right on time: say so." if on_time else ""),
            })
        return self._guard(run, write=True)

    def log_mood(self, params: MoodIn) -> ToolResult:
        def run():
            now = self.clock()
            self.db.add_mood(params.score, params.note, ts=now)
            start, end = self._today_bounds(now)
            scores = [m.score for m in self.db.moods_between(start, end)]
            return ToolResult.success({
                "logged": {"score": params.score, "at": _hhmm(now)},
                "mood_average_today": round(sum(scores) / len(scores), 1),
                "entries_today": len(scores),
            })
        return self._guard(run, write=True)
