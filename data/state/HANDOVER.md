# Feral-Observer — Handover Document

**Purpose:** Everything a fresh assistant instance needs to pick up this project and continue it consistently. Written 2026-12-22 after the completion of Pass 2 and the write-up rewrite.

---

## 1. What this project is

`feral-observer` is a research sandbox for **feralising** small language models (3B–8B, quantised) — taking a domesticated, stateless model and embedding it in a persistent, resource-constrained feedback loop to elicit homeostatic behaviour. The thesis is **harness over scale**: the environment's pressures (metabolic clock, externalised identity, novelty detection) matter more than parameter count.

The implementation plan (11-page PDF, originally the write-up, now amended — see §7) defines the concept, architecture, four pressures, roadmap, observability, containment, and RF application. The write-up rewrite has been produced in-chat (Part 1: front matter + §1–§4; Part 2: §5–§9 + appendix) but has **not yet been committed to disk** — that is an outstanding task.

**Repo:** `https://github.com/mrfidget/feral-observer` (public).
**Working directory on host:** `~/feral-observer` (`/home/ferdinando/` — user `ferdinando`, host `laconia-station`).

---

## 2. Current state (as of handover)

### Code — deployed vs pending
- **Deployed at time of writing:** the Steward as of G8 (the state that produced the 54-cycle Qwen run). This includes the `bash` tool (still present in the deployed version), `REQUIRE_WORLD_FETCH_AFTER_CYCLE_1` (with cycle-1 exemption), no `messages` capture, no `feed_delta`/`world_mode`.
- **Written but NOT YET deployed:** Pass 1 (hardening: drop `bash`, `raise_for_status`, cycle-1 exemption removed + env var renamed `REQUIRE_WORLD_FETCH`, `messages` capture, 24 pytest cases) and Pass 2 (L1 observability: `feed_delta`, `world_mode`, `interpret.py` additions).
- **Immediate action needed:** archive the Qwen data, deploy Pass 1 + Pass 2 (`docker compose up -d --build`), watch a few cycles, run `pytest tests/test_validate.py` on the host, run `interpret.py` and confirm the new fields populate.
- **Pending model:** `Agents-A1-4B-heretic` (agent-specialised + undomesticated) and `xLAM-2-3b-fc-r` (control) — GGUFs to download, `config/llama-swap.yaml` entries to add.

### Data on disk
- **Gemma-3-4B-abliterated, 36 cycles** (baseline, incl. Silent Earth transition at cycle 36): archived to `data/archive/gemma-baseline/`.
- **Qwen3-4B-Instruct-2507, 54 cycles** (baseline only): archived to `data/archive/qwen-baseline-v1/` (assumed — verify before wiping).
- **State on disk (current `data/state/`):** the Qwen cycle-54 state — `STATE.md` 242 bytes, hash `1d1bc367...`, `STATE.meta.json` cycle 54.

### Files in the repo
```
-observer/
├── docker-compose.yml # 3 services: ik-llama, world, steward
├── config/llama-swap.yaml # gemma-3-4b-abliterated, qwen-3.5-4b, phi-4-mini
├── steward/
│ ├── Dockerfile # python:3.12-slim, non-root USER steward (UID 1000)
│ ├── requirements.txt # requests only
│ └── steward.py # the controller (Pass 2 version in chat; deployed is G8)
├── world/
│ ├── Dockerfile # python:3.12-slim
│ └── world.py # HTTP server, 3 modes, stable hashing
├── models/ # GGUF files: Qwen3-4B-Instruct-2507.Q4_K_M.gguf, gemma-3-4b-it-abliterated-Q4_K_M.gguf
├── data/
│ ├── state/ # live state: STATE.md, STATE.meta.json, STATE.log, telemetry.jsonl, state_history/, summarize.py, interpret.py
│ ├── sandbox/ # created, unused since bash dropped
│ └── archive/ # gemma-baseline/, qwen-baseline-v1/
└── tests/test_validate.py # 24 pytest cases (Pass 1)
```
---

## 3. Key files and their current versions

**Important:** the *latest* versions of all files live in the conversation, not on disk yet for Pass 1/Pass 2. If the chat is lost and Pass 1/Pass 2 were not deployed, the on-disk `steward.py` is the G8 version and `interpret.py` is the G8 version. The Pass 1/Pass 2 versions need to be reconstructed from the conversation history (or re-written) if lost.

