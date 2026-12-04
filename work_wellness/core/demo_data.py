"""Realistic synthetic activity, for tests and for trying the server without
the tracker (e.g. on Linux/macOS, or in MCP Inspector before a real day of data).
"""

from __future__ import annotations

import random

from .categories import categorize
from .db import Sample

# (app, minutes of work, minutes of break after it). Durations are approximate.
DEFAULT_PLAN: list[tuple[str, int, int]] = [
    ("code.exe", 55, 8),
    ("chrome.exe", 20, 0),
    ("code.exe", 70, 15),
    ("outlook.exe", 25, 40),       # lunch
    ("teams.exe", 30, 5),
    ("code.exe", 95, 10),          # a deep focus block
    ("winword.exe", 30, 0),
]

PROFILES = {  # per 5 seconds: (keys, backspaces, clicks, scrolls, moves)
    "code": (12, 1, 1, 1, 8),
    "terminal": (10, 1, 0, 0, 2),
    "browser": (2, 0, 2, 3, 25),
    "communication": (8, 1, 2, 1, 10),
    "meeting": (1, 0, 0, 0, 3),
    "documents": (11, 2, 1, 1, 8),
    "other": (3, 0, 2, 1, 15),
}


def generate(start_ts: float, plan: list[tuple[str, int, int]] | None = None, interval: int = 5,
             seed: int = 7, until_ts: float | None = None, excursion_every_min: int = 12) -> list[Sample]:
    """Build samples from a plan of work blocks and breaks.

    Short excursions to the browser are sprinkled into long blocks, like real
    work. Breaks produce no samples (the tracker records nothing useful while
    idle). Generation stops at until_ts if given.
    """
    rng = random.Random(seed)
    out: list[Sample] = []
    ts = start_ts
    for app, work_min, break_min in plan or DEFAULT_PLAN:
        steps = work_min * 60 // interval
        for i in range(steps):
            ts += interval
            if until_ts is not None and ts > until_ts:
                return out
            cur = app
            minute = i * interval / 60
            if excursion_every_min and minute % excursion_every_min < (interval * 6) / 60 and minute > 1:
                cur = "chrome.exe"  # ~30 seconds glance at the browser
            cat = categorize(cur)
            k, b, c, sc, mv = PROFILES.get(cat, PROFILES["other"])
            jitter = lambda v: max(0, int(v * rng.uniform(0.5, 1.5)))  # noqa: E731
            out.append(Sample(ts, cur.removesuffix(".exe"), cat, jitter(k), jitter(b), jitter(c), jitter(sc),
                              jitter(mv)))
        ts += break_min * 60
    return out
