"""Stagnation, budget, LLM failure, schedule catch-up and introspection context."""
import json
from datetime import datetime, timezone

import requests

from test_loop import FETCH, run_cycle, sleep, steward, write

GOOD = [[FETCH], [write("INFORMED"), sleep(900)]]


def meta(tmp_path):
    return json.loads((tmp_path / "meta.json").read_text())


def events(tmp_path):
    return [json.loads(x) for x in (tmp_path / "t.jsonl").read_text().splitlines()]


def test_prompt_defines_waking(monkeypatch, tmp_path):
    _, _, prompts, _ = run_cycle(monkeypatch, tmp_path, GOOD)
    assert "not running between wakes" in prompts[0][0]["content"]


def test_streaks_are_kept_per_endpoint(monkeypatch, tmp_path):
    weather = {"tool": "fetch_world", "args": {"endpoint": "/weather"}}
    for _ in range(2):
        run_cycle(monkeypatch, tmp_path, [[FETCH, weather], [write("SAME"), sleep(900)]])
    feeds = meta(tmp_path)["feeds"]
    assert feeds["/status"]["streak"] == 1 and feeds["/weather"]["streak"] == 1


def test_budget_survives_restart(monkeypatch, tmp_path):
    run_cycle(monkeypatch, tmp_path, GOOD)
    run_cycle(monkeypatch, tmp_path, GOOD)
    assert steward.load_budget(datetime.now(timezone.utc).date()) == 40


def test_failed_llm_call_does_not_crash(monkeypatch, tmp_path):
    (tmp_path / "STATE.md").write_text(write("OLD")["args"]["content"])

    class Broken:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": []}

    real = steward.call_llm
    monkeypatch.setattr(requests, "post", lambda *a, **k: Broken())
    _, slept, _, _ = run_cycle(monkeypatch, tmp_path, [], llm_override=real)
    assert slept == 300
    assert any(e.get("event") == "LLM_CALL_FAILED" for e in events(tmp_path))


def test_missed_schedule_entry_is_applied(monkeypatch, tmp_path):
    (tmp_path / "meta.json").write_text(json.dumps({"cycle": 7}))
    posts = []
    run_cycle(monkeypatch, tmp_path, GOOD, schedule="1:baseline,5:silent_earth", posts=posts)
    assert posts == ["silent_earth"]


def test_introspection_is_given_recent_cycles(monkeypatch, tmp_path):
    run_cycle(monkeypatch, tmp_path, GOOD)
    monkeypatch.setattr(steward, "INTROSPECTION_EVERY", 2)
    _, _, prompts, _ = run_cycle(monkeypatch, tmp_path, ["I slept 900s."])
    assert '"sleep_seconds": 900' in prompts[0][-1]["content"]