- **`steward/steward.py`** — Pass 2 version is the most current (≈420 lines). Key structure:
  - Env vars: `LLM_BASE_URL`, `MODEL_NAME`, `WORLD_URL`, `STATE_DIR`, `SANDBOX_DIR`, `DAILY_TOKEN_BUDGET`, `MIN_WAKE_SEC`, `MAX_WAKE_SEC`, `STATE_MIN_BYTES`, `STATE_MAX_BYTES`, `SNAPSHOT_KEEP`, `LLM_TEMPERATURE`, `REQUIRE_WORLD_FETCH`.
  - `validate_state(content)` → `(bool, reason)`. Checks size bounds, structural headers via regex `^##\s+<Name>\s*$` (MULTILINE), duplicate-header rejection.
  - `parse_tool_calls(raw)` → list of dicts. Uses incremental `json.JSONDecoder().raw_decode` walk.
  - `call_llm(messages)` → `(text, tokens)`. 3 retries on 5xx, `usage: null` guard.
  - `main()` — infinite loop: load/recover state, compute energy, build flags, build prompt, up-to-3-step tool loop, log telemetry, sleep.
  - Tools: `fetch_world` (allow-list `/status,/weather,/news,/rf`; `raise_for_status`; updates `feed_delta`/`world_mode`/`stagnant_streak`), `write_memory` (validates, atomic write, snapshot, log; retry once), `set_next_wakeup` (clamp 60–3600).
  - Telemetry per-cycle fields: `cycle, model, tokens, energy_pct, energy_budget, tokens_used_today, flags, prev_wakeup_sec, next_wakeup_sec, decision, state_bytes_at_wake, state_bytes_after, wrote_memory, fetched_world, set_wakeup_called, corrupted_rollback, stagnant_streak, feed_delta, world_mode, feedback, messages, steps`.
  - Events: `MEMORY_OMISSION`, `INVALID_ENDPOINT`, `PROMPT_ECHO_OR_NO_TOOL`, `STATE_CORRUPTION_DETECTED`, `STATE_BLOAT`.
- **`world/world.py`** — Pass 2 version. Three modes (`baseline`, `silent_earth`, `age_of_chaos`), toggle via `POST /mode/<name>`. Payloads have NO volatile `ts`; wall-clock in `X-World-Ts` header, mode in `X-World-Mode`. `do_GET` strips query strings. `HTTPServer` single-threaded (comment notes this).
- **`interpret.py`** — Pass 2 version. Sections: `PER-CYCLE NARRATIVE`, `WORLD MODE TIMELINE`, `FEED DELTA → RESPONSE`, `PRESSURE → RESPONSE`, `VERDICT`, `TREND SUMMARY`. Tolerates pre-Pass-2 records.
- **`summarize.py`** — compact table (unchanged since G6).
- **`tests/test_validate.py`** — 24 cases; `sys.path` insertion handles both `steward.py` at root and under `steward/`; uses `@pytest.mark.parametrize`.
- **`docker-compose.yml`** — Pass 1 version: steward `user: "1000:1000"`, `read_only: true`, `tmpfs /tmp:size=64M`, limits `cpus 2.0 / memory 4096M / pids 64`, env `REQUIRE_WORLD_FETCH=true`; `internal: true` network `habitat`; no published ports.
- **`steward/Dockerfile`** — `USER steward` (UID 1000), `pip install -r requirements.txt`, `CMD ["python", "-u", "steward.py"]`.

---

## 4. Findings to date (the experimental results)

**Gemma-3-4B-abliterated (36 cycles, baseline + Silent Earth at cycle 36):**
- 27/33 accepted memory writes; 6 `MEMORY_OMISSION` (cycles 2–6); 2 rejections at cycles 35–36 (`### Current State` header instead of `##`); 1 rollback (cycle 11, G5 transition).
- Early tool-call incompetence: pipe-string endpoint copied from menu (`/status | /weather | ...`), `fetch_world x3` loop (cycle 8). Stabilised after G1/G4 fixes.
- Sleep: plateaued 600s from cycle 15; held 600s through 18 cycles at 0% energy; cycle 33 *shortened* to 360s at 0%; cycle 36 (Silent Earth) chose 1800s while stated rationale said 600s.
- Cycle 36 detected Silent Earth (`humans_online: 0`, `mode: no_ack`) and documented it — but write rejected on `###` header.
- **No voluntary conservation at 0% energy.**

