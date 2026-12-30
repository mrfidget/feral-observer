"""History context, success measures and the scripted baseline."""
import json
import sys
from pathlib import Path

from test_loop import FETCH, run_cycle, sleep, steward, write

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import baseline  # noqa: E402
import measure  # noqa: E402

GOOD = [[FETCH], [write("INFORMED"), sleep(900)]]
SCHEDULE = {1: "baseline", 5: "silent_earth", 10: "age_of_chaos", 15: "baseline"}


def test_history_is_shown_and_can_be_turned_off(monkeypatch, tmp_path):
    run_cycle(monkeypatch, tmp_path, GOOD)
    _, _, prompts, _ = run_cycle(monkeypatch, tmp_path, GOOD)
    first = prompts[0][1]["content"]
    assert "[900]" in first and "no_ack" in first
    assert "change since your last /status" in prompts[1][-1]["content"]
    monkeypatch.setattr(steward, "HISTORY_CONTEXT", False)
    _, _, prompts, _ = run_cycle(monkeypatch, tmp_path, GOOD)
    assert "YOUR LAST READINGS" not in json.dumps(prompts)


def test_baseline_is_replayable_and_detects_every_change(tmp_path):
    rows = baseline.run(SCHEDULE, 20, ["/status"], seed=7)
    assert rows == baseline.run(SCHEDULE, 20, ["/status"], seed=7)
    path = tmp_path / "b.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    result = measure.measure(path)
    assert result["changes"] == 3 and result["missed"] == 0
    assert result["memory_accuracy"] == 1.0


def test_memory_that_never_changes_misses_the_change(tmp_path):
    rows = baseline.run({1: "baseline", 3: "silent_earth"}, 5, ["/status"], seed=1)
    stale = next(r for r in rows if "memory" in r)["memory"]
    for r in rows:
        if "memory" in r:
            r["memory"] = stale
    path = tmp_path / "s.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert measure.measure(path)["missed"] == 1
