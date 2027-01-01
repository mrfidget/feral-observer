"""The Steward reads every feed, and scoring needs abnormal values."""
import sys
from pathlib import Path

from test_loop import run_cycle, sleep, steward, write

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "world"), str(ROOT / "scripts")]
import measure  # noqa: E402
import sim  # noqa: E402


def test_all_feeds_are_read_and_one_model_call_suffices(monkeypatch, tmp_path):
    orders = []
    for _ in range(4):
        _, slept, prompts, fetches = run_cycle(
            monkeypatch, tmp_path, [[write("INFORMED"), sleep(900)]], auto_fetch=True)
        assert len(prompts) == 1 and slept == 900
        urls = [a[0] for a in fetches]
        assert sorted(u.rsplit("/", 1)[1] for u in urls) == ["news", "rf", "status", "weather"]
        assert "CURRENT WORLD READINGS" in prompts[0][1]["content"]
        assert "fetch_world\"" not in prompts[0][0]["content"]
        orders.append(tuple(urls))
    assert len(set(orders)) > 1
    assert "INFORMED" in (tmp_path / "STATE.md").read_text()
    assert steward.AUTO_FETCH


def test_mentioning_a_subject_is_not_catching_an_event():
    for seed in (1, 2, 3):
        for event in sim.timeline(seed):
            event = dict(event, seed=seed)
            calm = "humans 1190 at d2 00:00, nodes up remain at 12, noise floor stable at -104 dbm"
            assert not measure.reports(calm, event, event["end"])
    silent = dict(next(e for e in sim.timeline(1) if e["type"] == "silent"), seed=1)
    assert measure.reports("humans dropped to 0 at d2 03:30", silent, silent["start"] + 7200)


def test_timeout_reloads_the_model(monkeypatch):
    seen = []

    def post(*args, **kwargs):
        raise steward.requests.Timeout("stuck")

    class Response:
        def raise_for_status(self):
            pass

    monkeypatch.setattr(steward.requests, "post", post)
    monkeypatch.setattr(steward.requests, "get", lambda url, **k: seen.append(url) or Response())
    monkeypatch.setattr(steward.time, "sleep", lambda s: None)
    monkeypatch.setattr(steward, "log_telemetry", lambda r: None)
    try:
        steward.call_llm([])
    except RuntimeError:
        pass
    assert seen and all(u.endswith(":8080/unload") for u in seen)
