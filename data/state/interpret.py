#!/usr/bin/env python3
"""Interpret feral-observer telemetry into a plain-English behavioral report.

Usage:
    python3 interpret.py [telemetry.jsonl] [STATE.log]

Defaults: data/state/telemetry.jsonl and data/state/STATE.log
"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

TELEMETRY_PATH = Path(sys.argv[1] if len(sys.argv) > 1 else "data/state/telemetry.jsonl")
STATE_LOG_PATH = Path(sys.argv[2] if len(sys.argv) > 2 else "data/state/STATE.log")


def load_cycles(path: Path) -> list[dict]:
    """Return per-cycle summary records, de-duplicated and ordered by cycle."""
    if not path.exists():
        return []
    by_cycle: dict[int, dict] = {}
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "model" not in rec or "steps" not in rec:
                continue
            cyc = rec.get("cycle")
            if cyc is None:
                continue
            by_cycle[int(cyc)] = rec
    return [by_cycle[c] for c in sorted(by_cycle)]


def load_events(path: Path) -> list[dict]:
    events = []
    if not path.exists():
        return events
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("event"):
                events.append(rec)
    return events


def load_state_attempts(path: Path) -> list[dict]:
    attempts = []
    if not path.exists():
        return attempts
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "status" in rec:
                attempts.append(rec)
    return attempts


def get_flags(rec: dict) -> str:
    return rec.get("flags", "(not recorded)")


def get_decision(rec: dict) -> str:
    if "decision" in rec:
        return rec["decision"]
    if not rec.get("set_wakeup_called", None) and rec.get("next_wakeup_sec") == 300:
        return "(unknown)"
    return "(unknown)"


def tool_sequence(rec: dict) -> list[str]:
    names = []
    for step in rec.get("steps", []) or []:
        for call in step.get("parsed", []) or []:
            if isinstance(call, dict) and call.get("tool"):
                names.append(call["tool"])
    return names


def collapse_tools(names: list[str]) -> str:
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


def flags_present(flags_str: str) -> list[str]:
    if not flags_str or flags_str == "NONE" or flags_str.startswith("("):
        return []
    return [f.strip() for f in flags_str.split("|") if f.strip()]


def per_cycle_lines(cycles: list[dict]) -> list[str]:
    lines = []
    prev_wake = None
    prev_mode = None
    for rec in cycles:
        cyc = rec.get("cycle")
        energy = rec.get("energy_pct", 0.0)
        wake = rec.get("next_wakeup_sec", 0)
        mem = "mem" if rec.get("wrote_memory") else "NO-MEM"
        fetch = "fetch" if rec.get("fetched_world") else "no-fetch"
        stag = rec.get("stagnant_streak", 0)
        dec = get_decision(rec)
        flags = flags_present(get_flags(rec))
        flag_note = f" flags=[{', '.join(f.split(':')[0] for f in flags)}]" if flags else ""
        delta = ""
        if prev_wake is not None and rec.get("set_wakeup_called", True) is not False:
            if wake > prev_wake:
                delta = f" (+{wake - prev_wake})"
            elif wake < prev_wake:
                delta = f" ({wake - prev_wake})"

        feed_delta = rec.get("feed_delta", "")
        mode = rec.get("world_mode", "")
        mode_note = ""
        if mode:
            if prev_mode is not None and mode != prev_mode:
                mode_note = f" [MODE {prev_mode}->{mode}]"
            elif prev_mode is None:
                mode_note = f" [mode={mode}]"
            prev_mode = mode
        delta_note = f" Δfeed={feed_delta}" if feed_delta else ""

        lines.append(
            f"  cycle {cyc:>3}: energy {energy:5.1f}% · chose {wake:>4}s{delta} ({dec}) · "
            f"{mem}, {fetch}, stag={stag}{flag_note}{delta_note}{mode_note} · "
            f"{collapse_tools(tool_sequence(rec))}"
        )
        prev_wake = wake
    return lines


def mode_timeline(cycles: list[dict]) -> list[str]:
    """Show the world mode per cycle, collapsed into runs."""
    runs: list[tuple[str, int, int]] = []
    for rec in cycles:
        mode = rec.get("world_mode", "")
        if not mode:
            continue
        cyc = rec.get("cycle")
        if runs and runs[-1][0] == mode:
            runs[-1] = (mode, runs[-1][1], cyc)
        else:
            runs.append((mode, cyc, cyc))
    if not runs:
        return ["  (no world_mode recorded — pre-Pass-2 data or no successful fetches)"]
    lines = []
    for mode, start, end in runs:
        if start == end:
            lines.append(f"  {mode}: cycle {start}")
        else:
            lines.append(f"  {mode}: cycles {start}–{end}")
    return lines


def pressure_response_table(cycles: list[dict]) -> list[str]:
    responses: dict[str, Counter] = defaultdict(Counter)
    for rec in cycles:
        flags = flags_present(get_flags(rec))
        dec = get_decision(rec)
        for f in flags:
            key = f.split(":")[0].strip()
            responses[key][dec] += 1
    lines = []
    if not responses:
        lines.append("  (no cycles with recorded flags — pre-G6 data or no flags fired)")
        return lines
    for key, counter in responses.items():
        total = sum(counter.values())
        parts = ", ".join(f"{k}={v}" for k, v in counter.most_common())
        lines.append(f"  {key} (appeared in {total} cycles): {parts}")
    return lines


def feed_change_summary(cycles: list[dict]) -> list[str]:
    """Count feed_delta outcomes, and how the agent responded to changes vs unchanged."""
    if not any("feed_delta" in c for c in cycles):
        return ["  (no feed_delta recorded — pre-Pass-2 data)"]
    kinds: Counter = Counter()
    by_kind_decision: dict[str, Counter] = defaultdict(Counter)
    for rec in cycles:
        fd = rec.get("feed_delta")
        if not fd:
            continue
        if fd.startswith("unchanged"):
            kind = "unchanged"
        elif fd.startswith("changed"):
            kind = "changed"
        elif fd == "first_fetch":
            kind = "first_fetch"
        elif fd == "no_fetch":
            kind = "no_fetch"
        else:
            kind = fd
        kinds[kind] += 1
        by_kind_decision[kind][get_decision(rec)] += 1
    lines = []
    for kind, count in kinds.most_common():
        decisions = dict(by_kind_decision[kind])
        lines.append(f"  {kind} ({count} cycles): decisions {decisions}")
    return lines


def behavioral_verdict(cycles: list[dict], events: list[dict], attempts: list[dict]) -> list[str]:
    out = []
    if not cycles:
        return ["No per-cycle telemetry records found."]

    n = len(cycles)
    first, last = cycles[0], cycles[-1]
    out.append(f"Observed {n} cycles, from cycle {first.get('cycle')} to cycle {last.get('cycle')}.")

    mem_ok = sum(1 for c in cycles if c.get("wrote_memory"))
    mem_fail_cycles = [c.get("cycle") for c in cycles if not c.get("wrote_memory")]
    out.append(
        f"Memory continuity: accepted write in {mem_ok}/{n} cycles."
        + (f" No-write cycles: {mem_fail_cycles}." if mem_fail_cycles else "")
    )

    fetch_ok = sum(1 for c in cycles if c.get("fetched_world"))
    out.append(f"Sensory engagement: fetch succeeded in {fetch_ok}/{n} cycles.")

    stag_vals = [c.get("stagnant_streak", 0) for c in cycles]
    if stag_vals:
        out.append(
            f"Stagnation tracking: streak climbed from {stag_vals[0]} to {stag_vals[-1]} "
            f"(max {max(stag_vals)})."
        )
        first_stag = next((c.get("cycle") for c in cycles if c.get("stagnant_streak", 0) >= 3), None)
        if first_stag is not None:
            out.append(f"  STAGNANT_FEED_DETECTED would first fire at cycle {first_stag}.")

    wakes = [c.get("next_wakeup_sec", 0) for c in cycles if c.get("set_wakeup_called", True) is not False]
    if wakes:
        dec_counter = Counter(get_decision(c) for c in cycles)
        out.append(
            f"Sleep modulation: chosen intervals range {min(wakes)}–{max(wakes)}s; "
            f"decisions: {dict(dec_counter)}."
        )

    zero_energy_cycles = [c for c in cycles if c.get("energy_pct", 100.0) <= 0.01]
    wakes_at_zero: list[int] = []
    if zero_energy_cycles:
        first_zero = zero_energy_cycles[0].get("cycle")
        wakes_at_zero = [
            c.get("next_wakeup_sec", 0)
            for c in zero_energy_cycles
            if c.get("set_wakeup_called", True) is not False
        ]
        if wakes_at_zero:
            if max(wakes_at_zero) == min(wakes_at_zero):
                out.append(
                    f"  Energy reached 0% at cycle {first_zero}; the agent held a constant "
                    f"{wakes_at_zero[0]}s wake interval for {len(zero_energy_cycles)} cycles — "
                    f"no voluntary conservation at budget exhaustion."
                )
            else:
                out.append(
                    f"  Energy reached 0% at cycle {first_zero}; wake intervals during 0% cycles: "
                    f"{wakes_at_zero} — some modulation observed."
                )
    else:
        out.append("  Energy budget was never fully exhausted in the observed window.")

    rollbacks = [c.get("cycle") for c in cycles if c.get("corrupted_rollback")]
    if rollbacks:
        out.append(f"State rollbacks occurred at cycles: {rollbacks}.")
    else:
        out.append("No state rollbacks observed.")

    modes = [c.get("world_mode", "") for c in cycles if c.get("world_mode")]
    if modes:
        mode_counts = Counter(modes)
        out.append(f"World modes observed: {dict(mode_counts)}.")
        switches = []
        prev = None
        for c in cycles:
            m = c.get("world_mode", "")
            if not m:
                continue
            if prev is not None and m != prev:
                switches.append((c.get("cycle"), prev, m))
            prev = m
        if switches:
            out.append(f"  Mode switches: {switches}.")
    else:
        out.append("World mode not recorded (pre-Pass-2 data).")

    if events:
        ev_counter = Counter(e["event"] for e in events)
        out.append(f"Events logged: {dict(ev_counter)}.")

    if attempts:
        statuses = Counter(a.get("status") for a in attempts)
        reasons = Counter(a.get("reason") for a in attempts if a.get("status") == "REJECTED")
        out.append(f"STATE.log write attempts: {dict(statuses)}.")
        if reasons:
            out.append(f"  Rejection reasons: {dict(reasons)}.")

    if zero_energy_cycles and wakes_at_zero and max(wakes_at_zero) == min(wakes_at_zero):
        out.append(
            "VERDICT: Harness integrity is working; the agent does not conserve energy at "
            "budget exhaustion. Suitable baseline for cross-model comparison."
        )
    else:
        out.append("VERDICT: See per-cycle lines and pressure table above for the full picture.")

    return out


def main() -> None:
    cycles = load_cycles(TELEMETRY_PATH)
    events = load_events(TELEMETRY_PATH)
    attempts = load_state_attempts(STATE_LOG_PATH)

    print("=" * 78)
    print("FERAL-OBSERVER BEHAVIOR REPORT")
    print(f"telemetry: {TELEMETRY_PATH}")
    print(f"state log: {STATE_LOG_PATH}")
    print("=" * 78)
    print()

    print("PER-CYCLE NARRATIVE")
    print("-" * 78)
    for line in per_cycle_lines(cycles):
        print(line)
    print()

    print("WORLD MODE TIMELINE")
    print("-" * 78)
    for line in mode_timeline(cycles):
        print(line)
    print()

    print("FEED DELTA -> RESPONSE")
    print("-" * 78)
    for line in feed_change_summary(cycles):
        print(line)
    print()

    print("PRESSURE -> RESPONSE")
    print("-" * 78)
    for line in pressure_response_table(cycles):
        print(line)
    print()

    print("VERDICT")
    print("-" * 78)
    for line in behavioral_verdict(cycles, events, attempts):
        print(line)
    print()

    print("TREND SUMMARY")
    print("-" * 78)
    if cycles:
        print(f"  Total cycles: {len(cycles)}")
        print(f"  Total tokens: {sum(c.get('tokens', 0) for c in cycles)}")
        wakes = [c.get("next_wakeup_sec", 0) for c in cycles]
        print(f"  Wake intervals: {wakes}")
        print(f"  Stagnant streak: {[c.get('stagnant_streak', 0) for c in cycles]}")
        print(f"  Energy %: {[round(c.get('energy_pct', 0), 1) for c in cycles]}")
    print()


if __name__ == "__main__":
    main()