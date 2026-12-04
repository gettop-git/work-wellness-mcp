"""Fill the database with a realistic demo day, so the MCP server can be tried
in MCP Inspector or Claude before the tracker has collected real data.

    python scripts/seed_demo_data.py            # today: a "live" day that ends right now,
                                                # in the middle of a deep-focus block
    python scripts/seed_demo_data.py --days 3   # also the 2 previous full days (from 09:00)
    python scripts/seed_demo_data.py --reset    # delete demo/old data first

Writes to DB_PATH from .env (default data/activity.db).
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from work_wellness.core import demo_data  # noqa: E402
from work_wellness.core.db import Database  # noqa: E402
from work_wellness.settings import build_settings  # noqa: E402


LIVE_OFFSET_MIN = 330


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=int, default=1, help="number of days to generate, ending today")
    parser.add_argument("--start-hour", type=int, default=None,
                        help="start today's demo at this hour instead of ending it live, right now")
    parser.add_argument("--reset", action="store_true", help="delete all existing data first")
    args = parser.parse_args()

    settings = build_settings()
    db = Database(settings.db_path)
    if args.reset and settings.db_path.exists():
        for suffix in ("", "-wal", "-shm"):
            Path(str(settings.db_path) + suffix).unlink(missing_ok=True)
    db.init()

    now = time.time()
    total = 0
    for back in range(args.days - 1, -1, -1):
        day = dt.date.today() - dt.timedelta(days=back)
        if back == 0 and args.start_hour is None:
            start = now - LIVE_OFFSET_MIN * 60  # "now" falls ~60 minutes into the deep-focus block
        else:
            start = dt.datetime.combine(day, dt.time(args.start_hour or 9)).timestamp()
        samples = demo_data.generate(start, seed=back + 1, until_ts=now)
        db.insert_samples(samples)
        total += len(samples)
        print(f"{day}: {len(samples)} samples")
    if total == 0:
        print("Nothing generated: the requested start hour is still in the future.")
    print(f"Done. Database: {settings.db_path}")


if __name__ == "__main__":
    main()
