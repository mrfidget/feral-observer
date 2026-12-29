# Review findings

Reviewed 29 December 2026, `main` at commit `db2049d`.

**Basis:** reading the code and docs, running the 53 tests (all passed), and running the Steward with a fake model and fake world response. Later on 29 December, I analysed `NARRATIVE.jsonl` and `telemetry.jsonl` from the Qwen3-4B run (cycles 1–142). I did not run the Docker stack or a model. Earlier results quoted in `HANDOVER.md` were not checked.

## Status (29 December 2026)
| Item | State |
|---|---|
| Write ordering (defect 1) | Fixed; a run with the fix is in progress, results not yet analysed |
| Introspection reporting (defect 2) | Fixed in `ab6cab6`; checked with a fake model |
| Condition leak and behavioural hints | Change prepared and tested (57 tests), not in the current run |
| All other items | Open |

The sections below describe `db2049d` and the run made with it.

## Verdict
The idea is worth pursuing and the harness engineering is careful: validated memory, rollback, containment and detailed logging. The experimental design can't yet show whether a model adapts.

## Evidence from the Qwen run (cycles 1–142)
128 regular and 14 introspection cycles. Both scheduled switches (60 and 120) succeeded.

- **119 of 128 regular cycles were blind:** fetch, write and sleep came in one reply, so the model never saw the reading.

| Condition | Regular cycles | Observation |
|---|---|---|
| Baseline | 54 | Memory includes a status sentence the world never sends |
| Silent Earth | 54 | Missed at cycle 61; recorded at 62 after a fetch-only first reply |
| Age of Chaos | 20 | All blind; memory still reported `no_ack` and zero humans |

- 121 writes were identical to the previous memory.
- Sleep moved from 600–1800 s to mostly 3600 s. With so little current input, don't read this as adaptation. From cycle 106 the model's note says 7200 s, above the limit.
- All fetches were `/status`. `record_decision` was never called.
- Introspection answers describe actions no tool can perform.

**Use of this run:** keep it as evidence of the harness defect. Don't use it to compare models or to judge detection of Age of Chaos.

## Defects

### Confirmed by running
1. **Memory can be written before the world is seen.** A single reply containing fetch, write and sleep is executed in order. The fetch requirement passes and the loop ends without a second model call. The accepted memory contradicted the fetched reading.
   *Also confirmed in the real run* (see above).
   *Fix:* when a reply contains a fetch, don't execute its write or sleep calls. Return the reading and ask again.
   *Check other runs:* look for cycles where the first entry in `steps` contains both `fetch_world` and `write_memory`.
2. **`interpret.py` drops introspection cycles.** `load_cycles` requires a `steps` field, which introspection records lack. The report counted none after one had run.

### Found by reading the code
3. **Condition leak.** A scheduled switch adds `MODE_SWITCHED: environment mode set to <mode> by schedule` to the prompt. It did not reach the model in the Qwen run, because both switches fell on introspection cycles, which omit flags.
4. **Stagnation is mixed across endpoints.** One hash and one previous body serve all four, so alternating endpoints looks like change.
5. **Introspection lacks evidence.** It asks about the last three decisions but supplies only `STATE.md`.
6. **Budget is not persisted.** `tokens_used_today` resets on restart. An unhandled LLM failure exits the process, and Compose restarts it.
7. **Schedule is fragile.** A switch fires only on its exact cycle. If `world` restarts, it returns to `WORLD_MODE` and the scheduled mode is not reapplied.
8. **Config and docs drift.** Some model paths end in `.guff` (check the real filenames). The key `qwen-3.5-4b` loads Qwen3-4B. `HANDOVER.md` omits the mode schedule and has outdated file descriptions.

## Experimental validity
- **Energy has no consequence.** Nothing happens at 0%, and the model isn't told what spends or refills it. Failure to conserve is therefore weak evidence about the model.
- **Behaviour is suggested.** The prompt and stagnation flag recommend longer sleep, and the example journal line supplies the wording.
- **Little to adapt from.** The model gets no interval history or earlier readings beyond what it wrote. With low temperature (0.15), repetition is expected.
- **No controls or replicates.** Add a scripted baseline, ablations (flags, memory, energy line) and several runs per condition.
- **World is too simple.** Baseline is constant, Silent Earth announces itself, and Chaos is independent noise with no structure to learn.

## Recommended architecture
- **Observe:** the Steward reads sensors before calling the model. If probe choice is part of the study, keep fetch as a tool in its own turn and allow writes only afterwards.
- **Decide:** supply current and previous readings and recent intervals.
- **Act:** use a tool registry with validation, ideally with native tool calling.
- **Account:** persist energy, stagnation and schedule state.
- **Record:** use one versioned event schema shared with the analysis scripts.

For the world, use a seeded, replayable simulator with daily cycles, noise, drift, timed anomalies with precursors, hidden ground-truth labels and probe costs. Events missed during sleep should count against the agent. Events caught per thousand tokens then gives a comparable score.

## Order of work
1. Fix write ordering, rerun the same schedule, and audit earlier runs.
2. Remove the leak and hints.
3. Fix the remaining defects.
4. Add consequences, the simulator and controls.
5. Then compare more models.

## List of improvements
### Harness bugs
- Track stagnation and feed changes separately for each endpoint.
- Save the daily token budget so it survives restarts.
- Handle failed or empty LLM replies without crashing.
- Make scheduled mode switches survive restarts and catch up if missed.
- Give introspection the recent decisions it's asked to explain.

### Experimental design
- Deploy the leak and hint removal (prepared, not yet running).
- Give the model previous readings and recent sleep intervals.
- Make energy and sleep have real consequences.
- Add a scripted baseline, ablations and repeated runs.
- Define success measures before the next comparison, such as detection delay and events caught per thousand tokens.

### World
- Make "normal" vary with daily cycles, noise and slow drift.
- Add timed anomalies with subtle precursors.
- Stop the modes announcing themselves.
- Keep hidden ground truth and make runs replayable from a seed.
- Give each endpoint useful information and a probing cost.

### Code and housekeeping

- Split main() into observe, decide, act, account and record.
- Try native tool calling in place of parsing JSON from text.
- Fix the .guff paths and the misleading Qwen model name.
- Update HANDOVER.md
- Move the analysis scripts out of data/state/
- Standardise on LF line endings.