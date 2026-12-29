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
| `data/state/interpret.py`, `summarize.py` | Analysis scripts (kept beside runtime data) |
| `tests/test_validate.py` | Tests for validation functions |
| `HANDOVER.md` | History. Partly stale: where it disagrees with the code, trust the code |

## Commands
From the repo root:

- Tests (on the host): `pip install pytest requests`, then `python -m pytest -q`. There were 53 at review time; the ordering fix adds 3 (`tests/test_loop.py`), and the prepared hint removal adds 1.
- Start: `docker compose up -d --build`
- Telemetry: `tail -f data/state/telemetry.jsonl`
- Report: `python3 data/state/interpret.py`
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
- Never edit or delete anything under `data/` except the two analysis scripts. It holds experimental records, including `data/archive/`.
- Ask before changing the system prompt, flags, world behaviour, temperature or model settings. These change the experiment, not only the code.
- State which earlier runs a change makes non-comparable.
- Keep changes small and separate. Fix one defect at a time, with a test that fails without the fix.
- Don't start a run or switch modes on a live stack without asking.
- Report model behaviour and harness bugs separately. Don't claim more than the data shows.

## Current state (29 December 2026)
- A run with the write-ordering fix is in progress. Don't rebuild, restart or edit its data.
- Fix behaviour to keep: a reply that requests a new reading runs only its fetches; sleep and decision records are ignored until a result has been shown; repeat fetches in a cycle are skipped; held drafts stay out of the history.
- Prepared but not deployed: removal of the `MODE_SWITCHED` flag, the sleep advice and the example values from `steward.py`. Deploy only when the owner asks, with a fresh state.
- Runs before the ordering fix are not comparable with later ones. Energy use per cycle is higher with the fix.

## Priorities
1. When the current run ends, check it: `CALLS_DEFERRED` followed by accepted writes, repeated write failures, and whether memory matches each mode.
2. Deploy the leak and hint removal as a separate run. Check for `<seconds>` being copied literally.
3. Fix stagnation tracking across endpoints and budget persistence.
4. Split `main()` into observe, decide, act, account and record.
5. Build a seeded world simulator with ground-truth events, and give energy and sleep real consequences.

Item 5 is a design decision: propose first.