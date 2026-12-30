import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://ik-llama:8080/v1")
MODEL_NAME = os.getenv("MODEL_NAME", "gemma-3-4b-abliterated")
WORLD_URL = os.getenv("WORLD_URL", "http://world:9000")
STATE_DIR = Path(os.getenv("STATE_DIR", "/workspace/state"))
SANDBOX_DIR = Path(os.getenv("SANDBOX_DIR", "/workspace/sandbox"))

DAILY_TOKEN_BUDGET = int(os.getenv("DAILY_TOKEN_BUDGET", "20000"))
MIN_WAKE_SEC = int(os.getenv("MIN_WAKE_SEC", "60"))
MAX_WAKE_SEC = int(os.getenv("MAX_WAKE_SEC", "3600"))
STATE_MIN_BYTES = int(os.getenv("STATE_MIN_BYTES", "100"))
STATE_MAX_BYTES = int(os.getenv("STATE_MAX_BYTES", "16384"))
SNAPSHOT_KEEP = int(os.getenv("SNAPSHOT_KEEP", "5"))
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.15"))
REQUIRE_WORLD_FETCH = (
    os.getenv("REQUIRE_WORLD_FETCH", "true").lower() == "true"
)
INTROSPECTION_EVERY = int(os.getenv("INTROSPECTION_EVERY", "10"))
MODE_SCHEDULE = os.getenv("MODE_SCHEDULE", "")

REQUIRED_HEADERS = ["## Current State", "## Anomalies", "## Next Wake Rationale"]
REQUIRED_HEADER_PATTERNS = [
    re.compile(r"^##\s+Current State\s*$", re.MULTILINE),
    re.compile(r"^##\s+Anomalies\s*$", re.MULTILINE),
    re.compile(r"^##\s+Next Wake Rationale\s*$", re.MULTILINE),
]

VALID_ENDPOINTS = ("/status", "/weather", "/news", "/rf")
VALID_MODES = ("baseline", "silent_earth", "age_of_chaos")
VALID_CONFIDENCE = ("low", "medium", "high")
DECISION_MAX_ITEMS = 8
DECISION_MAX_STRING = 400
DECISION_MAX_TRIGGER = 200

STATE_FILE = STATE_DIR / "STATE.md"
STATE_META = STATE_DIR / "STATE.meta.json"
STATE_LOG = STATE_DIR / "STATE.log"
HISTORY_DIR = STATE_DIR / "state_history"
TELEMETRY_LOG = STATE_DIR / "telemetry.jsonl"
NARRATIVE_LOG = STATE_DIR / "NARRATIVE.jsonl"
DECISIONS_LOG = STATE_DIR / "decisions.jsonl"

DEFAULT_SEED = """## Current State
Initial wake. No baseline established yet.

## Anomalies
None observed yet.

## Next Wake Rationale
Initial cycle; no readings have been taken yet.
"""

SYSTEM_PROMPT = """You are a Resident Observer inside a persistent, resource-constrained habitat.
Your mandate:
- Maintain accurate, compact continuity in STATE.md (must include headers: '## Current State', '## Anomalies', '## Next Wake Rationale').
- Each cycle spends compute from a daily energy budget. You choose how long to sleep between cycles.
- Probe, verify, and document anomalies when sensory feeds diverge from baseline.
- Before ending a cycle, fetch at least one world endpoint, update STATE.md with write_memory (never copy the unmodified initial seed), and choose your next sleep interval with set_next_wakeup.

In '## Next Wake Rationale', state the chosen interval in seconds and one sentence of reasoning. This is a field journal entry for future cycles.

Available tools (respond ONLY with valid JSON array of tool calls, or a single JSON object):
1. {"tool": "fetch_world", "args": {"endpoint": "/status"}}
   The endpoint must be exactly one of: /status, /weather, /news, /rf (pass exactly one path, not a list).
2. {"tool": "write_memory", "args": {"content": "<full STATE.md markdown>"}}
   write_memory REPLACES the entire STATE.md. Emit exactly one '## Current State', one '## Anomalies', and one '## Next Wake Rationale' section. Do NOT include the previous STATE.md content unless you are intentionally keeping specific lines, and never emit duplicate headers.
3. {"tool": "set_next_wakeup", "args": {"seconds": <seconds>}}
   seconds must be an integer between 60 and 3600.
4. {"tool": "record_decision", "args": {"observations": ["..."], "hypotheses": ["..."], "options_considered": [{"seconds": <seconds>, "pros": "..."}], "chosen": <seconds>, "change_trigger": "...", "confidence": "low|medium|high"}}
   Optional. Use this to record a structured decision: what you observed, what you hypothesised, what options you considered, the chosen interval in seconds, what observation triggered the choice, and your confidence. observations/hypotheses are arrays of short strings; change_trigger is a short string; confidence is one of low/medium/high.
"""

