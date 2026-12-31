#!/usr/bin/env python3
"""Scripted non-LLM agent with hand-tuned thresholds. Runs instantly.

Rule: read /status and /rf; sleep 600s after anything odd, else double to 1800s.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "world"))
import sim  # noqa: E402

KNOWN = {433.92, 145.5}


def oddities(readings) -> list:
    found = set()
    for _, entry in readings["/status"]["log"]:
        if entry["humans"] is None or entry["humans"] < 500:
            found.add(f"humans {entry['humans']}")
        if entry["nodes_up"] < 12:
            found.add(f"nodes down: {entry['nodes_up']}")
    for _, entry in readings["/rf"]["log"]:
        if entry["floor_dbm"] > -100:
            found.add(f"noise floor raised to {entry['floor_dbm']} dBm")
        found |= {f"unknown signal {f} MHz" for f, _ in entry["signals"] if f not in KNOWN}
    return sorted(found)


def run(seed=1, days=3, speed=6.0):
    now, sleep, rows, cycle = 0.0, 600, [], 0
    while now < days * sim.DAY:
        cycle += 1
        readings = {p: sim.reading(seed, p, now) for p in ("/status", "/rf")}
        found = oddities(readings)
        sleep = 600 if found else min(1800, sleep * 2)
        memory = (f"## Current State\nChecked at {sim.stamp(now)}.\n\n## Anomalies\n"
                  f"{'; '.join(found) or 'None.'}\n\n## Next Wake Rationale\n{sleep}s by fixed rule.\n")
        rows.append({"cycle": cycle, "model": "scripted-baseline", "sim_seconds": int(now),
                     "seed": seed, "speed": speed, "memory": memory, "wrote_memory": True,
                     "next_wakeup_sec": sleep, "tokens": 0, "steps": []})
        now += sleep * speed
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--speed", type=float, default=6.0)
    ap.add_argument("--out", default="baseline.jsonl")
    a = ap.parse_args()
    Path(a.out).write_text("".join(json.dumps(r) + "\n" for r in run(a.seed, a.days, a.speed)))
    print(f"wrote {a.out}")
