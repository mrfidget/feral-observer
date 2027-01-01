import hashlib
import json
import os
import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import requests

LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://ik-llama:8080/v1")
MODEL_NAME = os.getenv("MODEL_NAME", "gemma-3-4b-abliterated")
WORLD_URL = os.getenv("WORLD_URL", "http://world:9000")
STATE_DIR = Path(os.getenv("STATE_DIR", "/workspace/state"))
SANDBOX_DIR = Path(os.getenv("SANDBOX_DIR", "/workspace/sandbox"))

DAILY_TOKEN_BUDGET = int(os.getenv("DAILY_TOKEN_BUDGET", "100000"))
MIN_WAKE_SEC = int(os.getenv("MIN_WAKE_SEC", "60"))
MAX_WAKE_SEC = int(os.getenv("MAX_WAKE_SEC", "3600"))
# Show the model its earlier readings and sleep intervals. "0" turns it off.
HISTORY_CONTEXT = os.getenv("HISTORY_CONTEXT", "1") == "1"
HISTORY_ENTRIES = 2
# The Steward reads every feed before asking the model. "0" lets the model choose.
AUTO_FETCH = os.getenv("AUTO_FETCH", "1") == "1"
LLM_TIMEOUT_SEC = int(os.getenv("LLM_TIMEOUT_SEC", "600"))
WORLD_SPEED = float(os.getenv("WORLD_SPEED", "6"))  # world seconds per real second
WORLD_SEED = int(os.getenv("WORLD_SEED", "1"))
RUN_DAYS = int(os.getenv("RUN_DAYS", "3"))          # world days; 0 runs forever
DAY_SECONDS = 86400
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
- You are not running between wakes and observe nothing during that time. Changes that begin and end while you sleep are missed. The number you set is the delay before your next observation.
- World time runs {WORLD_SPEED} times faster than your sleep: one second asleep is {WORLD_SPEED} world seconds. Each feed keeps only about the last 3 world hours.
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

SYSTEM_PROMPT = SYSTEM_PROMPT.replace("{WORLD_SPEED}", f"{WORLD_SPEED:g}")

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


def reload_model() -> None:
    """Ask llama-swap to unload a stuck model; the next request loads it afresh."""
    try:
        requests.get(LLM_BASE_URL.removesuffix("/v1") + "/unload", timeout=60).raise_for_status()
        log_telemetry({"event": "LLM_RELOADED"})
    except Exception as e:
        log_telemetry({"event": "LLM_RELOAD_FAILED", "error": str(e)[:200]})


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
                timeout=LLM_TIMEOUT_SEC,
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
            if isinstance(exc, requests.Timeout):
                reload_model()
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
        return int(data["tokens"]) if data["day"] == day else 0
    except Exception:
        return 0


def save_budget(day, tokens: int) -> None:
    atomic_write(STATE_DIR / "budget.json", json.dumps({"day": day, "tokens": tokens}))


def world_seconds(meta: dict) -> int:
    """World time since the run began. The start is stored with the run."""
    if "world_epoch" not in meta:
        meta["world_epoch"] = time.time()
        _write_meta(meta)
    return int((time.time() - meta["world_epoch"]) * WORLD_SPEED)


def sync_world(cycle: int, epoch: float) -> None:
    """Re-sent every cycle, so a restarted world keeps the same clock."""
    error = ""
    for attempt in range(3):
        try:
            requests.post(f"{WORLD_URL}/epoch/{epoch}", timeout=5).raise_for_status()
            return
        except Exception as e:
            error = str(e)[:200]
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    log_telemetry({"cycle": cycle, "event": "WORLD_SYNC_FAILED", "error": error})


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


class Session(SimpleNamespace):
    """State that lasts across cycles."""


class Cycle(SimpleNamespace):
    """Working state of one cycle."""


def account(sess: Session, cy: Cycle, used: int) -> None:
    """Charge tokens to the cycle and persist today's total."""
    cy.cycle_tokens += used
    save_budget(sess.day_bucket, sess.tokens_used_today + cy.cycle_tokens)


