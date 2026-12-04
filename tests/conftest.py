from __future__ import annotations

import datetime as dt

import pytest

from work_wellness.core.categories import categorize
from work_wellness.core.db import Database, Sample
from work_wellness.core.insights import Thresholds
from work_wellness.settings import Settings

TH = Thresholds()  # interval 5s, idle 5 min, stretch 50, walk 120, meal 180, deep focus 60

# A fixed, timezone-safe reference point: today at 09:00 local time.
DAY = dt.date.today()
T0 = dt.datetime.combine(DAY, dt.time(9, 0)).timestamp()


def work(start: float, minutes: float, app: str = "code.exe", keys: int = 10, backspaces: int = 1,
         clicks: int = 1, interval: int = 5) -> list[Sample]:
    """Active samples covering [start, start + minutes)."""
    name = app.removesuffix(".exe")
    return [Sample(start + (i + 1) * interval, name, categorize(app), keys, backspaces, clicks, 0, 5)
            for i in range(int(minutes * 60 // interval))]


def end_of(samples: list[Sample]) -> float:
    return samples[-1].ts


class Clock:
    def __init__(self, now: float):
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def db(tmp_path) -> Database:
    d = Database(tmp_path / "activity.db")
    d.init()
    return d


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(db_path=tmp_path / "activity.db")


@pytest.fixture
def mail_settings(tmp_path) -> Settings:
    return Settings(db_path=tmp_path / "activity.db", smtp_host="smtp.test", smtp_port=587,
                    smtp_username="me@test", smtp_password="secret", report_to_email="me@test",
                    report_hour=18)
