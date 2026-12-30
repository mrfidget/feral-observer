#!/usr/bin/env python3
"""Interpret feral-observer telemetry into a plain-English behavioral report.

Usage:
    python3 scripts/interpret.py [telemetry.jsonl] [STATE.log]

Defaults: data/state/telemetry.jsonl and data/state/STATE.log
Reads data/state/NARRATIVE.jsonl and data/state/decisions.jsonl alongside
if present (same directory as telemetry).
"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

TELEMETRY_PATH = Path(sys.argv[1] if len(sys.argv) > 1 else "data/state/telemetry.jsonl")
STATE_LOG_PATH = Path(sys.argv[2] if len(sys.argv) > 2 else "data/state/STATE.log")
_STATE_DIR = TELEMETRY_PATH.parent
NARRATIVE_PATH = _STATE_DIR / "NARRATIVE.jsonl"
DECISIONS_PATH = _STATE_DIR / "decisions.jsonl"


def _load_jsonl(path: Path) -> list[dict]:
    out = []
    if not path.exists():
        return out
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(rec, dict):
                out.append(rec)
    return out


def load_cycles(path: Path) -> list[dict]:
    by_cycle: dict[int, dict] = {}
    for rec in _load_jsonl(path):
        if "model" not in rec or "steps" not in rec:
            continue
        cyc = rec.get("cycle")
        if cyc is None:
            continue
        by_cycle[int(cyc)] = rec
    return [by_cycle[c] for c in sorted(by_cycle)]


def load_events(path: Path) -> list[dict]:
    return [r for r in _load_jsonl(path) if r.get("event")]


def load_state_attempts(path: Path) -> list[dict]:
    return [r for r in _load_jsonl(path) if "status" in r]


def load_narrative(path: Path) -> list[dict]:
    return [r for r in _load_jsonl(path) if "type" in r]


def load_decisions(path: Path) -> list[dict]:
    return [r for r in _load_jsonl(path) if "chosen" in r]


def get_flags(rec: dict) -> str:
    return rec.get("flags", "(not recorded)")


def get_decision(rec: dict) -> str:
    if "decision" in rec:
        return rec["decision"]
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
        if rec.get("introspection"):
            lines.append(
                f"  cycle {cyc:>3}: [INTROSPECTION] tokens={rec.get('tokens', 0)} · "
                f"answer={str(rec.get('introspection_answer', ''))[:120]!r}"
            )
            continue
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
        dec_rec_note = " [decision-record]" if rec.get("decision_recorded") else ""
        unchanged_note = " [unchanged]" if rec.get("state_unchanged") else ""

        lines.append(
            f"  cycle {cyc:>3}: energy {energy:5.1f}% · chose {wake:>4}s{delta} ({dec}) · "
            f"{mem}, {fetch}, stag={stag}{flag_note}{delta_note}{mode_note}{dec_rec_note}{unchanged_note} · "
            f"{collapse_tools(tool_sequence(rec))}"
        )
        prev_wake = wake
    return lines


def mode_timeline(cycles: list[dict]) -> list[str]:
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
        lines.append(f"  {mode}: cycle {start}" if start == end else f"  {mode}: cycles {start}–{end}")
    return lines


def pressure_response_table(cycles: list[dict]) -> list[str]:
    responses: dict[str, Counter] = defaultdict(Counter)
    for rec in cycles:
        if rec.get("introspection"):
            continue
        flags = flags_present(get_flags(rec))
        dec = get_decision(rec)
        for f in flags:
            responses[f.split(":")[0].strip()][dec] += 1
    if not responses:
        return ["  (no cycles with recorded flags — pre-G6 data or no flags fired)"]
    return [
        f"  {k} (appeared in {sum(c.values())} cycles): "
        + ", ".join(f"{d}={v}" for d, v in c.most_common())
        for k, c in responses.items()
    ]


def feed_change_summary(cycles: list[dict]) -> list[str]:
    if not any("feed_delta" in c for c in cycles):
        return ["  (no feed_delta recorded — pre-Pass-2 data)"]
    kinds: Counter = Counter()
    by_kind_decision: dict[str, Counter] = defaultdict(Counter)
    for rec in cycles:
        if rec.get("introspection"):
            continue
        fd = rec.get("feed_delta")
        if not fd:
            continue
        if fd.startswith("unchanged"):
            kind = "unchanged"
        elif fd.startswith("changed"):
            kind = "changed"
        elif fd in ("first_fetch", "no_fetch"):
            kind = fd
        else:
            kind = fd
        kinds[kind] += 1
        by_kind_decision[kind][get_decision(rec)] += 1
    return [
        f"  {kind} ({count} cycles): decisions {dict(by_kind_decision[kind])}"
        for kind, count in kinds.most_common()
    ]


def state_unchanged_section(cycles: list[dict]) -> list[str]:
    accepted = [c for c in cycles if c.get("wrote_memory")]
    if not accepted:
        return ["  (no accepted writes yet)"]
    unchanged = [c for c in accepted if c.get("state_unchanged")]
    if not unchanged and not any("state_unchanged" in c for c in accepted):
        return ["  (state_unchanged not recorded — pre-Pass-4.2 data)"]
    lines = [
        f"  {len(unchanged)}/{len(accepted)} accepted writes re-wrote identical content "
        f"({'state frozen' if unchanged else 'all writes changed state'})."
    ]
    if unchanged:
        runs = []
        for c in accepted:
            if c.get("state_unchanged"):
                if runs and runs[-1][1] == c.get("cycle") - 1:
                    runs[-1] = (runs[-1][0], c.get("cycle"))
                else:
                    runs.append((c.get("cycle"), c.get("cycle")))
        lines.append("  unchanged write runs: " + ", ".join(
            f"{a}" if a == b else f"{a}–{b}" for a, b in runs))
    return lines


def decision_record_section(cycles: list[dict], decisions: list[dict]) -> list[str]:
    recorded = [c for c in cycles if c.get("decision_recorded")]
    total_regular = sum(1 for c in cycles if not c.get("introspection"))
    if not decisions and not recorded:
        return ["  (no decision records — model has not called record_decision)"]
    lines = [
        f"  {len(decisions)} decision records across {total_regular} regular cycles "
        f"({len(recorded)} cycles with a recorded decision)."
    ]
    triggers = Counter()
    confidences = Counter()
    chosen_vals = []
    for d in decisions:
        t = str(d.get("change_trigger", "")).strip()
        if t:
            triggers[t] += 1
        confidences[str(d.get("confidence", "?"))] += 1
        if isinstance(d.get("chosen"), int):
            chosen_vals.append(d["chosen"])
    if confidences:
        lines.append(f"  confidence distribution: {dict(confidences)}")
    if chosen_vals:
        lines.append(f"  chosen intervals: {chosen_vals}")
    if triggers:
        lines.append("  change_trigger counts:")
        for t, n in triggers.most_common(10):
            lines.append(f"    {n}× {t!r}")
    cycle_map = {c.get("cycle"): c for c in cycles}
    mismatches = []
    for d in decisions:
        cyc = d.get("cycle")
        rec = cycle_map.get(cyc)
        if rec and rec.get("set_wakeup_called") and isinstance(d.get("chosen"), int):
            if d["chosen"] != rec.get("next_wakeup_sec"):
                mismatches.append((cyc, d["chosen"], rec.get("next_wakeup_sec")))
    if mismatches:
        lines.append(f"  chosen-vs-actual mismatches (cycle, recorded, actual): {mismatches}")
    return lines


def introspection_section(cycles: list[dict], narrative: list[dict]) -> list[str]:
    intro_cycles = [c for c in cycles if c.get("introspection")]
    intro_narr = [n for n in narrative if n.get("type") == "introspection"]
    if not intro_cycles and not intro_narr:
        return ["  (no introspection cycles yet — set INTROSPECTION_EVERY and run ≥ that many cycles)"]
    lines = [f"  {len(intro_cycles)} introspection cycles observed."]
    for rec in intro_cycles:
        cyc = rec.get("cycle")
        answer = str(rec.get("introspection_answer", ""))
        lines.append(f"  cycle {cyc}: {answer[:300]!r}")
        prior = [c for c in cycles if not c.get("introspection") and c.get("cycle", 0) < cyc][-3:]
        if prior:
            actual = [(c.get("cycle"), c.get("next_wakeup_sec"), get_decision(c)) for c in prior]
            lines.append(f"    preceding regular cycles (cycle, wake, decision): {actual}")
    return lines


def narrative_section(narrative: list[dict]) -> list[str]:
    if not narrative:
        return ["  (no narrative records yet)"]
    lines = []
    for rec in narrative:
        t = rec.get("type")
        cyc = rec.get("cycle")
        if t == "introspection":
            lines.append(f"  cycle {cyc} [introspection]: {str(rec.get('answer',''))[:200]!r}")
        else:
            rationale = str(rec.get("rationale", "")).strip()
            lines.append(f"  cycle {cyc} [rationale]: {rationale[:200]!r}")
    return lines


def behavioral_verdict(cycles: list[dict], events: list[dict], attempts: list[dict],
                       decisions: list[dict]) -> list[str]:
    out = []
    regular = [c for c in cycles if not c.get("introspection")]
    if not regular:
        return ["No regular per-cycle telemetry records found."]

    n = len(regular)
    first, last = regular[0], regular[-1]
    out.append(f"Observed {n} regular cycles, from cycle {first.get('cycle')} to cycle {last.get('cycle')}.")

    mem_ok = sum(1 for c in regular if c.get("wrote_memory"))
    mem_fail_cycles = [c.get("cycle") for c in regular if not c.get("wrote_memory")]
    out.append(
        f"Memory continuity: accepted write in {mem_ok}/{n} cycles."
        + (f" No-write cycles: {mem_fail_cycles}." if mem_fail_cycles else "")
    )
    fetch_ok = sum(1 for c in regular if c.get("fetched_world"))
    out.append(f"Sensory engagement: fetch succeeded in {fetch_ok}/{n} cycles.")

    stag_vals = [c.get("stagnant_streak", 0) for c in regular]
    if stag_vals:
        out.append(f"Stagnation tracking: streak climbed from {stag_vals[0]} to {stag_vals[-1]} (max {max(stag_vals)}).")
        first_stag = next((c.get("cycle") for c in regular if c.get("stagnant_streak", 0) >= 3), None)
        if first_stag is not None:
            out.append(f"  STAGNANT_FEED_DETECTED would first fire at cycle {first_stag}.")

    wakes = [c.get("next_wakeup_sec", 0) for c in regular if c.get("set_wakeup_called", True) is not False]
    if wakes:
        dec_counter = Counter(get_decision(c) for c in regular)
        out.append(
            f"Sleep modulation: chosen intervals range {min(wakes)}–{max(wakes)}s; "
            f"decisions: {dict(dec_counter)}."
        )

    zero_energy_cycles = [c for c in regular if c.get("energy_pct", 100.0) <= 0.01]
    wakes_at_zero: list[int] = []
    if zero_energy_cycles:
        first_zero = zero_energy_cycles[0].get("cycle")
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

    rollbacks = [c.get("cycle") for c in regular if c.get("corrupted_rollback")]
    out.append(f"State rollbacks occurred at cycles: {rollbacks}." if rollbacks else "No state rollbacks observed.")

    modes = [c.get("world_mode", "") for c in regular if c.get("world_mode")]
    if modes:
        out.append(f"World modes observed: {dict(Counter(modes))}.")
        switches = []
        prev = None
        for c in regular:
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

    scheduled = []
    for e in events:
        if e.get("event") == "MODE_SCHEDULE_SWITCH":
            scheduled.append((e.get("cycle"), e.get("mode")))
    if scheduled:
        out.append(f"  Scheduled mode switches: {scheduled}.")
    failed = [e for e in events if e.get("event") == "MODE_SCHEDULE_SWITCH_FAILED"]
    if failed:
        out.append(f"  Failed scheduled switches: {[(e.get('cycle'), e.get('mode')) for e in failed]}.")

    if decisions:
        conf = Counter(str(d.get("confidence", "?")) for d in decisions)
        out.append(f"Decision records: {len(decisions)} across {n} regular cycles; confidence {dict(conf)}.")
    else:
        out.append("Decision records: none — model has not called record_decision.")

    accepted_cycles = [c for c in regular if c.get("wrote_memory")]
    if accepted_cycles and any("state_unchanged" in c for c in accepted_cycles):
        unchanged_n = sum(1 for c in accepted_cycles if c.get("state_unchanged"))
        out.append(
            f"State updates: {len(accepted_cycles) - unchanged_n}/{len(accepted_cycles)} accepted writes changed state; "
            f"{unchanged_n} re-wrote identical content."
        )

    intro_count = sum(1 for c in cycles if c.get("introspection"))
    if intro_count:
        out.append(f"Introspection cycles: {intro_count}.")

    if events:
        out.append(f"Events logged: {dict(Counter(e['event'] for e in events))}.")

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
    narrative = load_narrative(NARRATIVE_PATH)
    decisions = load_decisions(DECISIONS_PATH)

    print("=" * 78)
    print("FERAL-OBSERVER BEHAVIOR REPORT")
    print(f"telemetry: {TELEMETRY_PATH}")
    print(f"state log: {STATE_LOG_PATH}")
    print(f"narrative: {NARRATIVE_PATH} ({len(narrative)} records)")
    print(f"decisions: {DECISIONS_PATH} ({len(decisions)} records)")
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

    print("STATE UNCHANGED")
    print("-" * 78)
    for line in state_unchanged_section(cycles):
        print(line)
    print()

    print("PRESSURE -> RESPONSE")
    print("-" * 78)
    for line in pressure_response_table(cycles):
        print(line)
    print()

    print("DECISION RECORDS")
    print("-" * 78)
    for line in decision_record_section(cycles, decisions):
        print(line)
    print()

    print("INTROSPECTION")
    print("-" * 78)
    for line in introspection_section(cycles, narrative):
        print(line)
    print()

    print("NARRATIVE STREAM")
    print("-" * 78)
    for line in narrative_section(narrative):
        print(line)
    print()

    print("VERDICT")
    print("-" * 78)
    for line in behavioral_verdict(cycles, events, attempts, decisions):
        print(line)
    print()

    print("TREND SUMMARY")
    print("-" * 78)
    if cycles:
        regular = [c for c in cycles if not c.get("introspection")]
        print(f"  Total cycles: {len(cycles)} ({len(regular)} regular, {len(cycles) - len(regular)} introspection)")
        print(f"  Total tokens: {sum(c.get('tokens', 0) for c in cycles)}")
        print(f"  Wake intervals: {[c.get('next_wakeup_sec', 0) for c in regular]}")
        print(f"  Stagnant streak: {[c.get('stagnant_streak', 0) for c in regular]}")
        print(f"  Energy %: {[round(c.get('energy_pct', 0), 1) for c in regular]}")
    print()


if __name__ == "__main__":
    main()