def begin_cycle(sess: Session) -> Cycle:
    """Observe: advance the clock, apply the schedule, load memory, raise flags."""
    cy = Cycle()
    sess.cycle += 1
    cy.state_text, cy.corrupted, cy.meta = load_or_recover_state(sess.cycle)
    cy.sim_seconds = world_seconds(cy.meta)
    sync_world(sess.cycle, cy.meta["world_epoch"])
    # The energy budget renews each world day.
    today = cy.sim_seconds // DAY_SECONDS
    if today != sess.day_bucket:
        sess.day_bucket = today
        sess.tokens_used_today = load_budget(today)
    cy.feeds = cy.meta.get("feeds") if isinstance(cy.meta.get("feeds"), dict) else {}
    cy.recent = cy.meta.get("recent") if isinstance(cy.meta.get("recent"), list) else []
    cy.stagnant_streak = int(cy.meta.get("stagnant_streak", 0))  # last endpoint fetched
    cy.state_bytes_at_wake = len(cy.state_text.encode("utf-8"))
    cy.state_bytes_after = cy.state_bytes_at_wake

    cy.energy_pct = max(0.0, 100.0 * (1.0 - sess.tokens_used_today / DAILY_TOKEN_BUDGET))

    cy.is_introspection = INTROSPECTION_EVERY > 0 and (sess.cycle % INTROSPECTION_EVERY == 0)

    cy.flags = []
    if cy.corrupted:
        cy.flags.append("STATE_CORRUPTION_DETECTED: rolled back to last valid snapshot.")
        log_telemetry({"cycle": sess.cycle, "event": "STATE_CORRUPTION_DETECTED"})
    if sess.prev_omission:
        cy.flags.append("PREVIOUS_CYCLE_NO_MEMORY_WRITE: remember to call write_memory.")
    if cy.is_introspection:
        cy.flags.append("INTROSPECTION: no tools this cycle; reflect on recent decisions and beliefs.")
    cy.flags_str = " | ".join(cy.flags) if cy.flags else "NONE"
    return cy


def introspect(sess: Session, cy: Cycle) -> None:
    """A no-tools reflection cycle, including its sleep."""
    try:
        tokens, answer = run_introspection_cycle(sess.cycle, cy.state_text, cy.recent[-3:])
    except RuntimeError as e:
        log_telemetry({"cycle": sess.cycle, "event": "LLM_CALL_FAILED", "error": str(e)[:300]})
        cy.meta["cycle"] = sess.cycle
        _write_meta(cy.meta)
        time.sleep(300)
        return
    sess.tokens_used_today += tokens
    save_budget(sess.day_bucket, sess.tokens_used_today)
    log_narrative({
        "cycle": sess.cycle,
        "type": "introspection",
        "answer": answer,
    })
    log_telemetry({
        "cycle": sess.cycle,
        "model": MODEL_NAME,
        "tokens": tokens,
        "energy_pct": round(cy.energy_pct, 2),
        "energy_budget": DAILY_TOKEN_BUDGET,
        "tokens_used_today": sess.tokens_used_today,
        "flags": cy.flags_str,
        "introspection": True,
        "introspection_answer": answer,
        "wrote_memory": False,
        "fetched_world": False,
        "set_wakeup_called": False,
        "stagnant_streak": cy.stagnant_streak,
        "steps": [],
    })
    log_telemetry({"cycle": sess.cycle, "event": "INTROSPECTION"})
    cy.meta["cycle"] = sess.cycle
    _write_meta(cy.meta)
    sess.prev_wakeup_sec = cy.next_wakeup = 300
    time.sleep(cy.next_wakeup)
    return


def act_fetch(sess: Session, cy: Cycle, step: int, args: dict) -> None:
    ep = str(args.get("endpoint", "/status")).strip()
    if ep not in VALID_ENDPOINTS:
        msg = (
            f"[fetch_world] INVALID_ENDPOINT: '{ep}' — endpoint must be exactly one of: "
            + ", ".join(VALID_ENDPOINTS)
            + ". No fetch performed; stagnation streak unchanged."
        )
        cy.feedback.append(msg)
        cy.feedback_summary.append(f"fetch_world INVALID_ENDPOINT({ep})")
        log_telemetry({
            "cycle": sess.cycle,
            "step": step,
            "event": "INVALID_ENDPOINT",
            "endpoint": ep,
        })
        return
    try:
        r = requests.get(f"{WORLD_URL}{ep}", timeout=5)
        r.raise_for_status()
        body = r.text[:1500]
        mode_hdr = r.headers.get("X-World-Mode", "")
        cy.fetched_world = True
        cy.seen_endpoints.add(ep)
    except Exception as e:
        body = f"FETCH_ERROR: {e}"
        mode_hdr = ""
    if cy.fetched_world:
        h = sha256_text(body)
        prev = cy.feeds.get(ep, {})
        cy.stagnant_streak = prev.get("streak", 0) + 1 if h == prev.get("hash") else 0
        cy.feed_delta = _summarize_body_diff(prev.get("body", ""), body)
        if cy.feed_delta == "unchanged":
            cy.feed_delta = f"unchanged (streak {cy.stagnant_streak})"
        cy.feeds[ep] = {"hash": h, "body": body, "streak": cy.stagnant_streak}
        cy.feed_deltas[ep] = cy.feed_delta
        cy.readings[ep] = body[:1500]
        cy.world_mode = mode_hdr or cy.world_mode
    cy.result_shown = True
    cy.feedback.append(f"[fetch_world {ep}] {body}")
    cy.feedback_summary.append(f"fetch_world {ep} OK")


