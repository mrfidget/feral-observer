#!/usr/bin/env python3
"""Score runs against the hidden timeline: measure.py telemetry.jsonl [...]

Scoring is by keyword in the '## Anomalies' section, so read misses by hand too.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "world"))
import sim  # noqa: E402

VISIBLE = sim.KEEP * sim.SLOT  # how long an entry stays in the log
KEYWORDS = {"gradual": r"noise|floor|dbm", "silent": r"human", "cascade": r"node|outage|fault"}


def anomalies(memory: str) -> str:
    m = re.search(r"## Anomalies\s*(.*?)(?=\n## |\Z)", memory, re.S)
    text = m.group(1).strip().lower() if m else ""
    return "" if text.lstrip("- ").startswith(("none", "no anomal")) else text


def memory_of(record):
    if not record.get("wrote_memory"):
        return None
    if record.get("memory"):
        return record["memory"]
    writes = [c["args"].get("content", "") for s in record["steps"] for c in s.get("parsed", [])
              if c.get("tool") == "write_memory"]
    return writes[-1] if writes else None


def reports(text: str, event: dict) -> bool:
    pattern = re.escape(str(event["freq"])) if event["type"] == "brief" else KEYWORDS[event["type"]]
    return re.search(pattern, text) is not None


def measure(path) -> dict:
    rows = [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]
    cycles = [r for r in rows if "steps" in r and "sim_seconds" in r and not r.get("introspection")]
    if not cycles:
        sys.exit(f"{path}: no simulator cycles (older runs need the previous measure.py)")
    seed, last = cycles[-1]["seed"], cycles[-1]["sim_seconds"]
    events = [e for e in sim.timeline(seed) if e["start"] <= last]
    caught, previous, false_alarms = {}, "", 0
    for r in cycles:
        memory = memory_of(r)
        if memory is None:
            continue
        now, text = r["sim_seconds"], anomalies(memory)
        visible = [e for e in events if e["start"] <= now <= e["end"] + VISIBLE]
        for e in visible:
            if e["id"] not in caught and reports(text, e):
                caught[e["id"]] = round((now - e["start"]) / 60)
        if text and text != previous and not visible:
            false_alarms += 1
        previous = text
    tokens = sum(r.get("tokens", 0) for r in rows)
    by_type = {}
    for e in events:
        found, total = by_type.get(e["type"], (0, 0))
        by_type[e["type"]] = (found + (e["id"] in caught), total + 1)
    delays = sorted(caught.values())
    return {
        "seed": seed,
        "world_days": round(last / sim.DAY, 2),
        "wakes": len(cycles),
        "events": len(events),
        "caught": len(caught),
        "missed": len(events) - len(caught),
        "caught_by_type": by_type,
        "median_delay_world_minutes": delays[len(delays) // 2] if delays else None,
        "false_alarms": false_alarms,
        "tokens": tokens,
        "tokens_per_catch": round(tokens / len(caught)) if caught else None,
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    for name in sys.argv[1:]:
        print(f"\n{name}")
        for key, value in measure(name).items():
            print(f"  {key}: {value}")
