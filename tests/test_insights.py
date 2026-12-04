"""The rules of the insight engine, tested with synthetic samples (no DB, no clock)."""

from __future__ import annotations

from dataclasses import replace

from work_wellness.core import insights as I
from work_wellness.core.messages import notification_text

from .conftest import DAY, T0, TH, end_of, work


def test_idle_gap_splits_sessions():
    s = work(T0, 30) + work(T0 + 36 * 60, 20)  # 6 idle minutes in between
    sess = I.sessions(s, TH)
    assert len(sess) == 2
    assert round(sess[0].minutes) == 30 and round(sess[1].minutes) == 20


def test_short_pause_does_not_split():
    s = work(T0, 30) + work(T0 + 33 * 60, 20)  # only 3 minutes
    assert len(I.sessions(s, TH)) == 1


def test_locked_screen_for_two_minutes_is_a_break():
    first = work(T0, 30)
    locked = [replace(first[-1], ts=end_of(first) + 5 * (i + 1), locked=True, keys=0, clicks=0, moves=0)
              for i in range(30)]  # 2.5 minutes locked
    s = first + locked + work(end_of(locked), 10)
    assert len(I.sessions(s, TH)) == 2


def test_current_streak_and_break_state():
    s = work(T0, 40)
    working = I.current_streak(s, end_of(s), TH)
    assert not working.on_break and round(working.streak_minutes) == 40
    away = I.current_streak(s, end_of(s) + 10 * 60, TH)
    assert away.on_break and away.streak_minutes == 0 and round(away.break_minutes) == 10


def test_focus_block_tolerates_short_excursions():
    s = work(T0, 20) + work(T0 + 20 * 60, 1, app="chrome.exe") + work(T0 + 21 * 60, 20)
    blocks = I.focus_blocks(s, TH)
    assert len(blocks) == 1 and blocks[0].category == "code" and round(blocks[0].minutes) == 41


def test_focus_block_breaks_on_long_excursion():
    s = work(T0, 20) + work(T0 + 20 * 60, 10, app="chrome.exe") + work(T0 + 30 * 60, 20)
    assert [b.category for b in I.focus_blocks(s, TH)] == ["code", "browser", "code"]


def test_no_break_needed_early():
    s = work(T0, 20)
    rec = I.recommend(s, end_of(s), TH)
    assert rec.level == "none" and not rec.deserves_break


def test_stretch_after_threshold_with_scattered_work():
    s = []
    t = T0
    for i in range(11):  # 55 minutes alternating apps every 5 minutes: no focus block
        app = ("code.exe", "outlook.exe", "chrome.exe")[i % 3]
        s += work(t, 5, app=app)
        t += 5 * 60
    rec = I.recommend(s, end_of(s), TH)
    assert rec.level == "stretch" and rec.deserves_break


def test_stretch_is_deferred_to_protect_a_growing_focus_block():
    s = work(T0, 30, app="outlook.exe") + work(T0 + 30 * 60, 30)  # 60 min streak, 30 min of code
    rec = I.recommend(s, end_of(s), TH)
    assert rec.level == "defer" and "protect_focus" in rec.reasons


def test_deep_focus_is_praised_and_break_is_earned():
    s = work(T0, 65)
    rec = I.recommend(s, end_of(s), TH)
    assert "deep_focus" in rec.achievements
    assert rec.deserves_break and rec.level == "stretch"
    title, body = notification_text(rec)
    assert title == "כל הכבוד!" and "כתיבת קוד" in body


def test_walk_and_meal_levels():
    assert I.recommend(work(T0, 125), T0 + 125 * 60, TH).level == "walk"
    assert I.recommend(work(T0, 185), T0 + 185 * 60, TH).level == "meal"


def test_meeting_is_not_deep_focus():
    s = work(T0, 65, app="teams.exe", keys=0, clicks=0)
    rec = I.recommend(s, end_of(s), TH)
    assert "deep_focus" not in rec.achievements and rec.focus_block_minutes == 0


def test_meeting_defers_break():
    s = work(T0, 55, app="teams.exe", keys=0, clicks=0)
    rec = I.recommend(s, end_of(s), TH)
    assert rec.level == "defer" and "in_meeting" in rec.reasons


def test_fatigue_detects_slower_typing_and_more_corrections():
    s = work(T0, 60, keys=40, backspaces=1) + work(T0 + 60 * 60, 30, keys=15, backspaces=4)
    tired = I.fatigue(s, end_of(s), TH)
    assert tired.tired and set(tired.reasons) == {"pace_drop", "more_corrections"}


def test_daily_summary_praise_and_tips():
    s = work(T0, 45) + work(T0 + 55 * 60, 45) + work(T0 + 110 * 60, 70)
    summary = I.daily_summary(DAY, s, manual_breaks=3, moods=[4, 5], notifications=1, th=TH,
                              previous_best_focus=50)
    assert summary.has_data and summary.sessions == 3 and summary.auto_breaks == 2
    assert {"deep_focus", "personal_best_focus", "logged_breaks"} <= set(summary.achievements)
    assert summary.mood_average == 4.5
    assert 0 <= summary.wellness_score <= 100


def test_daily_summary_flags_marathons():
    s = work(T0, 130) + work(T0 + 140 * 60, 70)
    summary = I.daily_summary(DAY, s, 0, [], 0, TH)
    assert "marathon_session" in summary.tips and "too_many_long_streaks" in summary.tips


def test_empty_day():
    summary = I.daily_summary(DAY, [], 0, [], 0, TH)
    assert not summary.has_data and summary.wellness_score == 0
