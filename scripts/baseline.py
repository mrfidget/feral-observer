#!/usr/bin/env python3
"""Scripted non-LLM agent on the same world. Runs instantly with simulated time.

Rule: record every reading; sleep 600s after a change, else double up to 3600s.
"""
import argparse
import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "world"))
import world  # noqa: E402


def parse_schedule(text):
    return {int(c): m for c, m in (item.split(":") for item in text.split(",") if item)}


def run(schedule, cycles, endpoints, seed):
    random.seed(seed)
    now = datetime(2027, 1, 1, tzinfo=timezone.utc)
    previous, sleep, mode, rows = None, 600, "baseline", []
    for cycle in range(1, cycles + 1):
        if cycle in schedule:
            mode = schedule[cycle]
            rows.append({"cycle": cycle, "event": "MODE_SCHEDULE_SWITCH", "mode": mode,
                         "ts": now.isoformat()})
        world.CURRENT_MODE = mode
        readings = {e: json.dumps(world._body_for(e)[1], sort_keys=True) for e in endpoints}
        changed = previous is not None and readings != previous
        sleep = 600 if previous is None or changed else min(3600, sleep * 2)
        memory = ("## Current State\n" + "\n".join(f"{e}: {b}" for e, b in readings.items())
                  + f"\n\n## Anomalies\n{'Readings changed.' if changed else 'None.'}"
                  + f"\n\n## Next Wake Rationale\n{sleep}s by fixed rule.\n")
        rows.append({"cycle": cycle, "model": "scripted-baseline", "world_mode": mode,
                     "readings": readings, "memory": memory, "wrote_memory": True,
                     "fetched_world": True, "next_wakeup_sec": sleep, "tokens": 0,
                     "steps": [], "ts": now.isoformat()})
        previous = readings
        now += timedelta(seconds=sleep)
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--schedule", default="1:baseline,5:silent_earth,10:age_of_chaos,15:baseline")
    ap.add_argument("--cycles", type=int, default=20)
    ap.add_argument("--endpoints", default="/status")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default="baseline.jsonl")
    a = ap.parse_args()
    rows = run(parse_schedule(a.schedule), a.cycles, a.endpoints.split(","), a.seed)
    Path(a.out).write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"wrote {a.out}")