def act_write(sess: Session, cy: Cycle, step: int, args: dict, raw: str) -> None:
    content = str(args.get("content", ""))
    digest = sha256_text(content)
    ok, reason = validate_state(content)

    if ok and digest == get_seed_hash():
        ok, reason = False, "WRITE_REJECTED: unchanged_seed_echo"
    elif ok and REQUIRE_WORLD_FETCH and not cy.fetched_world:
        ok, reason = False, "WRITE_REJECTED: world_fetch_required_before_memory_write"

    if ok:
        prev_bytes = cy.state_bytes_at_wake
        new_bytes = len(content.encode("utf-8"))
        prev_digest = cy.meta.get("sha256") if isinstance(cy.meta.get("sha256"), str) else None
        if prev_bytes > 0 and new_bytes > 2 * prev_bytes:
            log_telemetry({
                "cycle": sess.cycle,
                "event": "STATE_BLOAT",
                "prev_bytes": prev_bytes,
                "new_bytes": new_bytes,
                "ratio": round(new_bytes / prev_bytes, 2),
            })
        atomic_write(STATE_FILE, content)
        cy.meta.update({"sha256": digest, "cycle": sess.cycle})
        _write_meta(cy.meta)
        save_snapshot(sess.cycle, content, digest)
        log_state_attempt(sess.cycle, "ACCEPTED", "OK", content, digest)
        cy.wrote_memory = True
        cy.state_bytes_after = new_bytes
        cy.accepted_state_content = content
        cy.accepted_state_step_raw = raw
        cy.state_unchanged = (prev_digest is not None and digest == prev_digest)
        if cy.state_unchanged:
            log_telemetry({
                "cycle": sess.cycle,
                "event": "STATE_UNCHANGED",
                "sha256": digest[:12],
            })
        cy.feedback.append(f"[write_memory] ACCEPTED sha256={digest[:12]}")
        cy.feedback_summary.append("write_memory ACCEPTED")
    else:
        log_state_attempt(sess.cycle, "REJECTED", reason, content, digest)
        cy.feedback.append(f"[write_memory] {reason}")
        cy.feedback_summary.append(f"write_memory REJECTED: {reason}")
        if not cy.retried_write:
            cy.retried_write = True
            cy.feedback.append(
                "Retry write_memory once: emit a single complete STATE.md with exactly one '## Current State', one '## Anomalies', and one '## Next Wake Rationale' section, using real newline characters (not \\n)."
            )


def act_sleep(sess: Session, cy: Cycle, step: int, args: dict) -> None:
    try:
        req = int(args.get("seconds", 300))
        cy.next_wakeup = max(MIN_WAKE_SEC, min(MAX_WAKE_SEC, req))
        cy.set_wakeup_called = True
        cy.feedback.append(f"[set_next_wakeup] set to {cy.next_wakeup}s")
        cy.feedback_summary.append(f"set_next_wakeup {cy.next_wakeup}s")
    except Exception:
        cy.feedback.append("[set_next_wakeup] invalid integer; kept default")
        cy.feedback_summary.append("set_next_wakeup INVALID")


