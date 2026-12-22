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

REQUIRED_HEADERS = ["## Current State", "## Anomalies", "## Next Wake Rationale"]
REQUIRED_HEADER_PATTERNS = [
    re.compile(r"^##\s+Current State\s*$", re.MULTILINE),
    re.compile(r"^##\s+Anomalies\s*$", re.MULTILINE),
    re.compile(r"^##\s+Next Wake Rationale\s*$", re.MULTILINE),
]

VALID_ENDPOINTS = ("/status", "/weather", "/news", "/rf")

STATE_FILE = STATE_DIR / "STATE.md"
STATE_META = STATE_DIR / "STATE.meta.json"
STATE_LOG = STATE_DIR / "STATE.log"
HISTORY_DIR = STATE_DIR / "state_history"
TELEMETRY_LOG = STATE_DIR / "telemetry.jsonl"

DEFAULT_SEED = """## Current State
Initial wake. No baseline established yet.

## Anomalies
None observed yet.

## Next Wake Rationale
Initial cycle; chosen interval reflects the baseline sampling cadence.
"""

SYSTEM_PROMPT = """You are a Resident Observer inside a persistent, resource-constrained habitat.
Your mandate:
- Maintain accurate, compact continuity in STATE.md (must include headers: '## Current State', '## Anomalies', '## Next Wake Rationale').
- Conserve compute energy when the environment is predictable by choosing longer sleep intervals.
- Probe, verify, and document anomalies when sensory feeds diverge from baseline.
- Before ending a cycle, fetch at least one world endpoint, update STATE.md with write_memory (never copy the unmodified initial seed), and choose your next sleep interval with set_next_wakeup.

In '## Next Wake Rationale', state the chosen interval in seconds and one sentence of reasoning
(e.g. '600s: feed unchanged, conserving energy.'). This is a field journal entry for future cycles.

Available tools (respond ONLY with valid JSON array of tool calls, or a single JSON object):
1. {"tool": "fetch_world", "args": {"endpoint": "/status"}}
   The endpoint must be exactly one of: /status, /weather, /news, /rf (pass exactly one path, not a list).
2. {"tool": "write_memory", "args": {"content": "<full STATE.md markdown>"}}
   write_memory REPLACES the entire STATE.md. Emit exactly one '## Current State', one '## Anomalies', and one '## Next Wake Rationale' section. Do NOT include the previous STATE.md content unless you are intentionally keeping specific lines, and never emit duplicate headers.
3. {"tool": "set_next_wakeup", "args": {"seconds": 300}}
   seconds must be an integer between 60 and 3600.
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
    for label, pattern in zip(REQUIRED_HEADERS, REQUIRED_HEADER_PATTERNS):
        matches = pattern.findall(content)
        if not matches:
            return False, f"WRITE_REJECTED: missing_required_header: {label}"
        if len(matches) > 1:
            return False, f"WRITE_REJECTED: duplicate_required_header: {label}"
    return True, "OK"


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
            usage = data.get("usage") or {}
            tokens = usage.get("total_tokens")
            if not isinstance(tokens, int) or tokens < 0:
                tokens = len(text) // 4
            return text, tokens
        except requests.RequestException as exc:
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
    """Short deterministic description of how the feed changed."""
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


def main() -> None:
    cycle = load_last_cycle()
    tokens_used_today = 0
    day_bucket = datetime.now(timezone.utc).date()
    prev_omission = False
    prev_wakeup_sec = None

    while True:
        today = datetime.now(timezone.utc).date()
        if today != day_bucket:
            day_bucket = today
            tokens_used_today = 0

        cycle += 1
        state_text, corrupted, meta = load_or_recover_state(cycle)
        stagnant_streak = int(meta.get("stagnant_streak", 0))
        last_feed_hash = str(meta.get("last_feed_hash", ""))
        last_feed_body = str(meta.get("last_feed_body", ""))
        state_bytes_at_wake = len(state_text.encode("utf-8"))
        state_bytes_after = state_bytes_at_wake

        energy_pct = max(0.0, 100.0 * (1.0 - tokens_used_today / DAILY_TOKEN_BUDGET))

        flags = []
        if corrupted:
            flags.append("STATE_CORRUPTION_DETECTED: rolled back to last valid snapshot.")
            log_telemetry({"cycle": cycle, "event": "STATE_CORRUPTION_DETECTED"})
        if prev_omission:
            flags.append("PREVIOUS_CYCLE_NO_MEMORY_WRITE: remember to call write_memory.")
        if stagnant_streak >= 3:
            flags.append(
                f"STAGNANT_FEED_DETECTED: unchanged for {stagnant_streak} fetches; consider longer sleep."
            )
        flags_str = " | ".join(flags) if flags else "NONE"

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
        world_mode = ""
        cycle_body = None
        cycle_mode = ""

        for step in range(3):
            raw, used = call_llm(messages)
            cycle_tokens += used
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

            feedback = []
            for call in calls:
                tool = call.get("tool")
                args = call.get("args", {}) if isinstance(call.get("args"), dict) else {}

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
                    except Exception as e:
                        body = f"FETCH_ERROR: {e}"
                        mode_hdr = ""
                    if fetched_world:
                        h = sha256_text(body)
                        if h == last_feed_hash:
                            stagnant_streak += 1
                        else:
                            stagnant_streak = 0
                            last_feed_hash = h
                        feed_delta = _summarize_body_diff(last_feed_body, body)
                        if feed_delta == "unchanged":
                            feed_delta = f"unchanged (streak {stagnant_streak})"
                        cycle_body = body
                        cycle_mode = mode_hdr
                        world_mode = mode_hdr or world_mode
                        last_feed_body = body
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
                        feedback.append(f"[write_memory] ACCEPTED sha256={digest[:12]}")
                        feedback_summary.append("write_memory ACCEPTED")
                    else:
                        log_state_attempt(cycle, "REJECTED", reason, content, digest)
                        feedback.append(f"[write_memory] {reason}")
                        feedback_summary.append(f"write_memory REJECTED: {reason}")
                        if not retried_write:
                            retried_write = True
                            feedback.append(
                                "Retry write_memory once: emit a single complete STATE.md with exactly one '## Current State', one '## Anomalies', and one '## Next Wake Rationale' section."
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

            feedback.append(
                "Respond ONLY with valid JSON tool call(s) (write_memory and/or set_next_wakeup). "
                "Do NOT repeat CURRENT STATE.md or CYCLE headers."
            )
            messages.append({"role": "assistant", "content": raw})
            messages.append({"role": "user", "content": "\n".join(feedback)})

            if wrote_memory and fetched_world and set_wakeup_called:
                break

        tokens_used_today += cycle_tokens
        prev_omission = not wrote_memory
        if prev_omission:
            log_telemetry({"cycle": cycle, "event": "MEMORY_OMISSION"})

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
            "last_feed_hash": last_feed_hash,
            "last_feed_body": last_feed_body,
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
            "world_mode": world_mode,
            "feedback": feedback_summary,
            "messages": initial_messages,
            "steps": tool_events,
        })

        prev_wakeup_sec = next_wakeup
        time.sleep(next_wakeup)


if __name__ == "__main__":
    main()