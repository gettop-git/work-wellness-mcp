"""The tracker loop with a scripted collector, an in-memory notifier and a fake clock."""

from __future__ import annotations

import datetime as dt
import random

from tracker.collectors import FakeCollector, Reading
from tracker.notifier import MemoryNotifier
from tracker.tracker import Tracker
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


def test_daily_report_sent_once_after_report_hour(db, mail_settings):
    db.insert_samples(work(T0, 60))
    evening = dt.datetime.combine(DAY, dt.time(18, 5)).timestamp()
    t, clock = make_tracker(db, mail_settings, now=evening)
    assert t.check_report(clock.now) and len(FakeSMTP.sent) == 1
    clock.now += 3600
    assert not t.check_report(clock.now) and len(FakeSMTP.sent) == 1


def test_no_report_before_report_hour(db, mail_settings):
    db.insert_samples(work(T0, 60))
    t, clock = make_tracker(db, mail_settings, now=T0 + 3 * 3600)  # 12:00
    assert not t.check_report(clock.now) and not FakeSMTP.sent


def test_missed_report_from_yesterday_is_caught_up(db, mail_settings):
    yesterday_9 = T0 - 86400
    db.insert_samples(work(yesterday_9, 60))
    t, clock = make_tracker(db, mail_settings, now=T0)  # this morning, before report hour
    assert t.check_report(clock.now) and len(FakeSMTP.sent) == 1
    assert db.report_done(DAY - dt.timedelta(days=1))


def test_step_flushes_and_runs_checks(db, settings):
    readings = [Reading("code.exe", keys=8, clicks=1)] * 3
    t, clock = make_tracker(db, settings, readings)
    for _ in range(3):
        t.step()
        clock.now += 5
    t.flush()
    assert len(db.samples_between(0, 2e10)) == 3
