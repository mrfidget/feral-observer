"""Simulator, history context, scoring and the scripted baseline."""
import json
import sys
from pathlib import Path

from test_loop import run_cycle, sleep, steward, write, FETCH

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "world"), str(ROOT / "scripts")]
import baseline  # noqa: E402
import measure  # noqa: E402
import sim  # noqa: E402

GOOD = [[FETCH], [write("INFORMED"), sleep(900)]]


def rf_frequencies(seed, now):
    return {f for _, e in sim.reading(seed, "/rf", now)["log"] for f, _ in e["signals"]}


def test_world_is_replayable_small_and_unlabelled():
    for now in range(0, 3 * sim.DAY, 1700):
        for path in sim.ENDPOINTS:
            body = sim.encode(sim.reading(1, path, now))
            assert body == sim.encode(sim.reading(1, path, now))
            assert len(body) <= 600, (path, now, len(body))
            assert not any(w in body.lower() for w in ("silent", "chaos", "anomal", "mode"))
    assert sim.timeline(1) != sim.timeline(2)


def test_brief_burst_is_seen_after_it_ends_then_expires():
    for seed in range(5):
        for e in (e for e in sim.timeline(seed) if e["type"] == "brief"):
            assert e["freq"] in rf_frequencies(seed, e["end"] + sim.SLOT)
            assert e["freq"] not in rf_frequencies(seed, e["end"] + 4 * 3600)


def test_history_can_be_turned_off(monkeypatch, tmp_path):
    class Body:
        text = sim.encode(sim.reading(1, "/status", 7200))
        headers = {}

        def raise_for_status(self):
            pass

    for shown in (True, False):
        monkeypatch.setattr(steward, "HISTORY_CONTEXT", shown)
        monkeypatch.setattr(steward.requests, "get", lambda *a, **k: Body())
        run_cycle(monkeypatch, tmp_path, GOOD)
        _, _, prompts, _ = run_cycle(monkeypatch, tmp_path, GOOD)
        assert ("YOUR LAST READINGS" in prompts[0][1]["content"]) is shown
        assert "WORLD_TIME: D1" in prompts[0][1]["content"]


def test_run_stops_after_its_world_days(monkeypatch, tmp_path):
    (tmp_path / "meta.json").write_text(json.dumps({"cycle": 5, "world_epoch": 0}))
    _, slept, prompts, _ = run_cycle_no_state(monkeypatch, tmp_path)
    assert slept == 3600 and prompts == []


def run_cycle_no_state(monkeypatch, tmp_path):
    (tmp_path / "STATE.md").write_text("x")
    return run_cycle(monkeypatch, tmp_path, [])


def test_baseline_scores_and_silence_scores_nothing(tmp_path):
    rows = baseline.run(seed=1)
    path = tmp_path / "b.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    result = measure.measure(path)
    assert result["events"] == 9 and result["caught"] >= 7 and result["false_alarms"] == 0
    for r in rows:
        r["memory"] = "## Anomalies\nNone.\n"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert measure.measure(path)["caught"] == 0
