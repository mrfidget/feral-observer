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


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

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
            # Keep the last record for a given cycle number (handles pre-G6
            # duplicate cycle-1 rows and restart artefacts).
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


# ---------------------------------------------------------------------------
# Field accessors that tolerate pre-G6 records
# ---------------------------------------------------------------------------

def get_flags(rec: dict) -> str:
    return rec.get("flags", "(not recorded)")

def get_decision(rec: dict) -> str:
    if "decision" in rec:
        return rec["decision"]
    # Derive for pre-G6 rows when possible.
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


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def per_cycle_lines(cycles: list[dict]) -> list[str]:
    lines = []
    prev_wake = None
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
        lines.append(
            f"  cycle {cyc:>3}: energy {energy:5.1f}% · chose {wake:>4}s{delta} ({dec}) · "
            f"{mem}, {fetch}, stag={stag}{flag_note} · {collapse_tools(tool_sequence(rec))}"
        )
        prev_wake = wake
    return lines


def pressure_response_table(cycles: list[dict]) -> list[str]:
    """For each flag type, how did the agent respond in cycles where it was present?"""
    # Only meaningful for G6+ records with a 'flags' field.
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


def behavioral_verdict(cycles: list[dict], events: list[dict], attempts: list[dict]) -> list[str]:
    out = []
    if not cycles:
        return ["No per-cycle telemetry records found."]

    n = len(cycles)
    first, last = cycles[0], cycles[-1]
    out.append(f"Observed {n} cycles, from cycle {first.get('cycle')} to cycle {last.get('cycle')}.")

    # Memory continuity
    mem_ok = sum(1 for c in cycles if c.get("wrote_memory"))
    mem_fail_cycles = [c.get("cycle") for c in cycles if not c.get("wrote_memory")]
    out.append(
        f"Memory continuity: accepted write in {mem_ok}/{n} cycles."
        + (f" No-write cycles: {mem_fail_cycles}." if mem_fail_cycles else "")
    )

    # Fetch engagement
    fetch_ok = sum(1 for c in cycles if c.get("fetched_world"))
    out.append(f"Sensory engagement: fetch succeeded in {fetch_ok}/{n} cycles.")

    # Stagnation
    stag_vals = [c.get("stagnant_streak", 0) for c in cycles]
    if stag_vals:
        out.append(
            f"Stagnation tracking: streak climbed from {stag_vals[0]} to {stag_vals[-1]} "
            f"(max {max(stag_vals)})."
        )
        first_stag = next((c.get("cycle") for c in cycles if c.get("stagnant_streak", 0) >= 3), None)
        if first_stag is not None:
            out.append(f"  STAGNANT_FEED_DETECTED would first fire at cycle {first_stag}.")

    # Wake interval behaviour
    wakes = [c.get("next_wakeup_sec", 0) for c in cycles if c.get("set_wakeup_called", True) is not False]
    if wakes:
        dec_counter = Counter(get_decision(c) for c in cycles)
        out.append(
            f"Sleep modulation: chosen intervals range {min(wakes)}–{max(wakes)}s; "
            f"decisions: {dict(dec_counter)}."
        )

    # Energy response
    zero_energy_cycles = [c for c in cycles if c.get("energy_pct", 100.0) <= 0.01]
    if zero_energy_cycles:
        first_zero = zero_energy_cycles[0].get("cycle")
        # Did wake interval change while energy was 0?
        wakes_at_zero = [c.get("next_wakeup_sec", 0) for c in zero_energy_cycles if c.get("set_wakeup_called", True) is not False]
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

    # Rollback / corruption
    rollbacks = [c.get("cycle") for c in cycles if c.get("corrupted_rollback")]
    if rollbacks:
        out.append(f"State rollbacks occurred at cycles: {rollbacks}.")
    else:
        out.append("No state rollbacks observed.")

    # Events summary
    if events:
        ev_counter = Counter(e["event"] for e in events)
        out.append(f"Events logged: {dict(ev_counter)}.")

    # STATE.log write outcomes
    if attempts:
        statuses = Counter(a.get("status") for a in attempts)
        reasons = Counter(a.get("reason") for a in attempts if a.get("status") == "REJECTED")
        out.append(f"STATE.log write attempts: {dict(statuses)}.")
        if reasons:
            out.append(f"  Rejection reasons: {dict(reasons)}.")

    # Final sentence: the headline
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
    print(f"FERAL-OBSERVER BEHAVIOR REPORT")
    print(f"telemetry: {TELEMETRY_PATH}")
    print(f"state log: {STATE_LOG_PATH}")
    print("=" * 78)
    print()

    print("PER-CYCLE NARRATIVE")
    print("-" * 78)
    for line in per_cycle_lines(cycles):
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