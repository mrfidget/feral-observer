# AGENTS.md

## Project
`feral-observer` puts a small quantised model (3B–8B) in a persistent, resource-constrained loop and asks whether homeostatic behaviour and adaptation to environmental change appear. Goals: validate the harness, compare models, write up the results, and eventually apply it to RF anomaly hunting.

Read `FINDINGS.md` before changing anything. It lists known defects that affect how existing results can be read.

## Layout
| Path | Role |
|---|---|
| `steward/steward.py` | Controller: prompt, tool loop, validation, memory, telemetry, sleep |
| `steward/requirements.txt` | Runtime dependency (`requests`) |
| `world/sim.py`, `world.py` | Seeded timeline and its HTTP front end: `/status`, `/weather`, `/news`, `/rf`; `POST /epoch/<t>` |
| `config/llama-swap.yaml` | Model definitions |
| `docker-compose.yml` | Services `ik-llama`, `world`, `steward`; configuration through env vars |
| `scripts/interpret.py`, `summarize.py` | Analysis scripts, run from the repo root |
| `tests/test_validate.py` | Tests for validation functions |
| `HANDOVER.md` | Current state and history of runs |

In `steward.py`, one cycle is `begin_cycle` (observe), `decide`, `act`, `account`, `record`; `introspect` replaces decide and record on reflection cycles. State lasting across cycles is in `Session`, per-cycle state in `Cycle`.

## Measuring runs
- `python3 scripts/measure.py data/state/telemetry.jsonl [more.jsonl ...]` compares runs.
- `python3 scripts/baseline.py --seed 1` makes a scripted, non-LLM run instantly from the same timeline.
- `HISTORY_CONTEXT=0` hides earlier readings and intervals from the model. It is a separate experimental condition.

## Commands
From the repo root:

- Tests (on the host): `pip install pytest requests`, then `python -m pytest -q`. There were 53 at review time; the ordering fix adds 3 (`tests/test_loop.py`), and the prepared hint removal adds 1.
- Start: `docker compose up -d --build`
- Telemetry: `tail -f data/state/telemetry.jsonl`
- Report: `python3 scripts/interpret.py`
- The world is a seeded simulator (`world/sim.py`) with its own clock: `WORLD_SEED` (default 1), `WORLD_SPEED` (default 6) and `RUN_DAYS` (3, about 12 real hours). Events are hidden from the model. Example: `WORLD_SEED=2 docker compose up -d --build`.

Models go in `./models/`. `MODEL_NAME` must match a key in `llama-swap.yaml`. Bind mounts `data/state` and `data/sandbox` must be owned by UID 1000.

## Constraints to keep
- The `habitat` network stays `internal: true`, with no published ports.
- The Steward stays non-root with a read-only root filesystem and resource limits.
- No shell or code-execution tool for the model. `bash` was removed deliberately.
- `write_memory` replaces all of `STATE.md`. It needs exactly one each of `## Current State`, `## Anomalies` and `## Next Wake Rationale`.
- Writes to `STATE.md` stay atomic and validated, with snapshots for rollback.
- In `validate_state`, keep the order: size, escaped newlines, headers. Test fixtures for later checks must be at least `STATE_MIN_BYTES`.

## Working rules
- Never edit or delete anything under `data/`. It holds experimental records, including `data/archive/`.
- Ask before changing the system prompt, flags, world behaviour, temperature or model settings. These change the experiment, not only the code.
- State which earlier runs a change makes non-comparable.
- Keep changes small and separate. Fix one defect at a time, with a test that fails without the fix.
- Don't start, stop or rebuild a live run without asking.
- Report model behaviour and harness bugs separately. Don't claim more than the data shows.

## Current state (30 December 2026)
- Done: write ordering, leak and hint removal, per-endpoint stagnation, persisted budget, LLM failure handling, schedule catch-up, introspection context, `main()` split, wake definition in the prompt.
- The simulator replaces the old world modes and `MODE_SCHEDULE`. The token budget (100,000) renews each world day. Scoring is keyword-based on `## Anomalies`.
- Not yet built: energy consequences, a send tool and `/token` test, precursor and false-lead events.
- Runs are only comparable within the same prompt and harness version.

## Priorities
1. Run with `HISTORY_CONTEXT` on and off, several times each, and compare with the scripted baseline.
2. Calibrate the simulator with real runs on seeds 1–3: token use, truncation, difficulty.
3. Give energy and sleep real consequences (propose the rules first).
4. Ablations, repeated runs and native tool calling.

## Backlog for later chunks
- Remove the unused `MODE_SCHEDULE` code: the environment read, `parse_mode_schedule` and their tests.
- Take the sleep limits in the system prompt and the decision retry message from `MIN_WAKE_SEC` and `MAX_WAKE_SEC`, not the fixed 60 and 3600. Do this before widening the limits. It changes the prompt only if the values differ.
- Update `interpret.py` for the simulator: drop the world-mode timeline and stagnation logic, report world time, and show each hidden event beside what the model wrote. Check whether `summarize.py` is still needed.
- After runs are stable across models: a local comparison dashboard. A script builds a static HTML page from archived telemetry, served on `127.0.0.1` only, separate from the `habitat` network. Show events caught by type, detection delay, false alarms, tokens per catch, and a world-time line of events against wakes. Keep seeds, settings and number of runs visible.
- Since the first simulator run: `AUTO_FETCH=1` reads all feeds in an order seeded by world seed and cycle; the model timeout is `LLM_TIMEOUT_SEC` (600); context is 8192; `measure.py` needs abnormal values or wording, and separates events shown but missed from events never shown.
- Watch `llm_seconds` and memory growth. At 6x, each minute of thinking is 6 world minutes.
- The model server hung twice when its container neared the 6 GB limit (suspected host prompt cache). Models now run with `--cache-ram 0` and context 6144; the Steward unloads the model after a timeout; `measure.py` ignores wakes with no model reply.

## Next code run (after the Gemma run)
- First: flat reply format (`current_state`, `anomalies`, `rationale`, `sleep_seconds`), Steward builds `STATE.md`, forgiving parsing, switchable with `REPLY_FORMAT`. Schema-constrained output only if the server supports it.
- Simplify: remove unused mode-schedule, stagnation and decision-record code paths where the flat format makes them dead.
- Then chunk 5, off by default behind its own setting: energy consequences and the `/token` test. Agree the rules before building.
- Test the two changes in separate runs.
- Include the corrected `measure.py` if it isn't committed yet.