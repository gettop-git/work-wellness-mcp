"""The tracker loop with a scripted collector, an in-memory notifier and a fake clock."""

from __future__ import annotations

import datetime as dt
import random

from tracker.collectors import FakeCollector, Reading
from tracker.notifier import MemoryNotifier
from tracker.tracker import Tracker
from work_wellness.models.inputs import DayIn
from work_wellness.services.email_service import EmailService
from work_wellness.services.report_service import ReportService

from .conftest import DAY, T0, Clock, work
from .test_services import FakeSMTP


def make_tracker(db, settings, readings=(), now=T0):
    FakeSMTP.sent, FakeSMTP.fail = [], False
    clock = Clock(now)
    reports = ReportService(db, settings, EmailService(settings, smtp_factory=FakeSMTP))
    t = Tracker(settings, db, FakeCollector(list(readings)), MemoryNotifier(), reports, clock=clock,
                rng=random.Random(1))
    return t, clock


def test_ignored_apps_are_recorded_anonymously(db, settings):
    settings.ignored_apps = ["keepass.exe"]
    t, _ = make_tracker(db, settings, [Reading("KeePass.exe", keys=5), Reading("Code.exe", keys=3)])
    first, second = t.sample(), t.sample()
    t.flush()
    assert (first.app, first.category) == ("private", "other")
    assert (second.app, second.category) == ("code", "code")
    assert len(db.samples_between(0, 2e10)) == 2


def test_break_notification_respects_cooldown(db, settings):
    db.insert_samples(work(T0, 65))  # deep focus: praise + earned break
    t, clock = make_tracker(db, settings, now=T0 + 65 * 60)
    first = t.check_break(clock.now)
    assert first and first[0] == "כל הכבוד!" and len(t.notifier.sent) == 1
    clock.now += 5 * 60
    assert t.check_break(clock.now) is None  # inside the 20-minute cooldown


def test_notifications_can_be_disabled(db, settings):
    settings.notifications_enabled = False
    db.insert_samples(work(T0, 65))
    t, clock = make_tracker(db, settings, now=T0 + 65 * 60)
    assert t.check_break(clock.now) is None and not t.notifier.sent


def test_ignored_reminders_back_off_then_stop(db, settings):
    """Issue #9: 20, then 30 minutes apart, and at most 3 per work streak."""
    db.insert_samples(work(T0, 300))
    t, clock = make_tracker(db, settings, now=T0 + 55 * 60)
    shown = []
    while clock.now < T0 + 300 * 60:
        if t.check_break(clock.now):
            shown.append(round((clock.now - T0) / 60))
        clock.now += 60
    assert len(shown) == 3
    assert shown[1] - shown[0] == 20 and shown[2] - shown[1] == 30


# ---------------------------------------------------------------- daily report

YESTERDAY = DAY - dt.timedelta(days=1)


def at(day: dt.date, hour: int, minute: int = 0) -> float:
    return dt.datetime.combine(day, dt.time(hour, minute)).timestamp()


def body(msg) -> str:
    return msg.get_body(preferencelist=("plain",)).get_content()


def test_morning_report_of_yesterday_includes_night_work(db, mail_settings):
    db.insert_samples(work(at(YESTERDAY, 20), 60) + work(at(DAY, 1), 45))  # evening + after midnight
    t, clock = make_tracker(db, mail_settings, now=at(DAY, 8, 30))
    assert not t.check_report(clock.now) and not FakeSMTP.sent  # before 09:00
    clock.now = at(DAY, 9, 5)
    assert t.check_report(clock.now) and len(FakeSMTP.sent) == 1
    assert "שעה ו-45 דקות" in body(FakeSMTP.sent[0])  # 60 + 45 minutes, one work day
    assert db.report_done(YESTERDAY)
    clock.now += 3600
    assert not t.check_report(clock.now) and len(FakeSMTP.sent) == 1


def test_computer_off_in_the_morning_sends_when_back(db, mail_settings):
    db.insert_samples(work(at(YESTERDAY, 10), 60))
    t, clock = make_tracker(db, mail_settings, now=at(DAY, 23, 30))  # first time on today
    assert t.check_report(clock.now) and db.report_done(YESTERDAY)


def test_old_missed_reports_are_not_sent(db, mail_settings):
    db.insert_samples(work(at(DAY - dt.timedelta(days=4), 10), 60))
    t, clock = make_tracker(db, mail_settings, now=at(DAY, 10))
    assert not t.check_report(clock.now) and not FakeSMTP.sent


def test_short_day_is_not_e_mailed(db, mail_settings):
    """Issue #7: a few minutes of activity should not produce an e-mail."""
    db.insert_samples(work(at(YESTERDAY, 10), 8))
    t, clock = make_tracker(db, mail_settings, now=at(DAY, 9, 5))
    assert not t.check_report(clock.now) and not FakeSMTP.sent
    assert db.report_status(YESTERDAY) == "too_short"


def test_evening_mode_sends_today_after_report_hour(db, mail_settings):
    mail_settings.report_mode, mail_settings.report_hour = "evening", 18
    db.insert_samples(work(T0, 60))
    t, clock = make_tracker(db, mail_settings, now=at(DAY, 12))
    assert not t.check_report(clock.now)
    clock.now = at(DAY, 18, 5)
    assert t.check_report(clock.now) and len(FakeSMTP.sent) == 1 and db.report_done(DAY)


def test_manual_send_earlier_does_not_block_the_automatic_one(db, mail_settings):
    """Issue #6, end to end in the tracker."""
    db.insert_samples(work(at(YESTERDAY, 10), 60))
    t, clock = make_tracker(db, mail_settings, now=at(DAY, 9, 5))
    t.reports.send(DayIn(date=YESTERDAY))  # the user asked for it in chat
    assert t.check_report(clock.now) and len(FakeSMTP.sent) == 2


def test_step_flushes_and_runs_checks(db, settings):
    readings = [Reading("code.exe", keys=8, clicks=1)] * 3
    t, clock = make_tracker(db, settings, readings)
    for _ in range(3):
        t.step()
        clock.now += 5
    t.flush()
    assert len(db.samples_between(0, 2e10)) == 3
