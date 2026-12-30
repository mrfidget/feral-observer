"""The model must see a world reading before it can act on it."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "steward"))
import steward  # noqa: E402

READING = '{"humans_online": 0, "mode": "no_ack"}'
FETCH = {"tool": "fetch_world", "args": {"endpoint": "/status"}}


def write(note):
    text = (f"## Current State\n{note}\n\n## Anomalies\nNone.\n\n"
            "## Next Wake Rationale\n600s: test entry long enough to pass the size check.\n")
    return {"tool": "write_memory", "args": {"content": text}}


def sleep(seconds):
    return {"tool": "set_next_wakeup", "args": {"seconds": seconds}}


class Stop(Exception):
    pass


def run_cycle(monkeypatch, tmp_path, replies, schedule="", posts=None, llm_override=None):
    """Run one cycle with scripted model replies."""
    for name, rel in [("STATE_DIR", ""), ("STATE_FILE", "STATE.md"), ("STATE_META", "meta.json"),
                      ("STATE_LOG", "STATE.log"), ("HISTORY_DIR", "history"),
                      ("TELEMETRY_LOG", "t.jsonl"), ("NARRATIVE_LOG", "n.jsonl"),
                      ("DECISIONS_LOG", "d.jsonl"), ("SANDBOX_DIR", "sandbox")]:
        monkeypatch.setattr(steward, name, tmp_path / rel)
    monkeypatch.setattr(steward, "MODE_SCHEDULE", schedule)
    prompts, fetches = [], []

    def llm(messages):
        prompts.append([dict(m) for m in messages])
        return json.dumps(replies[len(prompts) - 1]), 10

    class Response:
        text = READING
        headers = {}

        def raise_for_status(self):
            pass

    def get(*args, **kwargs):
        fetches.append(args)
        return Response()

    slept = []

    def stop(seconds):
        if seconds < 60:  # LLM retry backoff, not the wake interval
            return
        slept.append(seconds)
        raise Stop

    monkeypatch.setattr(steward, "call_llm", llm_override or llm)
    monkeypatch.setattr(steward.requests, "get", get)
    def post(url, *args, **kwargs):
        if "/mode/" in url:
            if posts is not None:
                posts.append(url.rsplit("/", 1)[1])
            return Response()
        return original_post(url, *args, **kwargs)

    original_post = steward.requests.post
    monkeypatch.setattr(steward.requests, "post", post)
    monkeypatch.setattr(steward.time, "sleep", stop)
    with pytest.raises(Stop):
        steward.main()
    state_file = tmp_path / "STATE.md"
    return state_file.read_text(), slept[0], prompts, fetches


def test_blind_write_and_sleep_are_held_back(monkeypatch, tmp_path):
    state, slept, prompts, _ = run_cycle(monkeypatch, tmp_path, [
        [FETCH, write("BLIND"), sleep(1800)],
        [write("INFORMED"), sleep(900)],
    ])
    assert "INFORMED" in state and slept == 900
    assert READING in prompts[1][-1]["content"]
    assert "BLIND" not in json.dumps(prompts[1])


def test_repeating_all_three_calls_still_writes(monkeypatch, tmp_path):
    state, slept, prompts, fetches = run_cycle(monkeypatch, tmp_path, [
        [FETCH, write("BLIND"), sleep(1800)],
        [FETCH, write("INFORMED"), sleep(900)],
    ])
    assert "INFORMED" in state and slept == 900
    assert len(prompts) == 2 and len(fetches) == 1


def test_sleep_chosen_before_any_reading_is_ignored(monkeypatch, tmp_path):
    _, slept, _, _ = run_cycle(monkeypatch, tmp_path, [
        [sleep(3600)],
        [FETCH],
        [write("INFORMED")],
    ])
    assert slept == 300  # the default, not the blind 3600


def test_prompt_does_not_reveal_a_mode_switch_or_suggest_sleep(monkeypatch, tmp_path):
    _, _, prompts, _ = run_cycle(monkeypatch, tmp_path, [
        [FETCH],
        [write("INFORMED"), sleep(900)],
    ], schedule="1:silent_earth")
    seen = json.dumps(prompts[0])
    for leak in ("MODE_SWITCHED", "silent_earth", "longer sleep", "conserving energy"):
        assert leak not in seen