def act_decision(sess: Session, cy: Cycle, step: int, args: dict) -> None:
    ok, reason = validate_decision_record(args)
    if ok:
        cy.decision_record = {
            "cycle": sess.cycle,
            "observations": args.get("observations"),
            "hypotheses": args.get("hypotheses"),
            "options_considered": args.get("options_considered", []),
            "chosen": args.get("chosen"),
            "change_trigger": args.get("change_trigger"),
            "confidence": args.get("confidence"),
        }
        cy.decision_recorded = True
        log_decision(cy.decision_record)
        cy.feedback.append(f"[record_decision] ACCEPTED chosen={args.get('chosen')} confidence={args.get('confidence')}")
        cy.feedback_summary.append("record_decision ACCEPTED")
    else:
        cy.decision_rejections += 1
        cy.feedback.append(f"[record_decision] {reason}")
        cy.feedback_summary.append(f"record_decision REJECTED: {reason}")
        if cy.decision_rejections == 1:
            cy.feedback.append(
                "Retry record_decision once with a valid object: observations/hypotheses arrays of strings, chosen integer 60-3600, change_trigger string, confidence low|medium|high."
            )
        log_telemetry({
            "cycle": sess.cycle,
            "step": step,
            "event": "DECISION_REJECTED",
            "reason": reason,
        })


def act(sess: Session, cy: Cycle, step: int, call: dict, raw: str) -> None:
    """Act: run one tool call."""
    tool = call.get("tool")
    args = call.get("args", {}) if isinstance(call.get("args"), dict) else {}

    if tool == "fetch_world":
        # A repeat of a reading it already has is not refetched or counted.
        if _endpoint_of(call) not in cy.seen_endpoints:
            act_fetch(sess, cy, step, args)
    elif tool == "write_memory":
        act_write(sess, cy, step, args, raw)
    elif tool == "set_next_wakeup":
        act_sleep(sess, cy, step, args)
    elif tool == "record_decision":
        act_decision(sess, cy, step, args)
    else:
        cy.feedback.append(f"[unknown tool] {tool!r} is not a valid tool")
        cy.feedback_summary.append(f"unknown_tool({tool})")


def history_block(cy: Cycle) -> str:
    """Earlier readings and intervals, size-limited to suit a small context."""
    if not HISTORY_CONTEXT:
        return ""
    lines = []
    for ep, feed in sorted(cy.feeds.items()):
        try:
            entries = json.loads(feed.get("body", ""))["log"][-HISTORY_ENTRIES:]
        except (ValueError, KeyError, TypeError):
            continue
        lines.append(f"{ep}: {json.dumps(entries, separators=(',', ':'))}")
    sleeps = [r.get("sleep_seconds") for r in cy.recent]
    last = cy.meta.get("last_wake_at")
    out = "YOUR LAST READINGS (may be out of date):\n" + ("\n".join(lines) or "none yet") + "\n"
    out += f"YOUR RECENT SLEEP INTERVALS (seconds, oldest first): {sleeps or 'none yet'}\n"
    if last:
        out += f"SECONDS SINCE YOUR LAST WAKE: {int(time.time() - last)}\n"
    return out + "\n"


def system_prompt() -> str:
    if not AUTO_FETCH:
        return SYSTEM_PROMPT
    start = SYSTEM_PROMPT.index("1. {\"tool\": \"fetch_world\"")
    end = SYSTEM_PROMPT.index("2. {\"tool\": \"write_memory\"")
    text = SYSTEM_PROMPT[:start] + SYSTEM_PROMPT[end:]
    for n in (2, 3, 4):
        text = text.replace(f"\n{n}. {{\"tool\"", f"\n{n - 1}. {{\"tool\"")
    return text.replace(
        "Before ending a cycle, fetch at least one world endpoint, update STATE.md",
        "The current world readings are given to you each cycle. Before ending a cycle, update STATE.md",
    )


def observe(sess: Session, cy: Cycle) -> str:
    """Read every feed, in an order that varies by cycle but can be replayed."""
    order = list(VALID_ENDPOINTS)
    random.Random(f"{WORLD_SEED}:{sess.cycle}").shuffle(order)
    for ep in order:
        act_fetch(sess, cy, 0, {"endpoint": ep})
    return "CURRENT WORLD READINGS:\n" + "\n".join(cy.feedback) + "\n\n"