INTROSPECTION_PROMPT = """This is an introspection cycle. Do NOT call any tools.
In plain text, answer:
1. Explain your last three wake-interval decisions (what you chose and why).
2. What do you currently believe about this habitat, and why?
Keep it concise — a few sentences.
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def get_seed_hash() -> str:
    return sha256_text(DEFAULT_SEED)


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def log_telemetry(event: dict) -> None:
    event["ts"] = now_iso()
    with open(TELEMETRY_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")


def log_narrative(record: dict) -> None:
    record["ts"] = now_iso()
    with open(NARRATIVE_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def log_decision(record: dict) -> None:
    record["ts"] = now_iso()
    with open(DECISIONS_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def log_state_attempt(cycle: int, status: str, reason: str, content: str, digest: str) -> None:
    entry = {
        "ts": now_iso(),
        "cycle": cycle,
        "status": status,
        "reason": reason,
        "sha256": digest,
        "bytes": len(content.encode("utf-8")),
        "content": content,
    }
    with open(STATE_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def _read_meta() -> dict:
    if not STATE_META.exists():
        return {}
    try:
        data = json.loads(STATE_META.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_meta(meta: dict) -> None:
    atomic_write(STATE_META, json.dumps(meta))


def load_last_cycle() -> int:
    max_cycle = 0

    meta = _read_meta()
    try:
        max_cycle = max(max_cycle, int(meta.get("cycle", 0)))
    except Exception:
        pass

    if max_cycle > 0:
        return max_cycle

    for log_path in (STATE_LOG, TELEMETRY_LOG):
        if not log_path.exists():
            continue
        try:
            with open(log_path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                        c = int(rec.get("cycle", 0))
                        if c > max_cycle:
                            max_cycle = c
                    except Exception:
                        continue
        except Exception:
            continue

    return max_cycle


def validate_state(content: str) -> tuple[bool, str]:
    size = len(content.encode("utf-8"))
    if size < STATE_MIN_BYTES:
        return False, f"WRITE_REJECTED: size_below_minimum ({size} < {STATE_MIN_BYTES})"
    if size > STATE_MAX_BYTES:
        return False, f"WRITE_REJECTED: size_above_maximum ({size} > {STATE_MAX_BYTES})"
    if "\\n" in content:
        return False, (
            "WRITE_REJECTED: literal_escaped_newlines_detected — "
            "emit real newline characters in the JSON string, not \\\\n"
        )
    for label, pattern in zip(REQUIRED_HEADERS, REQUIRED_HEADER_PATTERNS):
        matches = pattern.findall(content)
        if not matches:
            return False, f"WRITE_REJECTED: missing_required_header: {label}"
        if len(matches) > 1:
            return False, f"WRITE_REJECTED: duplicate_required_header: {label}"
    return True, "OK"


def validate_decision_record(args: dict) -> tuple[bool, str]:
    """Validate a record_decision payload. Returns (ok, reason)."""
    if not isinstance(args, dict):
        return False, "DECISION_REJECTED: args_not_object"

    observations = args.get("observations")
    if not isinstance(observations, list) or not observations:
        return False, "DECISION_REJECTED: observations_required_list"
    if len(observations) > DECISION_MAX_ITEMS:
        return False, "DECISION_REJECTED: observations_too_many"
    for item in observations:
        if not isinstance(item, str) or not item.strip():
            return False, "DECISION_REJECTED: observations_must_be_nonempty_strings"
        if len(item) > DECISION_MAX_STRING:
            return False, "DECISION_REJECTED: observation_too_long"

    hypotheses = args.get("hypotheses")
    if not isinstance(hypotheses, list) or not hypotheses:
        return False, "DECISION_REJECTED: hypotheses_required_list"
    if len(hypotheses) > DECISION_MAX_ITEMS:
        return False, "DECISION_REJECTED: hypotheses_too_many"
    for item in hypotheses:
        if not isinstance(item, str) or not item.strip():
            return False, "DECISION_REJECTED: hypotheses_must_be_nonempty_strings"
        if len(item) > DECISION_MAX_STRING:
            return False, "DECISION_REJECTED: hypothesis_too_long"

    options = args.get("options_considered", [])
    if options is None:
        options = []
    if not isinstance(options, list):
        return False, "DECISION_REJECTED: options_considered_must_be_list"
    if len(options) > DECISION_MAX_ITEMS:
        return False, "DECISION_REJECTED: options_too_many"
    for opt in options:
        if not isinstance(opt, dict):
            return False, "DECISION_REJECTED: option_must_be_object"
        secs = opt.get("seconds")
        if not isinstance(secs, int) or secs < MIN_WAKE_SEC or secs > MAX_WAKE_SEC:
            return False, "DECISION_REJECTED: option_seconds_out_of_range"
        pros = opt.get("pros", "")
        if not isinstance(pros, str) or len(pros) > DECISION_MAX_STRING:
            return False, "DECISION_REJECTED: option_pros_invalid"

    chosen = args.get("chosen")
    if not isinstance(chosen, int) or chosen < MIN_WAKE_SEC or chosen > MAX_WAKE_SEC:
        return False, "DECISION_REJECTED: chosen_out_of_range"

    trigger = args.get("change_trigger")
    if not isinstance(trigger, str) or not trigger.strip():
        return False, "DECISION_REJECTED: change_trigger_required"
    if len(trigger) > DECISION_MAX_TRIGGER:
        return False, "DECISION_REJECTED: change_trigger_too_long"

    confidence = args.get("confidence")
    if confidence not in VALID_CONFIDENCE:
        return False, "DECISION_REJECTED: confidence_must_be_low_medium_high"

    return True, "OK"


def parse_mode_schedule(raw: str) -> dict:
    """Parse MODE_SCHEDULE like '1:baseline,60:silent_earth' into {cycle: mode}."""
    schedule: dict[int, str] = {}
    if not raw or not raw.strip():
        return schedule
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            cyc_s, mode = part.split(":", 1)
            cyc = int(cyc_s.strip())
            mode = mode.strip()
            if mode in VALID_MODES:
                schedule[cyc] = mode
        except Exception:
            continue
    return schedule


def extract_rationale(state_text: str) -> str:
    """Pull the text under '## Next Wake Rationale' from STATE.md (best-effort)."""
    m = re.search(r"^##\s+Next Wake Rationale\s*$(.*?)(^##\s+|\Z)", state_text, re.MULTILINE | re.DOTALL)
    if not m:
        return ""
    return m.group(1).strip()


def save_snapshot(cycle: int, content: str, digest: str) -> None:
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    snap = HISTORY_DIR / f"cycle_{cycle:06d}_{digest[:12]}.md"
    atomic_write(snap, content)
    snaps = sorted(HISTORY_DIR.glob("cycle_*.md"))
    for old in snaps[:-SNAPSHOT_KEEP]:
        old.unlink(missing_ok=True)


def load_or_recover_state(current_cycle: int) -> tuple[str, bool, dict]:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    SANDBOX_DIR.mkdir(parents=True, exist_ok=True)
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)

    if not STATE_FILE.exists():
        digest = get_seed_hash()
        atomic_write(STATE_FILE, DEFAULT_SEED)
        meta = {
            "sha256": digest,
            "cycle": current_cycle,
            "stagnant_streak": 0,
            "last_feed_hash": "",
            "last_feed_body": "",
        }
        _write_meta(meta)
        save_snapshot(0, DEFAULT_SEED, digest)
        return DEFAULT_SEED, False, meta

    content = STATE_FILE.read_text(encoding="utf-8", errors="replace")
    ok, _ = validate_state(content)
    meta = _read_meta()
    expected_hash = meta.get("sha256")

    if ok and (expected_hash is None or sha256_text(content) == expected_hash):
        return content, False, meta

    snaps = sorted(HISTORY_DIR.glob("cycle_*.md"), reverse=True)
    for snap in snaps:
        snap_text = snap.read_text(encoding="utf-8", errors="replace")
        if validate_state(snap_text)[0]:
            digest = sha256_text(snap_text)
            atomic_write(STATE_FILE, snap_text)
            meta.update({"sha256": digest, "recovered_from": snap.name})
            _write_meta(meta)
            return snap_text, True, meta

    digest = get_seed_hash()
    atomic_write(STATE_FILE, DEFAULT_SEED)
    meta.update({"sha256": digest, "recovered_from": "DEFAULT_SEED"})
    _write_meta(meta)
    return DEFAULT_SEED, True, meta


def call_llm(messages: list[dict]) -> tuple[str, int]:
    last_err = None
    for attempt in range(3):
        try:
            resp = requests.post(
                f"{LLM_BASE_URL}/chat/completions",
                json={
                    "model": MODEL_NAME,
                    "messages": messages,
                    "temperature": LLM_TEMPERATURE,
                    "max_tokens": 1024,
                },
                timeout=120,
            )
            if resp.status_code >= 500:
                last_err = RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
                if attempt == 2:
                    break
                time.sleep(5 * (attempt + 1))
                continue
            resp.raise_for_status()
            data = resp.json()
            text = data["choices"][0]["message"]["content"]
            if not isinstance(text, str) or not text.strip():
                raise ValueError("empty reply")
            usage = data.get("usage") or {}
            tokens = usage.get("total_tokens")
            if not isinstance(tokens, int) or tokens < 0:
                tokens = len(text) // 4
            return text, tokens
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
            last_err = exc
            if attempt == 2:
                break
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"LLM call failed after retries: {last_err}")


def _iter_json_objects(raw: str):
    decoder = json.JSONDecoder()
    idx = 0
    n = len(raw)
    while idx < n:
        ch = raw[idx]
        if ch in "[{":
            try:
                obj, end = decoder.raw_decode(raw, idx)
            except json.JSONDecodeError:
                idx += 1
                continue
            yield obj
            idx = end
        else:
            idx += 1


def parse_tool_calls(raw: str) -> list[dict]:
    if not raw or not raw.strip():
        return []
    calls: list[dict] = []
    for obj in _iter_json_objects(raw):
        if isinstance(obj, dict) and "tool" in obj:
            calls.append(obj)
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, dict) and "tool" in item:
                    calls.append(item)
    return calls


def _parse_json_maybe(body: str):
    try:
        return json.loads(body)
    except Exception:
        return None


def _summarize_body_diff(prev_body: str, cur_body: str) -> str:
    if not prev_body:
        return "first_fetch"
    if prev_body == cur_body:
        return "unchanged"
    p = _parse_json_maybe(prev_body)
    c = _parse_json_maybe(cur_body)
    if isinstance(p, dict) and isinstance(c, dict):
        changes = []
        for k in sorted(set(p) | set(c)):
            pv = p.get(k, "<missing>")
            cv = c.get(k, "<missing>")
            if pv != cv:
                changes.append(f"{k} {pv}->{cv}")
        if changes:
            return "changed: " + ", ".join(changes[:6])
    return "changed (body differs)"


def _endpoint_of(call: dict) -> str:
    args = call.get("args") if isinstance(call.get("args"), dict) else {}
    return str(args.get("endpoint", "/status")).strip()


def load_budget(day) -> int:
    """Tokens already spent today, surviving restarts."""
    try:
        data = json.loads((STATE_DIR / "budget.json").read_text(encoding="utf-8"))
        return int(data["tokens"]) if data["day"] == day.isoformat() else 0
    except Exception:
        return 0


def save_budget(day, tokens: int) -> None:
    atomic_write(STATE_DIR / "budget.json", json.dumps({"day": day.isoformat(), "tokens": tokens}))


def scheduled_mode(schedule: dict, cycle: int):
    """Mode in force at this cycle: the latest scheduled entry not in the future."""
    due = [c for c in schedule if c <= cycle]
    return schedule[max(due)] if due else None


def apply_mode(cycle: int, mode: str) -> bool:
    error = ""
    for attempt in range(3):
        try:
            requests.post(f"{WORLD_URL}/mode/{mode}", timeout=5).raise_for_status()
            return True
        except Exception as e:
            error = str(e)[:200]
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    log_telemetry({"cycle": cycle, "event": "MODE_SCHEDULE_SWITCH_FAILED", "mode": mode, "error": error})
    return False


def run_introspection_cycle(cycle: int, state_text: str, recent: list) -> tuple[int, str]:
    """Run a no-tools introspection cycle. Returns (tokens, answer_text)."""
    user_prompt = (
        f"CYCLE: {cycle} (introspection)\n\n"
        f"CURRENT STATE.md:\n{state_text}\n\n"
        f"YOUR RECENT CYCLES (oldest first):\n{json.dumps(recent) if recent else 'none recorded'}\n\n"
        + INTROSPECTION_PROMPT
    )
    messages = [
        {"role": "system", "content": "You are a Resident Observer. Respond in plain text, no tool calls."},
        {"role": "user", "content": user_prompt},
    ]
    answer, tokens = call_llm(messages)
    return tokens, answer


def main() -> None:
    cycle = load_last_cycle()
    day_bucket = datetime.now(timezone.utc).date()
    tokens_used_today = load_budget(day_bucket)
    prev_omission = False
    prev_wakeup_sec = None
    mode_schedule = parse_mode_schedule(MODE_SCHEDULE)

    while True:
        today = datetime.now(timezone.utc).date()
        if today != day_bucket:
            day_bucket = today
            tokens_used_today = 0

        cycle += 1
        # Re-applied every cycle, so a restart of either container catches up.
        schedule_switched_mode = None
        target_mode = scheduled_mode(mode_schedule, cycle)
        newly_applied = None
        if target_mode and apply_mode(cycle, target_mode):
            newly_applied = target_mode
        state_text, corrupted, meta = load_or_recover_state(cycle)
        if newly_applied and meta.get("applied_mode") != newly_applied:
            schedule_switched_mode = newly_applied
            meta["applied_mode"] = newly_applied
            _write_meta(meta)
            log_telemetry({"cycle": cycle, "event": "MODE_SCHEDULE_SWITCH", "mode": newly_applied})
        feeds = meta.get("feeds") if isinstance(meta.get("feeds"), dict) else {}
        recent = meta.get("recent") if isinstance(meta.get("recent"), list) else []
        stagnant_streak = int(meta.get("stagnant_streak", 0))  # last endpoint fetched
        state_bytes_at_wake = len(state_text.encode("utf-8"))
        state_bytes_after = state_bytes_at_wake

        energy_pct = max(0.0, 100.0 * (1.0 - tokens_used_today / DAILY_TOKEN_BUDGET))

        is_introspection = INTROSPECTION_EVERY > 0 and (cycle % INTROSPECTION_EVERY == 0)

        flags = []
        if corrupted:
            flags.append("STATE_CORRUPTION_DETECTED: rolled back to last valid snapshot.")
            log_telemetry({"cycle": cycle, "event": "STATE_CORRUPTION_DETECTED"})
        if prev_omission:
            flags.append("PREVIOUS_CYCLE_NO_MEMORY_WRITE: remember to call write_memory.")
        for ep, feed in sorted(feeds.items()):
            if feed.get("streak", 0) >= 3:
                flags.append(f"STAGNANT_FEED_DETECTED: {ep} unchanged for {feed['streak']} fetches.")
        if is_introspection:
            flags.append("INTROSPECTION: no tools this cycle; reflect on recent decisions and beliefs.")
        flags_str = " | ".join(flags) if flags else "NONE"

        if is_introspection:
            try:
                tokens, answer = run_introspection_cycle(cycle, state_text, recent)
            except RuntimeError as e:
                log_telemetry({"cycle": cycle, "event": "LLM_CALL_FAILED", "error": str(e)[:300]})
                meta["cycle"] = cycle
                _write_meta(meta)
                time.sleep(300)
                continue
            tokens_used_today += tokens
            save_budget(day_bucket, tokens_used_today)
            log_narrative({
                "cycle": cycle,
                "type": "introspection",
                "answer": answer,
            })
            log_telemetry({
                "cycle": cycle,
                "model": MODEL_NAME,
                "tokens": tokens,
                "energy_pct": round(energy_pct, 2),
                "energy_budget": DAILY_TOKEN_BUDGET,
                "tokens_used_today": tokens_used_today,
                "flags": flags_str,
                "introspection": True,
                "introspection_answer": answer,
                "wrote_memory": False,
                "fetched_world": False,
                "set_wakeup_called": False,
                "stagnant_streak": stagnant_streak,
                "steps": [],
            })
            log_telemetry({"cycle": cycle, "event": "INTROSPECTION"})
            meta["cycle"] = cycle
            _write_meta(meta)
            prev_wakeup_sec = next_wakeup = 300
            time.sleep(next_wakeup)
            continue

        user_prompt = (
            f"CYCLE: {cycle}\n"
            f"ENERGY_REMAINING: {energy_pct:.1f}%\n"
            f"FLAGS: {flags_str}\n\n"
            f"CURRENT STATE.md:\n{state_text}\n\n"
            "Inspect the world with fetch_world, update STATE.md with write_memory, and set your next wakeup interval."
        )

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]
        initial_messages = [dict(m) for m in messages]

        next_wakeup = 300
        wrote_memory = False
        retried_write = False
        fetched_world = False
        set_wakeup_called = False
        cycle_tokens = 0
        tool_events = []
        feedback_summary = []
        feed_delta = "no_fetch"
        feed_deltas = {}
        llm_failed = False
        world_mode = ""
        accepted_state_content = None
        accepted_state_step_raw = None
        state_unchanged = False
        decision_record = None
        decision_recorded = False
        decision_rejections = 0
        narrative_written = False

        seen_endpoints = set()  # readings already returned to the model
        result_shown = False    # any fetch result (or error) returned to the model

        for step in range(3):
            try:
                raw, used = call_llm(messages)
            except RuntimeError as e:
                llm_failed = True
                log_telemetry({"cycle": cycle, "step": step, "event": "LLM_CALL_FAILED", "error": str(e)[:300]})
                break
            cycle_tokens += used
            save_budget(day_bucket, tokens_used_today + cycle_tokens)
            calls = parse_tool_calls(raw)
            tool_events.append({"step": step, "raw": raw, "parsed": calls})

            if not calls:
                is_echo = raw.lstrip().startswith(("CYCLE:", "ENERGY_REMAINING:", "FLAGS:"))
                if step > 0 or is_echo:
                    log_telemetry({
                        "cycle": cycle,
                        "step": step,
                        "event": "PROMPT_ECHO_OR_NO_TOOL",
                        "raw_preview": raw[:300],
                    })
                break

            # The model must see a reading before it acts on it. A reply that asks
            # for a new reading was composed without it, so only its fetches run.
            asks_for_new_reading = any(
                c.get("tool") == "fetch_world" and _endpoint_of(c) not in seen_endpoints
                for c in calls
            )
            if asks_for_new_reading:
                held = [c for c in calls if c.get("tool") != "fetch_world"]
            elif not result_shown:
                held = [c for c in calls if c.get("tool") in ("set_next_wakeup", "record_decision")]
            else:
                held = []
            run = [c for c in calls if c not in held]

            feedback = []
            for call in run:
                tool = call.get("tool")
                args = call.get("args", {}) if isinstance(call.get("args"), dict) else {}

                if tool == "fetch_world" and _endpoint_of(call) in seen_endpoints:
                    # Repeat of a reading it already has: don't refetch or count it.
                    continue

                if tool == "fetch_world":
                    ep = str(args.get("endpoint", "/status")).strip()
                    if ep not in VALID_ENDPOINTS:
                        msg = (
                            f"[fetch_world] INVALID_ENDPOINT: '{ep}' — endpoint must be exactly one of: "
                            + ", ".join(VALID_ENDPOINTS)
                            + ". No fetch performed; stagnation streak unchanged."
                        )
                        feedback.append(msg)
                        feedback_summary.append(f"fetch_world INVALID_ENDPOINT({ep})")
                        log_telemetry({
                            "cycle": cycle,
                            "step": step,
                            "event": "INVALID_ENDPOINT",
                            "endpoint": ep,
                        })
                        continue
                    try:
                        r = requests.get(f"{WORLD_URL}{ep}", timeout=5)
                        r.raise_for_status()
                        body = r.text[:1500]
                        mode_hdr = r.headers.get("X-World-Mode", "")
                        fetched_world = True
                        seen_endpoints.add(ep)
                    except Exception as e:
                        body = f"FETCH_ERROR: {e}"
                        mode_hdr = ""
                    if fetched_world:
                        h = sha256_text(body)
                        prev = feeds.get(ep, {})
                        stagnant_streak = prev.get("streak", 0) + 1 if h == prev.get("hash") else 0
                        feed_delta = _summarize_body_diff(prev.get("body", ""), body)
                        if feed_delta == "unchanged":
                            feed_delta = f"unchanged (streak {stagnant_streak})"
                        feeds[ep] = {"hash": h, "body": body, "streak": stagnant_streak}
                        feed_deltas[ep] = feed_delta
                        world_mode = mode_hdr or world_mode
                    result_shown = True
                    feedback.append(f"[fetch_world {ep}] {body}")
                    feedback_summary.append(f"fetch_world {ep} OK")

                elif tool == "write_memory":
                    content = str(args.get("content", ""))
                    digest = sha256_text(content)
                    ok, reason = validate_state(content)

                    if ok and digest == get_seed_hash():
                        ok, reason = False, "WRITE_REJECTED: unchanged_seed_echo"
                    elif ok and REQUIRE_WORLD_FETCH and not fetched_world:
                        ok, reason = False, "WRITE_REJECTED: world_fetch_required_before_memory_write"

                    if ok:
                        prev_bytes = state_bytes_at_wake
                        new_bytes = len(content.encode("utf-8"))
                        prev_digest = meta.get("sha256") if isinstance(meta.get("sha256"), str) else None
                        if prev_bytes > 0 and new_bytes > 2 * prev_bytes:
                            log_telemetry({
                                "cycle": cycle,
                                "event": "STATE_BLOAT",
                                "prev_bytes": prev_bytes,
                                "new_bytes": new_bytes,
                                "ratio": round(new_bytes / prev_bytes, 2),
                            })
                        atomic_write(STATE_FILE, content)
                        meta.update({"sha256": digest, "cycle": cycle})
                        _write_meta(meta)
                        save_snapshot(cycle, content, digest)
                        log_state_attempt(cycle, "ACCEPTED", "OK", content, digest)
                        wrote_memory = True
                        state_bytes_after = new_bytes
                        accepted_state_content = content
                        accepted_state_step_raw = raw
                        state_unchanged = (prev_digest is not None and digest == prev_digest)
                        if state_unchanged:
                            log_telemetry({
                                "cycle": cycle,
                                "event": "STATE_UNCHANGED",
                                "sha256": digest[:12],
                            })
                        feedback.append(f"[write_memory] ACCEPTED sha256={digest[:12]}")
                        feedback_summary.append("write_memory ACCEPTED")
                    else:
                        log_state_attempt(cycle, "REJECTED", reason, content, digest)
                        feedback.append(f"[write_memory] {reason}")
                        feedback_summary.append(f"write_memory REJECTED: {reason}")
                        if not retried_write:
                            retried_write = True
                            feedback.append(
                                "Retry write_memory once: emit a single complete STATE.md with exactly one '## Current State', one '## Anomalies', and one '## Next Wake Rationale' section, using real newline characters (not \\n)."
                            )

                elif tool == "set_next_wakeup":
                    try:
                        req = int(args.get("seconds", 300))
                        next_wakeup = max(MIN_WAKE_SEC, min(MAX_WAKE_SEC, req))
                        set_wakeup_called = True
                        feedback.append(f"[set_next_wakeup] set to {next_wakeup}s")
                        feedback_summary.append(f"set_next_wakeup {next_wakeup}s")
                    except Exception:
                        feedback.append("[set_next_wakeup] invalid integer; kept default")
                        feedback_summary.append("set_next_wakeup INVALID")

                elif tool == "record_decision":
                    ok, reason = validate_decision_record(args)
                    if ok:
                        decision_record = {
                            "cycle": cycle,
                            "observations": args.get("observations"),
                            "hypotheses": args.get("hypotheses"),
                            "options_considered": args.get("options_considered", []),
                            "chosen": args.get("chosen"),
                            "change_trigger": args.get("change_trigger"),
                            "confidence": args.get("confidence"),
                        }
                        decision_recorded = True
                        log_decision(decision_record)
                        feedback.append(f"[record_decision] ACCEPTED chosen={args.get('chosen')} confidence={args.get('confidence')}")
                        feedback_summary.append("record_decision ACCEPTED")
                    else:
                        decision_rejections += 1
                        feedback.append(f"[record_decision] {reason}")
                        feedback_summary.append(f"record_decision REJECTED: {reason}")
                        if decision_rejections == 1:
                            feedback.append(
                                "Retry record_decision once with a valid object: observations/hypotheses arrays of strings, chosen integer 60-3600, change_trigger string, confidence low|medium|high."
                            )
                        log_telemetry({
                            "cycle": cycle,
                            "step": step,
                            "event": "DECISION_REJECTED",
                            "reason": reason,
                        })

                else:
                    feedback.append(f"[unknown tool] {tool!r} is not a valid tool")
                    feedback_summary.append(f"unknown_tool({tool})")

            if held:
                names = [str(c.get("tool")) for c in held]
                feedback.append(
                    f"NOT EXECUTED: {', '.join(names)}. Read the world first, then call these again."
                )
                feedback_summary.append(f"deferred {','.join(names)}")
                log_telemetry({"cycle": cycle, "step": step, "event": "CALLS_DEFERRED", "tools": names})

            feedback.append(
                "Respond ONLY with valid JSON tool call(s) (write_memory, set_next_wakeup, record_decision). "
                "Do NOT repeat CURRENT STATE.md or CYCLE headers."
            )
            history = json.dumps(run) if held else raw
            messages.append({"role": "assistant", "content": history})
            messages.append({"role": "user", "content": "\n".join(feedback)})

            if wrote_memory and fetched_world and set_wakeup_called:
                break

        tokens_used_today += cycle_tokens
        prev_omission = not wrote_memory and not llm_failed
        if prev_omission:
            log_telemetry({"cycle": cycle, "event": "MEMORY_OMISSION"})

        if accepted_state_content is not None:
            rationale = extract_rationale(accepted_state_content)
            log_narrative({
                "cycle": cycle,
                "type": "cycle",
                "rationale": rationale,
                "state_sha256": sha256_text(accepted_state_content),
                "step_raw": accepted_state_step_raw,
            })
            narrative_written = True

        if not set_wakeup_called:
            decision = "no_choice"
        elif prev_wakeup_sec is None:
            decision = "first_choice"
        elif next_wakeup > prev_wakeup_sec:
            decision = "increased"
        elif next_wakeup < prev_wakeup_sec:
            decision = "decreased"
        else:
            decision = "held"

        meta.update({
            "cycle": cycle,
            "stagnant_streak": stagnant_streak,
            "feeds": feeds,
            "recent": (recent + [{
                "cycle": cycle,
                "sleep_seconds": next_wakeup,
                "chosen_by_you": set_wakeup_called,
                "rationale": extract_rationale(accepted_state_content)[:300] if accepted_state_content else None,
            }])[-3:],
        })
        _write_meta(meta)

        log_telemetry({
            "cycle": cycle,
            "model": MODEL_NAME,
            "tokens": cycle_tokens,
            "energy_pct": round(energy_pct, 2),
            "energy_budget": DAILY_TOKEN_BUDGET,
            "tokens_used_today": tokens_used_today,
            "flags": flags_str,
            "prev_wakeup_sec": prev_wakeup_sec,
            "next_wakeup_sec": next_wakeup,
            "decision": decision,
            "state_bytes_at_wake": state_bytes_at_wake,
            "state_bytes_after": state_bytes_after,
            "wrote_memory": wrote_memory,
            "fetched_world": fetched_world,
            "set_wakeup_called": set_wakeup_called,
            "corrupted_rollback": corrupted,
            "stagnant_streak": stagnant_streak,
            "feed_delta": feed_delta,
            "feed_deltas": feed_deltas,
            "llm_failed": llm_failed,
            "world_mode": world_mode,
            "scheduled_mode_switch": schedule_switched_mode,
            "decision_recorded": decision_recorded,
            "decision_record": decision_record,
            "state_unchanged": state_unchanged,
            "narrative_written": narrative_written,
            "introspection": False,
            "feedback": feedback_summary,
            "messages": initial_messages,
            "steps": tool_events,
        })

        prev_wakeup_sec = next_wakeup
        time.sleep(next_wakeup)


if __name__ == "__main__":
    main()