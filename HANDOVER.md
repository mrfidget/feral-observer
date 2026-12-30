# Feral-Observer handover

Updated 30 December 2026. For layout, commands and rules see `AGENTS.md`; for the review see `FINDINGS.md`. Where this file and the code disagree, trust the code.

## The experiment
A small quantised model runs in a contained, resource-limited loop. The question is whether it adapts its behaviour when its environment changes. The longer aim is RF anomaly hunting.

## Current setup
- Model: `qwen3-4b-instruct-2507` (Qwen3-4B-Instruct-2507, Q4_K_M), temperature 0.15.
- Schedule: baseline at cycle 1, Silent Earth at 5, Age of Chaos at 10, baseline at 15. Introspection every 5 cycles.
- Budget: 20,000 tokens per UTC day, stored in `data/state/budget.json`. Running out has no effect yet.
- Maximum of three model calls per cycle. A request for a new reading runs before any write or sleep.

## History of runs
| Run | Note |
|---|---|
| Gemma-3-4B, 36 cycles | Old harness, Silent Earth at 36 |
| Qwen3-4B, 54 cycles | Old harness, baseline only |
| Qwen3-4B, 142 cycles | 119 of 128 regular cycles wrote memory before seeing the reading |
| Qwen3-4B, 12 cycles | Ordering fix: all 11 regular cycles wrote after reading; hints still present |
| Later runs | Hints removed, shorter schedule; owner reports better results (not analysed) |

Treat behavioural conclusions from the runs before the ordering fix as unreliable.

## Known gaps
- The world is static or independent noise, so there is little to learn.
- Energy, probing and sleeping have no consequences.
- The model sees only its own memory, not earlier readings or intervals.
- No scripted baseline, success measure or repeated runs.
- Some model paths in `llama-swap.yaml` end in `.guff`; check the real filenames.
