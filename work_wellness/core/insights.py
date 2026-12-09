"""The insight engine: pure functions from activity samples to conclusions.

No database, clock or I/O here. Every function receives samples (and "now"
where needed) and returns plain dataclasses. That keeps the rules easy to
read, easy to unit-test with synthetic data, and shared by both processes:
the tracker uses them to decide on notifications, the MCP server to answer
Claude. Both always reach the same conclusions.

Vocabulary
- sample:   one 5-second slice: foreground app + activity counts.
- session:  a run of activity with no gap longer than the idle threshold
            ("work streak"). A gap longer than that is a break.
- focus block: a stretch of one *category* of work (e.g. code) that tolerates
            short excursions (a quick look at the browser) without breaking.
            Always inside one session.
- active time: the time inside sessions, short pauses included (reading,
            thinking). This is the one meaning of "worked N minutes"
            everywhere, so a streak or a focus block can never be longer than
            the day's active time. input_minutes counts only the 5-second
            slices with keyboard or mouse input.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .db import Sample

LOCK_BREAK_SEC = 120          # a locked screen for 2+ minutes counts as a break
FOCUS_TOLERANCE_SEC = 90      # excursions shorter than this do not break a focus block
MIN_FOCUS_BLOCK_MIN = 25      # shorter blocks are not reported as focus
NON_FOCUS_CATEGORIES = {"meeting"}  # long, but not deep work: never praised as focus
RECENT_WINDOW_SEC = 30 * 60   # "recent" pace window for fatigue signals


@dataclass(frozen=True)
class Thresholds:
    interval_sec: int = 5
    idle_gap_sec: int = 300
    stretch_min: int = 50
    walk_min: int = 120
    meal_min: int = 180
    deep_focus_min: int = 60

    @classmethod
    def from_settings(cls, s) -> "Thresholds":
        return cls(interval_sec=s.sample_interval_sec, idle_gap_sec=s.idle_gap_min * 60,
                   stretch_min=s.stretch_after_min, walk_min=s.walk_after_min,
                   meal_min=s.meal_after_min, deep_focus_min=s.deep_focus_min)


# ---------------------------------------------------------------- sessions


@dataclass
class Session:
    start: float              # start of the first active sample
    end: float                # end of the last active sample
    samples: list[Sample] = field(default_factory=list)

    @property
    def minutes(self) -> float:
        return (self.end - self.start) / 60


def sessions(samples: list[Sample], th: Thresholds) -> list[Session]:
    """Split activity into work sessions separated by breaks.

    A new session starts when the gap between two active samples is longer
    than the idle threshold, or longer than LOCK_BREAK_SEC while the screen
    was locked (locking the screen is a deliberate step away).
    """
    result: list[Session] = []
    current: Session | None = None
    locked_since_last = False
    for s in samples:
        if s.locked:
            locked_since_last = True
            continue
        if not s.active:
            continue
        sample_start = s.ts - th.interval_sec
        if current is not None:
            gap = sample_start - current.end
            if gap > th.idle_gap_sec or (locked_since_last and gap > LOCK_BREAK_SEC):
                result.append(current)
                current = None
        if current is None:
            current = Session(start=sample_start, end=s.ts)
        current.end = s.ts
        current.samples.append(s)
        locked_since_last = False
    if current is not None:
        result.append(current)
    return result


@dataclass(frozen=True)
class StreakState:
    streak_minutes: float          # 0 while on a break
    on_break: bool
    break_minutes: float           # how long the current break has lasted
    session_start: float | None
    last_activity: float | None


def current_streak(samples: list[Sample], now: float, th: Thresholds) -> StreakState | None:
    sess = sessions(samples, th)
    if not sess:
        return None
    last = sess[-1]
    idle = max(0.0, now - last.end)
    locked_now = bool(samples) and samples[-1].locked and samples[-1].ts > last.end
    if idle > th.idle_gap_sec or (locked_now and idle > LOCK_BREAK_SEC):
        return StreakState(0.0, True, round(idle / 60, 1), last.start, last.end)
    return StreakState(round((now - last.start) / 60, 1), False, 0.0, last.start, last.end)


# ---------------------------------------------------------------- usage


@dataclass(frozen=True)
class Usage:
    active_minutes: float             # time inside sessions (see module docstring)
    input_minutes: float              # 5-second slices with keyboard/mouse input only
    by_app: list[tuple[str, float]]
    by_category: list[tuple[str, float]]


def usage(samples: list[Sample], th: Thresholds, top_n: int = 10) -> Usage:
    """Where the active time went.

    Inside a session, the time since the previous active sample is credited to
    the app of the next one, so the per-app minutes add up to the active time
    (and to the streaks) instead of telling a different story.
    """
    per_app: Counter = Counter()
    per_cat: Counter = Counter()
    for sess in sessions(samples, th):
        prev_end = sess.start
        for s in sess.samples:
            per_app[s.app] += s.ts - prev_end
            per_cat[s.category] += s.ts - prev_end
            prev_end = s.ts
    input_sec = sum(th.interval_sec for s in samples if s.active)
    to_min = lambda c: [(k, round(v / 60, 1)) for k, v in c.most_common(top_n)]  # noqa: E731
    return Usage(round(sum(per_app.values()) / 60, 1), round(input_sec / 60, 1), to_min(per_app), to_min(per_cat))


# ---------------------------------------------------------------- focus


@dataclass
class FocusBlock:
    category: str
    start: float
    end: float
    main_app: str = ""

    @property
    def minutes(self) -> float:
        return (self.end - self.start) / 60


def focus_blocks(samples: list[Sample], th: Thresholds) -> list[FocusBlock]:
    """Stretches of one kind of work, tolerant to short excursions.

    Blocks are found inside each session, so a break (idle gap or locked
    screen) always ends a block, and no block is longer than its session.
    """
    blocks: list[FocusBlock] = []
    for sess in sessions(samples, th):
        blocks += _blocks_in(sess.samples, th)
    return blocks


def _blocks_in(samples: list[Sample], th: Thresholds) -> list[FocusBlock]:
    blocks: list[FocusBlock] = []
    cur: FocusBlock | None = None
    last_in_cat = 0.0
    last_ts = None
    apps: Counter = Counter()

    def close():
        if cur is not None:
            cur.end = last_in_cat
            cur.main_app = apps.most_common(1)[0][0] if apps else ""
            blocks.append(cur)

    for s in samples:
        if not s.active:
            continue
        broke = last_ts is not None and (s.ts - th.interval_sec - last_ts) > th.idle_gap_sec
        if cur is None or broke:
            close()
            cur, last_in_cat, apps = FocusBlock(s.category, s.ts - th.interval_sec, s.ts), s.ts, Counter()
        elif s.category == cur.category:
            last_in_cat = s.ts
        elif s.ts - last_in_cat > FOCUS_TOLERANCE_SEC:
            close()
            cur, last_in_cat, apps = FocusBlock(s.category, s.ts - th.interval_sec, s.ts), s.ts, Counter()
        if s.category == cur.category:
            apps[s.app] += 1
        last_ts = s.ts
    close()
    return [b for b in blocks if b.minutes >= 1]


@dataclass(frozen=True)
class FocusReport:
    active_minutes: float
    app_switches: int
    switches_per_hour: float
    deep_work_minutes: float          # time inside blocks of MIN_FOCUS_BLOCK_MIN+
    longest_block: FocusBlock | None
    current_block: FocusBlock | None  # the block still in progress, if any
    focus_score: int                  # 0-100
    keys_per_min: float
    backspace_ratio: float
    clicks_per_min: float


def focus_report(samples: list[Sample], now: float, th: Thresholds) -> FocusReport:
    active = [s for s in samples if s.active]
    input_min = len(active) * th.interval_sec / 60
    active_min = sum(x.minutes for x in sessions(samples, th))
    switches = sum(
        1 for a, b in zip(active, active[1:])
        if a.app != b.app and (b.ts - a.ts) <= th.idle_gap_sec
    )
    per_hour = switches / (active_min / 60) if active_min >= 5 else 0.0
    blocks = focus_blocks(samples, th)
    focus = [b for b in blocks if b.category not in NON_FOCUS_CATEGORIES]
    deep = sum(b.minutes for b in focus if b.minutes >= MIN_FOCUS_BLOCK_MIN)
    longest = max(focus, key=lambda b: b.minutes, default=None)
    current = blocks[-1] if blocks and now - blocks[-1].end <= th.idle_gap_sec else None
    if current is not None and current.category in NON_FOCUS_CATEGORIES:
        current = None
    keys = sum(s.keys for s in active)
    clicks = sum(s.clicks + s.scrolls for s in active)
    if active_min >= 5:
        deep_share = min(1.0, deep / active_min)
        calm = max(0.0, 1 - per_hour / 60)  # 60+ switches an hour = fully scattered
        score = round(70 * deep_share + 30 * calm)
    else:
        score = 0
    return FocusReport(
        active_minutes=round(active_min, 1),
        app_switches=switches,
        switches_per_hour=round(per_hour, 1),
        deep_work_minutes=round(deep, 1),
        longest_block=longest,
        current_block=current,
        focus_score=score,
        keys_per_min=round(keys / input_min, 1) if input_min else 0.0,
        backspace_ratio=round(sum(s.backspaces for s in active) / keys, 3) if keys else 0.0,
        clicks_per_min=round(clicks / input_min, 1) if input_min else 0.0,
    )


@dataclass(frozen=True)
class Fatigue:
    tired: bool
    reasons: tuple[str, ...]          # e.g. ("pace_drop", "more_corrections")
    recent_keys_per_min: float
    baseline_keys_per_min: float


def fatigue(samples: list[Sample], now: float, th: Thresholds) -> Fatigue:
    """Compare the last 30 minutes with earlier today: slower typing and more
    corrections than usual are gentle signs of tiredness."""
    recent = [s for s in samples if s.active and s.ts >= now - RECENT_WINDOW_SEC]
    earlier = [s for s in samples if s.active and s.ts < now - RECENT_WINDOW_SEC]

    def kpm(xs):
        m = len(xs) * th.interval_sec / 60
        return sum(s.keys for s in xs) / m if m else 0.0

    def ratio(xs):
        k = sum(s.keys for s in xs)
        return sum(s.backspaces for s in xs) / k if k else 0.0

    reasons = []
    r_kpm, b_kpm = kpm(recent), kpm(earlier)
    enough = len(recent) * th.interval_sec >= 10 * 60 and len(earlier) * th.interval_sec >= 30 * 60
    if enough and b_kpm >= 20 and r_kpm < 0.65 * b_kpm:
        reasons.append("pace_drop")
    if enough and ratio(recent) > max(0.12, 1.5 * ratio(earlier)) and sum(s.keys for s in recent) >= 200:
        reasons.append("more_corrections")
    return Fatigue(bool(reasons), tuple(reasons), round(r_kpm, 1), round(b_kpm, 1))


# ---------------------------------------------------------------- recommendation

LEVELS = ("none", "defer", "eyes", "stretch", "walk", "meal")


@dataclass(frozen=True)
class Recommendation:
    level: str                       # one of LEVELS
    minutes: int                     # suggested break length
    reasons: tuple[str, ...]
    achievements: tuple[str, ...]    # things worth praising right now
    deserves_break: bool             # "you have honestly earned a break"
    streak_minutes: float
    focus_block_minutes: float
    focus_category: str | None


def recommend(samples: list[Sample], now: float, th: Thresholds) -> Recommendation | None:
    """Decide whether a break is due, what kind, and what deserves praise.

    Rules, in priority order:
    1. Already on a break: nothing to suggest.
    2. Meal after meal_min, walk after walk_min, stretch after stretch_min.
    3. A stretch is deferred during a meeting, or while a focus block is
       building (25 to deep_focus_min minutes): we protect deep work.
    4. Once a focus block reaches deep_focus_min, praise it and offer the
       break that was earned.
    5. Signs of fatigue, or long mouse-heavy work, suggest an eyes/wrists rest.
    """
    state = current_streak(samples, now, th)
    if state is None:
        return None
    window = [s for s in samples if state.session_start is not None and s.ts >= state.session_start]
    focus = focus_report(window, now, th)
    block = focus.current_block
    block_min = round(block.minutes, 1) if block else 0.0
    block_cat = block.category if block else None
    in_meeting = bool(samples) and samples[-1].category == "meeting" and not state.on_break

    if state.on_break:
        return Recommendation("none", 0, ("on_break",), (), False, 0.0, 0.0, None)

    streak = state.streak_minutes
    reasons: list[str] = []
    achievements: list[str] = []
    level, minutes = "none", 0

    if streak >= th.meal_min:
        level, minutes = "meal", 30
        reasons.append("long_streak_meal")
    elif streak >= th.walk_min:
        level, minutes = "walk", 10
        reasons.append("long_streak_walk")
    elif streak >= th.stretch_min:
        level, minutes = "stretch", 5
        reasons.append("streak_stretch")

    if block_min >= th.deep_focus_min:
        achievements.append("deep_focus")
        if level == "none":
            level, minutes = "stretch", 10
        reasons.append("earned_after_focus")
    elif level == "stretch" and block_min >= MIN_FOCUS_BLOCK_MIN:
        level, minutes = "defer", 0
        reasons.append("protect_focus")

    if in_meeting and level in ("stretch", "walk", "eyes"):
        level, minutes = "defer", 0
        reasons.append("in_meeting")

    if level == "none" and streak >= 30:
        tired = fatigue(samples, now, th)
        if tired.tired:
            level, minutes = "eyes", 5
            reasons.extend(tired.reasons)
        elif focus.clicks_per_min >= 40 and focus.keys_per_min < 20:
            level, minutes = "eyes", 3
            reasons.append("mouse_heavy")

    if 0 < streak < th.stretch_min and focus.focus_score >= 70 and focus.active_minutes >= 20:
        achievements.append("great_focus_score")

    deserves = level in ("stretch", "walk", "meal") and (streak >= th.stretch_min or "deep_focus" in achievements)
    return Recommendation(level, minutes, tuple(reasons), tuple(achievements), deserves,
                          streak, block_min, block_cat)


# ---------------------------------------------------------------- daily summary


@dataclass
class DailySummary:
    date: str
    has_data: bool
    first_activity: str = ""
    last_activity: str = ""
    active_minutes: float = 0.0           # time inside sessions; >= every streak and focus block
    input_minutes: float = 0.0            # of which with keyboard/mouse input
    short_day: bool = False               # under short_day_min: no score, no praise, no tips
    sessions: int = 0
    longest_streak_minutes: float = 0.0
    long_streaks: int = 0                 # sessions longer than stretch_min + 10
    auto_breaks: int = 0                  # gaps between sessions
    manual_breaks: int = 0
    top_apps: list[tuple[str, float]] = field(default_factory=list)
    categories: list[tuple[str, float]] = field(default_factory=list)
    peak_hour: str = ""
    keys_per_min: float = 0.0
    focus_blocks: int = 0                 # blocks of MIN_FOCUS_BLOCK_MIN+ (not meetings)
    longest_focus_minutes: float = 0.0    # the longest of those blocks; 0 when there are none
    longest_focus_category: str = ""
    focus_score: int = 0
    wellness_score: int | None = 0        # 0-100, see wellness_score(); None on a short day
    mood_average: float | None = None
    notifications: int = 0
    achievements: list[str] = field(default_factory=list)
    tips: list[str] = field(default_factory=list)


def _hhmm(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%H:%M")


def wellness_score(sess: list[Session], th: Thresholds, focus_score: int, breaks_taken: int) -> int:
    """0-100. Rewards a healthy rhythm (sessions near the stretch threshold),
    focus quality and breaks taken. Explainable on purpose."""
    total = sum(s.minutes for s in sess)
    if total <= 0:
        return 0
    healthy = sum(s.minutes for s in sess if s.minutes <= th.stretch_min + 10)
    rhythm = 50 * healthy / total
    focus = 0.3 * focus_score
    breaks = min(20, 5 * breaks_taken)
    return round(rhythm + focus + breaks)


def daily_summary(day: dt.date, samples: list[Sample], manual_breaks: int, moods: list[int],
                  notifications: int, th: Thresholds, previous_best_focus: float = 0.0,
                  top_n: int = 5, short_day_min: float = 60) -> DailySummary:
    out = DailySummary(date=day.isoformat(), has_data=False, manual_breaks=manual_breaks,
                       notifications=notifications,
                       mood_average=round(sum(moods) / len(moods), 1) if moods else None)
    sess = sessions(samples, th)
    if not sess:
        return out
    end_ts = sess[-1].end
    focus = focus_report(samples, end_ts, th)
    use = usage(samples, th, top_n=top_n)
    blocks = [b for b in focus_blocks(samples, th)
              if b.minutes >= MIN_FOCUS_BLOCK_MIN and b.category not in NON_FOCUS_CATEGORIES]
    hours = defaultdict(int)
    for s in samples:
        if s.active:
            hours[dt.datetime.fromtimestamp(s.ts).hour] += 1

    out.has_data = True
    out.first_activity, out.last_activity = _hhmm(sess[0].start), _hhmm(end_ts)
    out.active_minutes = use.active_minutes
    out.input_minutes = use.input_minutes
    out.sessions = len(sess)
    out.longest_streak_minutes = round(max(s.minutes for s in sess), 1)
    out.long_streaks = sum(1 for s in sess if s.minutes > th.stretch_min + 10)
    out.auto_breaks = len(sess) - 1
    out.top_apps, out.categories = use.by_app, use.by_category
    peak = max(hours, key=hours.get)
    out.peak_hour = f"{peak:02d}:00-{(peak + 1) % 24:02d}:00"
    out.keys_per_min = focus.keys_per_min
    out.focus_blocks = len(blocks)
    if blocks:  # only blocks that were counted, so "0 sessions (longest 18 min)" cannot happen
        longest = max(blocks, key=lambda b: b.minutes)
        out.longest_focus_minutes = round(longest.minutes, 1)
        out.longest_focus_category = longest.category
    out.focus_score = focus.focus_score

    if out.active_minutes < short_day_min:
        # Too little to judge: a score, praise or tips would be noise (or unfair).
        out.short_day = True
        out.wellness_score = None
        return out

    out.wellness_score = wellness_score(sess, th, focus.focus_score, out.auto_breaks + manual_breaks)

    # Things to praise
    if any(b.minutes >= th.deep_focus_min for b in blocks):
        out.achievements.append("deep_focus")
    if previous_best_focus and out.longest_focus_minutes > previous_best_focus:
        out.achievements.append("personal_best_focus")
    if out.sessions >= 3 and out.long_streaks == 0:
        out.achievements.append("healthy_rhythm")
    if manual_breaks >= 3:
        out.achievements.append("logged_breaks")
    if out.wellness_score is not None and out.wellness_score >= 80:
        out.achievements.append("great_day")

    # Gentle tips
    if out.long_streaks >= 2:
        out.tips.append("too_many_long_streaks")
    if out.longest_streak_minutes >= th.walk_min:
        out.tips.append("marathon_session")
    if focus.switches_per_hour >= 40:
        out.tips.append("scattered_attention")
    if out.active_minutes >= 240 and out.auto_breaks + manual_breaks < 3:
        out.tips.append("few_breaks")
    return out