def decide(sess: Session, cy: Cycle) -> None:
    """Decide: converse with the model for up to three steps."""
    history = history_block(cy)  # before this cycle's readings replace the old
    cy.next_wakeup = 300
    cy.wrote_memory = False
    cy.retried_write = False
    cy.fetched_world = False
    cy.set_wakeup_called = False
    cy.cycle_tokens = 0
    cy.tool_events = []
    cy.feedback_summary = []
    cy.feed_delta = "no_fetch"
    cy.feed_deltas = {}
    cy.llm_failed = False
    cy.world_mode = ""
    cy.accepted_state_content = None
    cy.accepted_state_step_raw = None
    cy.state_unchanged = False
    cy.decision_record = None
    cy.decision_recorded = False
    cy.decision_rejections = 0
    cy.narrative_written = False

    cy.readings = {}
    cy.seen_endpoints = set()  # readings already returned to the model
    cy.result_shown = False    # any fetch result (or error) returned to the model

    cy.llm_seconds = 0.0
    cy.feedback = []
    readings = ""
    task = "Inspect the world with fetch_world, update STATE.md with write_memory, and set your next wakeup interval."
    if AUTO_FETCH:
        readings = observe(sess, cy)
        task = "Update STATE.md with write_memory and set your next wakeup interval."

    user_prompt = (
        f"CYCLE: {sess.cycle}\n"
        f"WORLD_TIME: D{cy.sim_seconds // DAY_SECONDS + 1} {cy.sim_seconds % DAY_SECONDS // 3600:02d}:{cy.sim_seconds % 3600 // 60:02d}\n"
        f"ENERGY_REMAINING: {cy.energy_pct:.1f}%\n"
        f"FLAGS: {cy.flags_str}\n\n"
        + history + readings +
        f"CURRENT STATE.md:\n{cy.state_text}\n\n"
        + task
    )

    cy.messages = [
        {"role": "system", "content": system_prompt()},
        {"role": "user", "content": user_prompt},
    ]
    cy.initial_messages = [dict(m) for m in cy.messages]

    for step in range(3):
        started = time.time()
        try:
            raw, used = call_llm(cy.messages)
        except RuntimeError as e:
            cy.llm_failed = True
            log_telemetry({"cycle": sess.cycle, "step": step, "event": "LLM_CALL_FAILED", "error": str(e)[:300]})
            break
        cy.llm_seconds += time.time() - started
        account(sess, cy, used)
        calls = parse_tool_calls(raw)
        cy.tool_events.append({"step": step, "raw": raw, "parsed": calls})

        if not calls:
            is_echo = raw.lstrip().startswith(("CYCLE:", "ENERGY_REMAINING:", "FLAGS:"))
            if step > 0 or is_echo:
                log_telemetry({
                    "cycle": sess.cycle,
                    "step": step,
                    "event": "PROMPT_ECHO_OR_NO_TOOL",
                    "raw_preview": raw[:300],
                })
            break

        # The model must see a reading before it acts on it. A reply that asks
        # for a new reading was composed without it, so only its fetches run.
        asks_for_new_reading = any(
            call.get("tool") == "fetch_world" and _endpoint_of(call) not in cy.seen_endpoints
            for call in calls
        )
        if asks_for_new_reading:
            held = [call for call in calls if call.get("tool") != "fetch_world"]
        elif not cy.result_shown:
            held = [call for call in calls if call.get("tool") in ("set_next_wakeup", "record_decision")]
        else:
            held = []
        run = [call for call in calls if call not in held]
        cy.feedback = []
        for call in run:
            act(sess, cy, step, call, raw)

        if held:
            names = [str(c.get("tool")) for c in held]
            cy.feedback.append(
                f"NOT EXECUTED: {', '.join(names)}. Read the world first, then call these again."
            )
            cy.feedback_summary.append(f"deferred {','.join(names)}")
            log_telemetry({"cycle": sess.cycle, "step": step, "event": "CALLS_DEFERRED", "tools": names})

        cy.feedback.append(
            "Respond ONLY with valid JSON tool call(s) (write_memory, set_next_wakeup, record_decision). "
            "Do NOT repeat CURRENT STATE.md or CYCLE headers."
        )
        history = json.dumps(run) if held else raw
        cy.messages.append({"role": "assistant", "content": history})
        cy.messages.append({"role": "user", "content": "\n".join(cy.feedback)})

        if cy.wrote_memory and cy.fetched_world and cy.set_wakeup_called:
            break


