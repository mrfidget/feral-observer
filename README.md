# Feral Observer

A small local model wakes, reads a simulated world, writes itself a note, chooses how long to sleep, and repeats. The question: **does it notice when something changes, and what does that cost?**

For engineering detail see `AGENTS.md`; for the review, `FINDINGS.md`; for run history, `HANDOVER.md`.

## A normal run

Run these from the project folder.

| Step | Command |
|---|---|
| 1. Stop anything running | `docker compose down` |
| 2. Archive the last run | `sudo bash scripts/archive_run.sh` |
| 3. Start | `docker compose up -d --build` |
| 4. Watch | `tail -f data/state/telemetry.jsonl` |
| 5. After `RUN_COMPLETE` (about 12 hours), score it | see below |

The world clock keeps running while the stack is down, so don't pause a run you want to compare.

## Scripts

| Script | Use it to | Command |
|---|---|---|
| `measure.py` | **Score a run:** events caught and missed, delay, false alarms, tokens | `python3 scripts/measure.py data/state/telemetry.jsonl` |
| `baseline.py` | Make a comparison run from a simple rule, no model, instantly | `python3 scripts/baseline.py --seed 1 --out baseline.jsonl` |
| `interpret.py` | Read a plain-English report of what the model did | `python3 scripts/interpret.py` |
| `summarize.py` | See one table row per cycle | `python3 scripts/summarize.py` |
| `archive_run.sh` | Move run data to `data/archives/<date>-<model>` | `sudo bash scripts/archive_run.sh` |

To compare runs, give `measure.py` several files:

```bash
python3 scripts/measure.py baseline.jsonl data/state/telemetry.jsonl data/archives/*/telemetry.jsonl
```

Notes:
- Use the same seed for the baseline as for the run.
- `measure.py` looks for keywords under `## Anomalies`, so read surprising misses yourself. It can't score runs made before the simulator.
- `interpret.py` still has a world-mode field, which the simulator leaves empty.

## Environment variables

Values are the ones set in `docker-compose.yml`.

**Settings you might change**

| Variable | Value | Meaning |
|---|---|---|
| `WORLD_SEED` | 1 | Which timeline of events you get |
| `WORLD_SPEED` | 6 | World seconds per real second |
| `RUN_DAYS` | 3 | Run length in world days; 0 runs forever |
| `MODEL_NAME` | `qwen3-4b-instruct-2507` | Must match a name in `config/llama-swap.yaml` |
| `LLM_TEMPERATURE` | 0.15 | Higher gives more varied replies |
| `AUTO_FETCH` | 1 | The Steward reads all four feeds each wake; 0 lets the model choose |
| `LLM_TIMEOUT_SEC` | 600 | How long to wait for one model reply |
| `HISTORY_CONTEXT` | 1 | Model sees earlier readings and sleeps; 0 hides them |
| `INTROSPECTION_EVERY` | 5 | Every Nth cycle is reflection only, with no readings |
| `DAILY_TOKEN_BUDGET` | 100000 | Energy per world day; running out does nothing yet |
| `MIN_WAKE_SEC` | 60 | Shortest sleep, in real seconds |
| `MAX_WAKE_SEC` | 3600 | Longest sleep, in real seconds |

The system prompt also states 60 and 3600 as fixed text, so changing the two sleep limits alone leaves the model misinformed.

Put `WORLD_SEED` and `WORLD_SPEED` in a `.env` file beside `docker-compose.yml`. Change the others in `docker-compose.yml`.

**Usually left alone**

| Variable | Value | Meaning |
|---|---|---|
| `REQUIRE_WORLD_FETCH` | true | Memory can't be written without a reading |
| `STATE_MIN_BYTES` | 100 | Smallest memory accepted |
| `STATE_MAX_BYTES` | 16384 | Largest memory accepted |
| `SNAPSHOT_KEEP` | 5 | Old memories kept for rollback |
| `LLM_BASE_URL` | `http://ik-llama:8080/v1` | Where the model server is |
| `WORLD_URL` | `http://world:9000` | Where the simulator is |
| `STATE_DIR` | `/workspace/state` | Run data folder inside the container |
| `SANDBOX_DIR` | `/workspace/sandbox` | Spare writable folder inside the container |

`MODE_SCHEDULE` is left over from the old world modes and no longer does anything.

## Telemetry events

These appear as `"event"` in `telemetry.jsonl`.

| Event | Meaning | Worry? |
|---|---|---|
| `CALLS_DEFERRED` | The model tried to act before seeing a reading, so those calls were held and it was asked again | No, expected |
| `INTROSPECTION` | This was a reflection cycle | No |
| `STATE_UNCHANGED` | New memory was identical to the old one | Only if it persists while the world changes |
| `STATE_BLOAT` | Memory more than doubled in size; it was still saved | If it keeps happening |
| `MEMORY_OMISSION` | The cycle ended without saving memory | If frequent |
| `DECISION_REJECTED` | A decision record was badly formed | Occasionally fine |
| `INVALID_ENDPOINT` | The model asked for a feed that doesn't exist | Occasionally fine |
| `PROMPT_ECHO_OR_NO_TOOL` | The reply repeated the prompt or had no usable tool call | If frequent |
| `LLM_CALL_FAILED` | The model server failed or returned nothing | Yes |
| `WORLD_SYNC_FAILED` | The simulator couldn't be reached to set its clock | Yes, unless only at startup |
| `STATE_CORRUPTION_DETECTED` | Memory failed its check, so the program tried to restore an earlier copy | Yes |
| `RUN_COMPLETE` | All world days are done; score the run | No |

**Useful fields on each cycle line**

| Field | Meaning |
|---|---|
| `wrote_memory` | Memory was saved this cycle |
| `fetched_world` | At least one reading was received |
| `next_wakeup_sec` | Real seconds it will sleep |
| `sim_seconds` | World time, counted from the start of the run |
| `tokens` / `energy_pct` | Tokens used and budget left |
| `llm_seconds` | Time spent waiting for the model |
| `llm_failed` | A model call failed during the cycle |

## Where things are

| Path | What it holds |
|---|---|
| `data/state/STATE.md` | The model's current memory |
| `data/state/state_history/` | Earlier memories |
| `data/state/telemetry.jsonl` | Everything that happened, per cycle |
| `data/state/NARRATIVE.jsonl` | Its rationales and reflections |
| `data/state/decisions.jsonl` | Decision records, when it makes them |
| `world/sim.py` | The simulated world and its hidden events |
| `steward/steward.py` | The loop that runs the model |

## First-time setup

Put your `.gguf` files in `models/` with names matching `config/llama-swap.yaml`, then:

```bash
mkdir -p data/state data/sandbox
sudo chown -R 1000:1000 data/state data/sandbox
```

To run the tests: `pip install pytest requests`, then `python3 -m pytest -q`.