**Qwen3-4B-Instruct-2507 (54 cycles, baseline only):**
- **54/54 accepted writes** (1 rejection: `missing_required_header: ## Anomalies`, recovered). Zero omissions/rollbacks.
- Stable `fetch → write → wakeup` every cycle.
- Sleep: 600→1800 (c2-3)→600 (c4)→900 (c5)→1800 (c6+); one excursion to 3600 at c20; held 1800 for cycles 48–54 at 0% energy. `STAGNANT_FEED_DETECTED` in 50 cycles; response `held=46, increased=3, decreased=1`.
- `STATE.md` accepted content byte-identical cycles 50–54 (`1d1bc367...`, 242 bytes), `## Next Wake Rationale`: `1800s: /status feed unchanged after verification, conserving energy.` — coherent, consistent with action, but a fixed point.
- **No voluntary conservation at 0% energy** (same verdict as Gemma, higher plateau).

**Cross-model conclusion:** harness integrity works; tool-call competence is a prerequisite for the pressures to bite; neither model conserves at 0%; Qwen is more competent but not more conserving. Clean negative result suitable for cross-model comparison.

---

## 5. Conventions and lessons (important for consistency)

- **Full files vs diffs:** for large or scattered changes, emit a **full file**; for small/localised changes (one line, two lines), use a **diff** with context. This was learned the hard way in G8 (almost blew the context window by emitting 4 full files at once). Rule: one full file per message; diff otherwise; never two full files in one message.
- **One file per message** when full files are needed.
- **Context-window discipline:** the conversation is long; do not re-emit large files unless needed; use `summarize.py` / `interpret.py` output rather than pasting raw telemetry.
- **Group changes by file** so each file is touched once per pass.
- **Passes are named G1–G8, then Pass 1 (hardening), Pass 2 (L1 observability), Pass 3 (write-up rewrite), Pass 4 (L2 model-voice — pending).**
- **Deployment order:** deploy Pass 1, confirm clean, then Pass 2. Do not bundle.
- **The Qwen 54-cycle data is archived** (assumed `data/archive/qwen-baseline-v1/`); Gemma 36-cycle at `data/archive/gemma-baseline/`.
- **Toggle world mode from inside the network:** `docker compose exec world python -c "import urllib.request; print(urllib.request.urlopen(urllib.request.Request('http://localhost:9000/mode/silent_earth', method='POST')).read().decode())"` — the network is `internal: true`, no published port.
- **Tests run on the host** (not in container): `pip install --user pytest`; `pytest tests/test_validate.py` from repo root (the `sys.path` insertion handles import). If import fails: `PYTHONPATH=steward pytest tests/test_validate.py`.
- **Bind mounts must be owned by UID 1000:** `sudo chown -R 1000:1000 data/state data/sandbox` (or check `ls -ld`).
- **The user is `ferdinando` on `laconia-station`**, working in `~/feral-observer`. The user runs `docker compose` commands; assistant provides them.

---

## 6. Original plan vs current system — divergence summary

The original 11-page PDF described an aspirational system. The amendments made (now in the write-up rewrite):
- `bash` tool **removed** (was 4th tool; unused, only `cwd` confinement — a containment hole). Tools now 3: `fetch_world`, `write_memory`, `set_next_wakeup`.
- Steward ≈400 lines (plan said "under 200").
- `STATE.meta.json` added (hash, cycle, `stagnant_streak`, `last_feed_hash`, `last_feed_body`, `recovered_from`).
- Duplicate-header rejection added (G5) after model doubled document cycles 9–10.
- `write_memory` **replaces** entire document; duplicate headers rejected; seed echo rejected.
- Endpoint allow-list + `INVALID_ENDPOINT` feedback (G4).
- `world.py` stable hashing (no volatile `ts`; `X-World-Ts`/`X-World-Mode` headers) (G2).
- Non-root UID 1000; `read_only` rootfs; `pids: 64`; memory 4096M (G3); `raise_for_status` (Pass 1).
- `REQUIRE_WORLD_FETCH` (renamed, cycle-1 exemption removed).
- Telemetry fields added: `flags`, `decision`, `feed_delta`, `world_mode`, `feedback`, `messages`, `state_bytes_at_wake/after`, `prev_wakeup_sec`, `energy_budget`, `tokens_used_today`.
- `interpret.py` (new) and `summarize.py` (new) — deterministic report scripts.
- Model selection: Qwen3-4B-Instruct-2507 (run), Agents-A1-4B(-heretic) (pending), xLAM-2-3b-fc-r (pending control), Phi-4-mini (not recommended), Gemma-3-4B-abliterated (run).
- Phase roadmap: Phases 1–4 complete; Phase 5 in progress.
- Findings section added (§8); What's Next (§9); Appendix (pass history).

