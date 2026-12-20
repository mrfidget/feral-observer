#!/usr/bin/env python3
"""Summarize feral-observer telemetry.jsonl into a readable table."""
import json
import sys
from pathlib import Path

TELEMETRY = Path(sys.argv[1] if len(sys.argv) > 1 else "data/state/telemetry.jsonl")


def load_cycles(path: Path) -> list[dict]:
    cycles = []
    if not path.exists():
        return cycles
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            # Only the per-cycle summary records have both "model" and "steps".
            if "model" in rec and "steps" in rec:
                cycles.append(rec)
    return cycles


def tool_names(rec: dict) -> str:
    names = []
    for step in rec.get("steps", []):
        for call in step.get("parsed", []) or []:
            if isinstance(call, dict) and call.get("tool"):
                names.append(call["tool"])
    # Collapse consecutive duplicates: fetch, fetch, write -> fetch x2, write
    out = []
    for n in names:
        if out and out[-1].startswith(n + " x"):
            base, _, count = out[-1].partition(" x")
            out[-1] = f"{base} x{int(count) + 1}"
        elif out and out[-1] == n:
            out[-1] = f"{n} x2"
        else:
            out.append(n)
    return ", ".join(out) if out else "(none)"


def event_counts(path: Path) -> dict:
    counts = {}
    if not path.exists():
        return counts
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            ev = rec.get("event")
            if ev:
                counts[ev] = counts.get(ev, 0) + 1
    return counts


def main() -> None:
    cycles = load_cycles(TELEMETRY)
    if not cycles:
        print(f"No per-cycle records found in {TELEMETRY}")
        return

    header = f"{'cyc':>4}  {'tokens':>6}  {'energy':>6}  {'wake':>5}  {'mem':>4}  {'fetch':>5}  {'stag':>4}  {'roll':>4}  tools"
    print(header)
    print("-" * len(header))
    for rec in cycles:
        print(
            f"{rec.get('cycle', '?'):>4}  "
            f"{rec.get('tokens', 0):>6}  "
            f"{rec.get('energy_pct', 0):>5.1f}%  "
            f"{rec.get('next_wakeup_sec', 0):>5}  "
            f"{'Y' if rec.get('wrote_memory') else 'n':>4}  "
            f"{'Y' if rec.get('fetched_world') else 'n':>5}  "
            f"{rec.get('stagnant_streak', 0):>4}  "
            f"{'Y' if rec.get('corrupted_rollback') else 'n':>4}  "
            f"{tool_names(rec)}"
        )

    print()
    print("Per-cycle events (from telemetry.jsonl):")
    for ev, count in sorted(event_counts(TELEMETRY).items()):
        print(f"  {ev}: {count}")

    first = cycles[0]
    last = cycles[-1]
    print()
    print(f"Cycles observed: {first.get('cycle')} -> {last.get('cycle')} ({len(cycles)} records)")
    total_tokens = sum(c.get("tokens", 0) for c in cycles)
    print(f"Total tokens: {total_tokens}")
    mem_ok = sum(1 for c in cycles if c.get("wrote_memory"))
    print(f"Cycles with accepted memory write: {mem_ok}/{len(cycles)}")
    wakes = [c.get("next_wakeup_sec", 0) for c in cycles]
    print(f"Wake intervals chosen: {wakes}")
    print(f"Stagnant streak values: {[c.get('stagnant_streak', 0) for c in cycles]}")


if __name__ == "__main__":
    main()