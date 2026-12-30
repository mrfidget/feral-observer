# AGENTS.md

## Project
`feral-observer` puts a small quantised model (3B–8B) in a persistent, resource-constrained loop and asks whether homeostatic behaviour and adaptation to environmental change appear. Goals: validate the harness, compare models, write up the results, and eventually apply it to RF anomaly hunting.

Read `FINDINGS.md` before changing anything. It lists known defects that affect how existing results can be read.

## Layout
| Path | Role |
|---|---|
| `steward/steward.py` | Controller: prompt, tool loop, validation, memory, telemetry, sleep |
| `steward/requirements.txt` | Runtime dependency (`requests`) |
| `world/world.py` | HTTP world: `/status`, `/weather`, `/news`, `/rf`; `POST /mode/<name>` |
| `config/llama-swap.yaml` | Model definitions |
| `docker-compose.yml` | Services `ik-llama`, `world`, `steward`; configuration through env vars |
| `scripts/interpret.py`, `summarize.py` | Analysis scripts, run from the repo root |
| `tests/test_validate.py` | Tests for validation functions |
| `HANDOVER.md` | Current state and history of runs |

In `steward.py`, one cycle is `begin_cycle` (observe), `decide`, `act`, `account`, `record`; `introspect` replaces decide and record on reflection cycles. State lasting across cycles is in `Session`, per-cycle state in `Cycle`.

## Measuring runs
- `python3 scripts/measure.py data/state/telemetry.jsonl [more.jsonl ...]` compares runs.
- `python3 scripts/baseline.py --out baseline.jsonl --seed 1` makes a scripted, non-LLM run instantly from `world.py`.
- `HISTORY_CONTEXT=0` hides earlier readings and intervals from the model. It is a separate experimental condition.

## Commands
From the repo root:

- Tests (on the host): `pip install pytest requests`, then `python -m pytest -q`. There were 53 at review time; the ordering fix adds 3 (`tests/test_loop.py`), and the prepared hint removal adds 1.
- Start: `docker compose up -d --build`
- Telemetry: `tail -f data/state/telemetry.jsonl`
- Report: `python3 scripts/interpret.py`
- Change world mode: run a `POST http://localhost:9000/mode/<mode>` inside the `world` container (see `README.md`). Modes: `baseline`, `silent_earth`, `age_of_chaos`.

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
- Don't start a run or switch modes on a live stack without asking.
- Report model behaviour and harness bugs separately. Don't claim more than the data shows.

## Current state (30 December 2026)
- Done: write ordering, leak and hint removal, per-endpoint stagnation, persisted budget, LLM failure handling, schedule catch-up, introspection context, `main()` split, wake definition in the prompt.
- Compose currently sets `INTROSPECTION_EVERY=5` and switches modes at cycles 1, 5, 10 and 15.
- Runs are only comparable within the same prompt and harness version.

## Priorities
1. Run with `HISTORY_CONTEXT` on and off, several times each, and compare with the scripted baseline.
2. Build a seeded world simulator with hidden ground truth and subtle anomalies.
3. Give energy and sleep real consequences (propose the rules first).
4. Ablations, repeated runs and native tool calling.