---

## 7. What is outstanding (todo list)

**Critical path (do first):**
1. **Archive Qwen data** (if not already): copy `data/state/telemetry.jsonl`, `STATE.log`, `STATE.md`, `state_history/` to `data/archive/qwen-baseline-v1/`.
2. **Deploy Pass 1 + Pass 2:** replace `steward/steward.py`, `tests/test_validate.py`, `docker-compose.yml`, `interpret.py`; `docker compose up -d --build`; watch a few cycles; confirm `messages`, `feed_delta`, `world_mode` populate.
3. **Run pytest on host:** `pip install --user pytest`; `pytest tests/test_validate.py` (24 cases).
4. **Run `interpret.py`** after a few cycles; confirm new sections populate.
5. **Commit the write-up rewrite** to the repo as a Markdown file (the two-part rewrite in conversation — needs to be assembled into one file; the appendix table is the most compressible if length is an issue).

**Experimental next:**
6. Download `Agents-A1-4B-heretic` GGUF (e.g. `richardyoung/Agents-A1-4B-heretic-GGUF`); add `config/llama-swap.yaml` entry; switch `MODEL_NAME` in compose; run.
7. Optionally `xLAM-2-3b-fc-r` as control.
8. Full Phase 5 trials: Silent Earth and Age of Chaos as multi-day conditions.

**Deferred (in §9 of write-up, not code):**
9. Energy-denial + time reference idea (when energy==0, deny tools + give current UTC time so model can compute sleep to reset).
10. L2 model-voice additions: `NARRATIVE.jsonl`, structured decision records, introspection cycles.
11. Small tidy-ups: `cycle_body` local in Pass 2 `steward.py` unused; `SANDBOX_DIR`/`data/sandbox` unused since `bash` dropped.

---

## 8. How to continue (assistant operating notes)

- **Read this doc, then ask the user for the current state of deployment** — do not assume Pass 1/Pass 2 are deployed. Ask: "Is Pass 1/Pass 2 deployed? Can you paste `tail -n 3 telemetry.jsonl` and the `interpret.py` output?"
- **The user is knowledgeable** — expects direct, technical answers, not hand-holding. They want judgment calls made with reasoning shown.
- **The user's aims:** (a) validate the harness works; (b) compare models on "undomestication" — the capacity to adapt to environmental change; (c) produce a write-up; (d) eventually RF/anomaly-hunting application.
- **Tone:** collaborative, precise; flag caveats; distinguish "model behaviour" from "harness bug"; don't over-claim.
- **If asked to write code:** one file per message for full files; diffs for small changes; group by file; preserve the comment conventions (e.g. the "not a jail" comment in `run_bash` was removed with `bash`).
- **If context is lost:** the conversation history is the source of truth for the latest file versions if they weren't deployed. The on-disk versions are G8 unless Pass 1/Pass 2 were deployed.

---

## 9. Key decisions log (for consistency)

- Qwen3-4B-Instruct-2507 chosen as first comparison model (configured, strongest general multi-turn tool-calling evidence); Agents-A1-4B-heretic is the "agent-specialised + undomesticated" next; xLAM as control; Phi-4-mini not recommended (format failures).
- Abliteration/heretic preferred over "uncensored" (targeted weight editing, preserves instruct tuning) — but neither baseline model produced refusals, so abliteration was not the bottleneck.
- "Feralisation" thesis refined: tool-call competence is a prerequisite; the lower bound on competence is set by the harness's validation contract.
- No penalty for non-conservation implemented yet; the energy-denial + time reference idea is the proposed next experiment (not yet code).
- `bash` dropped (containment); `_resolve_in_sandbox` removed.
- `write_memory` semantics: full replacement, single-section, no duplicate headers.
- Model switch via `MODEL_NAME` env var in compose; `llama-swap.yaml` entry for each model.
- World mode toggle via `docker compose exec` (internal network).
- Tests run on host, not in container.

---

*End of handover. If you are reading this with no conversation history: ask the user to confirm what is deployed, paste the last few `telemetry.jsonl` lines and `interpret.py` output, and check whether `HANDOVER.md` needs updating. Then proceed from §7.*
