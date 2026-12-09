"""Services return ToolResult and never raise, including on DB problems."""

from __future__ import annotations

import datetime as dt
import smtplib

from work_wellness.core.db import Database
from work_wellness.models.inputs import BreakIn, DayIn, FocusIn, MoodIn, PeriodIn
from work_wellness.services.activity_service import ActivityService
from work_wellness.services.email_service import EmailService
from work_wellness.services.report_service import ReportService

from .conftest import DAY, T0, Clock, end_of, work


def service(db, settings, now):
    return ActivityService(db, settings, clock=Clock(now))


def test_no_data_has_code_and_hint(db, settings):
    res = service(db, settings, T0).current_streak()
    assert not res.ok and res.error.code == "no_data" and "tracker" in res.error.hint


def test_streak_while_working(db, settings):
    s = work(T0, 40)
    db.insert_samples(s)
    res = service(db, settings, end_of(s)).current_streak()
    assert res.ok and round(res.data["streak_minutes"]) == 40
    assert res.data["minutes_until_stretch_break"] == 10 and res.data["tracker"]["running"]


def test_long_break_is_reported_as_break_not_as_missing_data(db, settings):
    s = work(T0, 40)
    db.insert_samples(s)
    res = service(db, settings, end_of(s) + 20 * 3600).current_streak()
    assert res.ok and res.data["on_break"] and res.warnings  # tracker looks stale


def test_activity_report_limits_rows(db, settings):
    s = []
    for i, app in enumerate(("code.exe", "chrome.exe", "outlook.exe", "winword.exe")):
        s += work(T0 + i * 10 * 60, 10, app=app)
    db.insert_samples(s)
    res = service(db, settings, end_of(s)).activity_report(PeriodIn(hours=2, top_n=2))
    assert res.ok and len(res.data["by_app"]) == 2 and res.data["truncated"]


def test_focus_insights(db, settings):
    s = work(T0, 70)
    db.insert_samples(s)
    res = service(db, settings, end_of(s)).focus_insights(FocusIn(hours=2))
    assert res.ok and res.data["current_focus_block"]["category"] == "code"
    assert res.data["focus_score"] >= 70


def test_suggest_break_returns_facts_and_tone(db, settings):
    s = work(T0, 65)
    db.insert_samples(s)
    res = service(db, settings, end_of(s)).suggest_break()
    assert res.ok and res.data["deserves_break"] and "praising" in res.data["tone_hint"]
    assert res.data["example_message_he"]


def test_log_break_on_time_and_mood_average(db, settings):
    s = work(T0, 52)
    db.insert_samples(s)
    svc = service(db, settings, end_of(s))
    res = svc.log_break(BreakIn(kind="stretch", minutes=5))
    assert res.ok and res.data["break_was_on_time"] and res.data["breaks_logged_today"] == 1
    svc.log_mood(MoodIn(score=4))
    assert svc.log_mood(MoodIn(score=2, note="tired")).data["mood_average_today"] == 3.0


def test_database_errors_become_tool_errors(tmp_path, settings):
    broken = Database(tmp_path)  # a directory, not a file
    res = ActivityService(broken, settings, clock=Clock(T0)).current_streak()
    assert not res.ok and res.error.code == "db_read_failed" and res.error.details["db_path"]


# ---------------------------------------------------------------- e-mail & report


class FakeSMTP:
    sent: list = []
    fail = False

    def __init__(self, host, port, timeout=None, context=None):
        self.host = host

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        if FakeSMTP.fail:
            raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


def make_reports(db, settings):
    FakeSMTP.sent, FakeSMTP.fail = [], False
    return ReportService(db, settings, EmailService(settings, smtp_factory=FakeSMTP))


def test_report_not_configured(db, settings):
    db.insert_samples(work(T0, 30))
    res = make_reports(db, settings).send(DayIn(date=DAY))
    assert not res.ok and res.error.code == "email_not_configured"


def test_report_sent_and_marked(db, mail_settings):
    db.insert_samples(work(T0, 65) + work(T0 + 75 * 60, 30))
    reports = make_reports(db, mail_settings)
    res = reports.send(DayIn(date=DAY), automatic=True)
    assert res.ok and len(FakeSMTP.sent) == 1 and db.report_done(DAY)
    msg = FakeSMTP.sent[0]
    assert "ציון" in msg["Subject"]
    html = msg.get_body(preferencelist=("html",)).get_content()
    assert "dir='rtl'" in html and "סשן ריכוז עמוק" in html


def test_report_smtp_failure_is_explained_without_secrets(db, mail_settings):
    db.insert_samples(work(T0, 30))
    reports = make_reports(db, mail_settings)
    FakeSMTP.fail = True
    res = reports.send(DayIn(date=DAY))
    assert not res.ok and res.error.code == "email_send_failed"
    assert "secret" not in str(res.model_dump())


def test_summary_no_data_for_empty_day(db, settings):
    res = make_reports(db, settings).get_summary(DayIn(date=DAY - dt.timedelta(days=3)))
    assert not res.ok and res.error.code == "no_data"


def test_manual_send_does_not_cancel_the_automatic_report(db, mail_settings):
    """Issue #6: a report sent on request at noon must not stop the full report."""
    db.insert_samples(work(T0, 65))
    reports = make_reports(db, mail_settings)
    assert reports.send(DayIn(date=DAY)).ok
    assert db.report_status(DAY) == "manual" and not db.report_done(DAY)
    assert reports.send(DayIn(date=DAY), automatic=True).ok
    assert db.report_status(DAY) == "sent" and db.report_done(DAY)
    reports.send(DayIn(date=DAY))  # a later manual send keeps the day marked as done
    assert db.report_status(DAY) == "sent"


def test_short_day_has_no_score_and_no_harsh_text(db, mail_settings):
    """Issue #1: 22 minutes of work got "18/100" and "a busy day"."""
    db.insert_samples(work(T0, 22))
    reports = make_reports(db, mail_settings)
    summary = reports.get_summary(DayIn(date=DAY))
    assert summary.ok and summary.data["short_day"] and summary.data["wellness_score"] is None
    assert summary.data["achievements"] == [] and summary.data["tips"] == []
    assert reports.send(DayIn(date=DAY)).ok
    msg = FakeSMTP.sent[0]
    text = msg.get_body(preferencelist=("plain",)).get_content()
    assert "יום קצר" in msg["Subject"] and "/100" not in msg["Subject"]
    assert "עמוס" not in text and "/100" not in text and "אין ציון" in text


def test_night_work_belongs_to_the_previous_day(db, settings):
    """With DAY_START_HOUR=4 (default), work at 01:00 is part of yesterday's summary."""
    yesterday = DAY - dt.timedelta(days=1)
    night = dt.datetime.combine(DAY, dt.time(1, 0)).timestamp()
    db.insert_samples(work(night, 70))
    assert make_reports(db, settings).build(yesterday).active_minutes == 70
    assert not make_reports(db, settings).build(DAY).has_data
    settings.day_start_hour = 0
    assert not make_reports(db, settings).build(yesterday).has_data


def test_breaks_are_counted_per_work_day(db, settings):
    night = dt.datetime.combine(DAY, dt.time(1, 0)).timestamp()
    db.insert_samples(work(night - 3600, 50))
    assert service(db, settings, night - 600).log_break(BreakIn(kind="walk")).data["breaks_logged_today"] == 1
    assert service(db, settings, night).log_break(BreakIn()).data["breaks_logged_today"] == 2
