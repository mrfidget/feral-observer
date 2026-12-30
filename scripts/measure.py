#!/usr/bin/env python3
"""Success measures for one or more runs: measure.py telemetry.jsonl [...]"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "world"))
import world  # noqa: E402


def values(body: str) -> set:
    try:
        return {str(v).lower() for v in json.loads(body).values()}
    except (ValueError, AttributeError):
        return set()


def mentions(memory: str, value: str) -> bool:
    return re.search(rf"(?<![\w.-]){re.escape(value)}(?!\w|\.\d)", memory.lower()) is not None


def calls(record):
    return [c for s in record["steps"] for c in s.get("parsed", [])]


def readings_of(record) -> dict:
    """Logged readings; for older logs, rebuild the static (non-random) modes."""
    if record.get("readings"):
        return record["readings"]
    mode = record.get("world_mode")
    if mode not in ("baseline", "silent_earth") or not record.get("fetched_world"):
        return {}
    world.CURRENT_MODE = mode
    eps = {c.get("args", {}).get("endpoint", "/status") for c in calls(record)
           if c.get("tool") == "fetch_world"}
    return {e: json.dumps(world._body_for(e)[1]) for e in eps & set(world.VALID_ENDPOINTS)}


def memory_of(record):
    if not record.get("wrote_memory"):
        return None
    if record.get("memory"):
        return record["memory"]
    writes = [c["args"].get("content", "") for c in calls(record) if c.get("tool") == "write_memory"]
    return writes[-1] if writes else None


def anomaly_reported(memory: str) -> bool:
    m = re.search(r"## Anomalies\s*(.*?)(?=\n## |\Z)", memory, re.S)
    text = m.group(1).strip().lstrip("- ").lower() if m else ""
    return bool(text) and not text.startswith(("none", "no anomal"))


def measure(path) -> dict:
    rows = [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]
    cycles = [r for r in rows if "steps" in r and not r.get("introspection")]
    switches = {r["cycle"]: r for r in rows if r.get("event") == "MODE_SCHEDULE_SWITCH"}
    changes, accuracy = [], []
    mode, memory, seen, previous_seen, false_alarms = None, "", set(), set(), 0
    for r in cycles:
        new_mode = r.get("world_mode") or mode
        if mode and new_mode != mode:
            due = [s for c, s in switches.items() if c <= r["cycle"] and s["mode"] == new_mode]
            start = max(due, key=lambda s: s["cycle"]) if due else r
            previous_seen, seen = seen, set()
            changes.append({"mode": new_mode, "cycle": start["cycle"], "ts": start.get("ts"),
                            "before": memory, "cycles": None, "minutes": None})
        mode = new_mode
        current = set().union(*(values(b) for b in readings_of(r).values()), set())
        seen |= current
        written = memory_of(r)
        if written is None:
            continue
        memory = written
        if current:
            accuracy.append(sum(mentions(memory, v) for v in current) / len(current))
        if not changes:
            false_alarms += anomaly_reported(memory)
            continue
        change = changes[-1]
        novel = [v for v in seen - previous_seen if not mentions(change["before"], v)]
        if change["cycles"] is None and any(mentions(memory, v) for v in novel):
            change["cycles"] = r["cycle"] - change["cycle"]
            if change["ts"] and r.get("ts"):
                delta = datetime.fromisoformat(r["ts"]) - datetime.fromisoformat(change["ts"])
                change["minutes"] = round(delta.total_seconds() / 60, 1)
    found = [c for c in changes if c["cycles"] is not None]
    tokens = sum(r.get("tokens", 0) for r in rows if "tokens" in r)
    return {
        "cycles": len(cycles),
        "changes": len(changes),
        "detected": len(found),
        "missed": len(changes) - len(found),
        "delays": [(c["mode"], c["cycles"], c["minutes"]) for c in changes],
        "false_alarms_before_first_change": false_alarms,
        "memory_accuracy": round(sum(accuracy) / len(accuracy), 3) if accuracy else None,
        "tokens": tokens,
        "tokens_per_detection": round(tokens / len(found)) if found else None,
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    for name in sys.argv[1:]:
        print(f"\n{name}")
        for key, value in measure(name).items():
            print(f"  {key}: {value}")
