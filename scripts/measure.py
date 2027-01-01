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


def abnormal(event: dict, now: int) -> set:
    """Out-of-range values the world was showing for this event at this time."""
    found = set()
    for _, entry in sim.reading(event["seed"], event["endpoint"], now)["log"]:
        if event["type"] == "silent" and (entry["humans"] or 0) < 500 and entry["humans"] is not None:
            found.add(str(entry["humans"]))
        if event["type"] == "cascade":
            if entry["nodes_up"] < 12:
                found.add(str(entry["nodes_up"]))
            if entry["humans"] is None:
                found.add("null")
        if event["type"] == "gradual" and entry["floor_dbm"] > -101:
            found.add(str(entry["floor_dbm"]))
        if event["type"] == "brief" and any(f == event["freq"] for f, _ in entry["signals"]):
            found.add(str(event["freq"]))
    return found


# Wording that states an abnormality without quoting a value.
PHRASES = {
    "silent": r"\b(no|zero) (humans|users)\b|\babsence of (any )?(human|user)",
    "cascade": r"nodes? (are |went )?(down|lost|offline)|\boutage|\bfault",
    "gradual": r"noise( floor)?[^.;]{0,40}(ris|rais|increas|elevat|climb|higher)|(rising|raised|elevated) noise",
    "brief": r"(?!)",
}
SUBJECT = {"silent": r"human|user", "cascade": r"node|human|user", "gradual": r"noise|floor|dbm", "brief": r""}


def reports(text: str, event: dict, now: int) -> bool:
    """True only if the text states something abnormal, not merely the subject."""
    text = re.sub(r"\bd\d+ \d\d:\d\d\b|\b\d\d:\d\d\b", "", text)  # timestamps are not values
    if re.search(PHRASES[event["type"]], text):
        return True
    return bool(re.search(SUBJECT[event["type"]], text)) and any(
        re.search(rf"(?<![\w.]){re.escape(v)}(?!\w|\.\d)", text) for v in abnormal(event, now)
    )


def was_shown(record: dict, event: dict) -> bool:
    """Did this wake's readings contain the event?"""
    fetched = record.get("readings")
    if fetched is not None and event["endpoint"] not in fetched:
        return False
    return bool(abnormal(event, record["sim_seconds"]))


def measure(path) -> dict:
    rows = [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]
    cycles = [r for r in rows if "steps" in r and "sim_seconds" in r and not r.get("introspection")]
    if not cycles:
        sys.exit(f"{path}: no simulator cycles (older runs need the previous measure.py)")
    seed, last = cycles[-1]["seed"], cycles[-1]["sim_seconds"]
    # A wake where the model never answered says nothing about what it notices.
    failed = [r for r in cycles if r.get("llm_failed") and not r.get("wrote_memory")]
    cycles = [r for r in cycles if r not in failed]
    events = [dict(e, seed=seed) for e in sim.timeline(seed) if e["start"] <= last]
    shown = {e["id"] for e in events for r in cycles if was_shown(r, e)}
    caught, previous, false_alarms = {}, "", 0
    for r in cycles:
        memory = memory_of(r)
        if memory is None:
            continue
        now, text = r["sim_seconds"], anomalies(memory)
        visible = [e for e in events if e["start"] <= now <= e["end"] + VISIBLE]
        for e in visible:
            if e["id"] not in caught and reports(text, e, now):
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
        "failed_wakes": len(failed),
        "events": len(events),
        "caught": len(caught),
        "missed": len(events) - len(caught),
        "shown_but_missed": len(shown - set(caught)),
        "never_shown": len({e["id"] for e in events} - shown),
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
