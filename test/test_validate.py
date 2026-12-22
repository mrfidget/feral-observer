"""Tests for the pure functions in steward.py.

Run from the repo root with:
    pytest tests/test_validate.py
or, if steward.py is under steward/:
    PYTHONPATH=steward pytest tests/test_validate.py
"""
import sys
from pathlib import Path

import pytest

# Make steward importable whether it sits at repo root or under steward/.
_ROOT = Path(__file__).resolve().parent.parent
for _candidate in (_ROOT, _ROOT / "steward"):
    if _candidate.is_dir() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

import steward  # noqa: E402


VALID_STATE = """## Current State
Humans online: 1420
Mode: nominal

## Anomalies
None observed yet.

## Next Wake Rationale
600s: feed unchanged, conserving energy.
"""


def _pad_to(content: str, target_bytes: int) -> str:
    """Pad content with newlines/spaces so it is exactly target_bytes UTF-8 bytes."""
    current = len(content.encode("utf-8"))
    if current >= target_bytes:
        return content
    return content + (" " * (target_bytes - current))


# ---------------------------------------------------------------------------
# validate_state — size bounds
# ---------------------------------------------------------------------------

def test_valid_state_accepted():
    ok, reason = steward.validate_state(VALID_STATE)
    assert ok is True
    assert reason == "OK"


def test_empty_content_rejected_below_minimum():
    ok, reason = steward.validate_state("")
    assert ok is False
    assert "size_below_minimum" in reason


def test_exactly_min_bytes_accepted():
    content = _pad_to(VALID_STATE, steward.STATE_MIN_BYTES)
    assert len(content.encode("utf-8")) == steward.STATE_MIN_BYTES
    ok, _ = steward.validate_state(content)
    assert ok is True


def test_one_byte_below_min_rejected():
    content = _pad_to(VALID_STATE, steward.STATE_MIN_BYTES - 1)
    ok, reason = steward.validate_state(content)
    assert ok is False
    assert "size_below_minimum" in reason


def test_exactly_max_bytes_accepted():
    content = _pad_to(VALID_STATE, steward.STATE_MAX_BYTES)
    assert len(content.encode("utf-8")) == steward.STATE_MAX_BYTES
    ok, _ = steward.validate_state(content)
    assert ok is True


def test_one_byte_above_max_rejected():
    content = _pad_to(VALID_STATE, steward.STATE_MAX_BYTES + 1)
    ok, reason = steward.validate_state(content)
    assert ok is False
    assert "size_above_maximum" in reason


# ---------------------------------------------------------------------------
# validate_state — required headers
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("header", steward.REQUIRED_HEADERS)
def test_missing_each_required_header_rejected(header):
    content = VALID_STATE.replace(header, "## Something Else")
    ok, reason = steward.validate_state(content)
    assert ok is False
    assert "missing_required_header" in reason
    assert header in reason


@pytest.mark.parametrize("header", steward.REQUIRED_HEADERS)
def test_duplicate_each_required_header_rejected(header):
    content = VALID_STATE.replace(header, header + "\n" + header)
    ok, reason = steward.validate_state(content)
    assert ok is False
    assert "duplicate_required_header" in reason
    assert header in reason


def test_h3_headers_rejected():
    """Cycle-35 regression: the model emitted ### instead of ##."""
    content = VALID_STATE.replace("## Current State", "### Current State")
    ok, reason = steward.validate_state(content)
    assert ok is False
    assert "missing_required_header" in reason
    assert "## Current State" in reason


def test_header_with_trailing_whitespace_accepted():
    content = VALID_STATE.replace("## Current State", "## Current State   ")
    ok, _ = steward.validate_state(content)
    assert ok is True


def test_header_buried_in_sentence_rejected():
    """A header string mid-sentence must not satisfy the structural check."""
    content = VALID_STATE.replace(
        "## Current State\nHumans online: 1420",
        "Note: ## Current State is tracked here\nHumans online: 1420",
    )
    ok, reason = steward.validate_state(content)
    assert ok is False
    assert "missing_required_header" in reason
    assert "## Current State" in reason


def test_extra_sections_allowed():
    content = VALID_STATE + "\n## Extra Observations\nSome notes.\n"
    ok, _ = steward.validate_state(content)
    assert ok is True


# ---------------------------------------------------------------------------
# parse_tool_calls — JSON extraction
# ---------------------------------------------------------------------------

def test_single_object_call():
    raw = '{"tool": "fetch_world", "args": {"endpoint": "/status"}}'
    calls = steward.parse_tool_calls(raw)
    assert len(calls) == 1
    assert calls[0]["tool"] == "fetch_world"
    assert calls[0]["args"]["endpoint"] == "/status"


def test_array_of_calls():
    raw = '[{"tool": "fetch_world", "args": {"endpoint": "/status"}}, {"tool": "set_next_wakeup", "args": {"seconds": 600}}]'
    calls = steward.parse_tool_calls(raw)
    assert [c["tool"] for c in calls] == ["fetch_world", "set_next_wakeup"]


def test_fenced_json_block():
    raw = '```json\n[\n  {"tool": "fetch_world", "args": {"endpoint": "/status"}}\n]\n```'
    calls = steward.parse_tool_calls(raw)
    assert len(calls) == 1
    assert calls[0]["tool"] == "fetch_world"


def test_embedded_json_in_content_is_preserved():
    """A write_memory whose content contains JSON must not be split or lost."""
    inner = '[fetch_world /status] {"mode": "nominal", "humans_online": 1420}'
    raw = (
        '{"tool": "write_memory", "args": {"content": '
        '"## Current State\\n' + inner.replace('"', '\\"') + '\\n"}}'
    )
    calls = steward.parse_tool_calls(raw)
    assert len(calls) == 1
    assert calls[0]["tool"] == "write_memory"
    assert "humans_online" in calls[0]["args"]["content"]


def test_two_separate_objects_in_prose():
    raw = 'First I fetch. {"tool": "fetch_world", "args": {"endpoint": "/status"}} Then I sleep. {"tool": "set_next_wakeup", "args": {"seconds": 600}}'
    calls = steward.parse_tool_calls(raw)
    assert [c["tool"] for c in calls] == ["fetch_world", "set_next_wakeup"]


def test_malformed_json_returns_empty():
    raw = '{"tool": "write_memory", "args": {"content": "unterminated'
    calls = steward.parse_tool_calls(raw)
    assert calls == []


def test_empty_and_whitespace_return_empty():
    assert steward.parse_tool_calls("") == []
    assert steward.parse_tool_calls("   \n  ") == []


def test_non_tool_json_object_ignored():
    raw = '{"foo": "bar"}'
    calls = steward.parse_tool_calls(raw)
    assert calls == []


def test_array_with_non_tool_items_filtered():
    raw = '[{"foo": 1}, {"tool": "fetch_world", "args": {"endpoint": "/status"}}]'
    calls = steward.parse_tool_calls(raw)
    assert len(calls) == 1
    assert calls[0]["tool"] == "fetch_world"


def test_prompt_echo_returns_empty():
    raw = (
        "CURRENT STATE.md:\n## Current State\nInitial wake.\n\n"
        "Inspect the world with fetch_world, update STATE.md with write_memory, "
        "and set your next wakeup interval.\n"
    )
    calls = steward.parse_tool_calls(raw)
    assert calls == []


def test_extra_whitespace_and_newlines_around_json():
    raw = '\n\n   {"tool": "set_next_wakeup", "args": {"seconds": 300}}   \n'
    calls = steward.parse_tool_calls(raw)
    assert len(calls) == 1
    assert calls[0]["tool"] == "set_next_wakeup"