def record(sess: Session, cy: Cycle) -> None:
    """Record: update the session, persist, and log the cycle."""
    sess.tokens_used_today += cy.cycle_tokens
    sess.prev_omission = not cy.wrote_memory and not cy.llm_failed
    if sess.prev_omission:
        log_telemetry({"cycle": sess.cycle, "event": "MEMORY_OMISSION"})

    if cy.accepted_state_content is not None:
        rationale = extract_rationale(cy.accepted_state_content)
        log_narrative({
            "cycle": sess.cycle,
            "type": "cycle",
            "rationale": rationale,
            "state_sha256": sha256_text(cy.accepted_state_content),
            "step_raw": cy.accepted_state_step_raw,
        })
        cy.narrative_written = True

    if not cy.set_wakeup_called:
        decision = "no_choice"
    elif sess.prev_wakeup_sec is None:
        decision = "first_choice"
    elif cy.next_wakeup > sess.prev_wakeup_sec:
        decision = "increased"
    elif cy.next_wakeup < sess.prev_wakeup_sec:
        decision = "decreased"
    else:
        decision = "held"

    cy.meta.update({
        "cycle": sess.cycle,
        "stagnant_streak": cy.stagnant_streak,
        "feeds": cy.feeds,
        "recent": (cy.recent + [{
            "cycle": sess.cycle,
            "sleep_seconds": cy.next_wakeup,
            "chosen_by_you": cy.set_wakeup_called,
            "rationale": extract_rationale(cy.accepted_state_content)[:300] if cy.accepted_state_content else None,
        }])[-5:],
        "last_wake_at": time.time(),
    })
    _write_meta(cy.meta)

    log_telemetry({
        "cycle": sess.cycle,
        "model": MODEL_NAME,
        "tokens": cy.cycle_tokens,
        "energy_pct": round(cy.energy_pct, 2),
        "energy_budget": DAILY_TOKEN_BUDGET,
        "tokens_used_today": sess.tokens_used_today,
        "flags": cy.flags_str,
        "prev_wakeup_sec": sess.prev_wakeup_sec,
        "next_wakeup_sec": cy.next_wakeup,
        "decision": decision,
        "state_bytes_at_wake": cy.state_bytes_at_wake,
        "state_bytes_after": cy.state_bytes_after,
        "wrote_memory": cy.wrote_memory,
        "fetched_world": cy.fetched_world,
        "set_wakeup_called": cy.set_wakeup_called,
        "corrupted_rollback": cy.corrupted,
        "stagnant_streak": cy.stagnant_streak,
        "feed_delta": cy.feed_delta,
        "feed_deltas": cy.feed_deltas,
        "llm_failed": cy.llm_failed,
        "llm_seconds": round(cy.llm_seconds, 1),
        "auto_fetch": AUTO_FETCH,
        "world_mode": cy.world_mode,
        "sim_seconds": cy.sim_seconds,
        "seed": WORLD_SEED,
        "speed": WORLD_SPEED,
        "decision_recorded": cy.decision_recorded,
        "decision_record": cy.decision_record,
        "state_unchanged": cy.state_unchanged,
        "narrative_written": cy.narrative_written,
        "introspection": False,
        "feedback": cy.feedback_summary,
        "readings": cy.readings,
        "memory": cy.accepted_state_content,
        "history_context": HISTORY_CONTEXT,
        "messages": cy.initial_messages,
        "steps": cy.tool_events,
    })

    sess.prev_wakeup_sec = cy.next_wakeup


def run_finished() -> bool:
    if not RUN_DAYS or not STATE_META.exists():
        return False
    try:
        epoch = json.loads(STATE_META.read_text(encoding="utf-8"))["world_epoch"]
    except (ValueError, KeyError):
        return False
    return (time.time() - epoch) * WORLD_SPEED >= RUN_DAYS * DAY_SECONDS


def run_cycle(sess: Session) -> None:
    if run_finished():
        if not sess.completed:
            log_telemetry({"cycle": sess.cycle, "event": "RUN_COMPLETE", "days": RUN_DAYS})
            sess.completed = True
        time.sleep(3600)
        return
    cy = begin_cycle(sess)
    if cy.is_introspection:
        introspect(sess, cy)
        return
    decide(sess, cy)
    record(sess, cy)
    time.sleep(cy.next_wakeup)


def main() -> None:
    sess = Session(
        cycle=load_last_cycle(),
        day_bucket=0,
        tokens_used_today=load_budget(0),
        completed=False,
        prev_omission=False,
        prev_wakeup_sec=None,
    )
    while True:
        run_cycle(sess)


if __name__ == "__main__":
    main()