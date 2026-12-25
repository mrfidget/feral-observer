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

VALID_DECISION = {
    "observations": ["feed unchanged", "streak=15"],
    "hypotheses": ["world is in baseline", "nothing warrants attention"],
    "options_considered": [
        {"seconds": 600, "pros": "conserves energy"},
        {"seconds": 1800, "pros": "more conservation"},
    ],
    "chosen": 1800,
    "change_trigger": "stagnant_streak hit 3",
    "confidence": "high",
}

def _pad_to(content: str, target_bytes: int) -> str:
    """Return content adjusted (padded or truncated) to exactly target_bytes UTF-8 bytes."""
    data = content.encode("utf-8")
    if len(data) >= target_bytes:
        return data[:target_bytes].decode("utf-8", errors="ignore")
    return content + (" " * (target_bytes - len(data)))


# A minimal valid state containing all three required headers; padded to exactly
# STATE_MIN_BYTES in the boundary test. 62 bytes before padding.
MIN_VALID_STATE = (
    "## Current State\nx\n## Anomalies\nx\n## Next Wake Rationale\nx\n"
)

def test_valid_state_accepted():
    ok, reason = steward.validate_state(VALID_STATE)
    assert ok is True
    assert reason == "OK"


def test_empty_content_rejected_below_minimum():
    ok, reason = steward.validate_state("")
    assert ok is False
    assert "size_below_minimum" in reason


def test_exactly_min_bytes_accepted():
    content = _pad_to(MIN_VALID_STATE, steward.STATE_MIN_BYTES)
    assert len(content.encode("utf-8")) == steward.STATE_MIN_BYTES
    ok, reason = steward.validate_state(content)
    assert ok is True, reason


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

# ---------------------------------------------------------------------------
# validate_decision_record
# ---------------------------------------------------------------------------

def test_valid_decision_record_accepted():
    ok, reason = steward.validate_decision_record(VALID_DECISION)
    assert ok is True
    assert reason == "OK"


def test_decision_minimal_valid():
    minimal = {
        "observations": ["x"],
        "hypotheses": ["y"],
        "chosen": 600,
        "change_trigger": "t",
        "confidence": "low",
    }
    ok, _ = steward.validate_decision_record(minimal)
    assert ok is True


def test_decision_options_optional_and_null_ok():
    d = dict(VALID_DECISION)
    d.pop("options_considered", None)
    ok, _ = steward.validate_decision_record(d)
    assert ok is True
    d2 = dict(VALID_DECISION)
    d2["options_considered"] = None
    ok2, _ = steward.validate_decision_record(d2)
    assert ok2 is True


def test_decision_non_dict_rejected():
    ok, reason = steward.validate_decision_record("not a dict")
    assert ok is False
    assert "args_not_object" in reason


def test_decision_missing_observations_rejected():
    d = dict(VALID_DECISION)
    d.pop("observations")
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "observations_required_list" in reason


def test_decision_empty_observations_rejected():
    d = dict(VALID_DECISION)
    d["observations"] = []
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "observations_required_list" in reason


def test_decision_non_string_observation_rejected():
    d = dict(VALID_DECISION)
    d["observations"] = [123]
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "observations_must_be_nonempty_strings" in reason


def test_decision_too_many_observations_rejected():
    d = dict(VALID_DECISION)
    d["observations"] = [f"o{i}" for i in range(steward.DECISION_MAX_ITEMS + 1)]
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "observations_too_many" in reason


def test_decision_long_observation_rejected():
    d = dict(VALID_DECISION)
    d["observations"] = ["x" * (steward.DECISION_MAX_STRING + 1)]
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "observation_too_long" in reason


def test_decision_missing_hypotheses_rejected():
    d = dict(VALID_DECISION)
    d.pop("hypotheses")
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "hypotheses_required_list" in reason


def test_decision_empty_hypotheses_rejected():
    d = dict(VALID_DECISION)
    d["hypotheses"] = []
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "hypotheses_required_list" in reason


def test_decision_option_seconds_out_of_range_rejected():
    d = dict(VALID_DECISION)
    d["options_considered"] = [{"seconds": 30, "pros": "too short"}]
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "option_seconds_out_of_range" in reason


def test_decision_option_not_object_rejected():
    d = dict(VALID_DECISION)
    d["options_considered"] = ["600"]
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "option_must_be_object" in reason


def test_decision_chosen_out_of_range_low_rejected():
    d = dict(VALID_DECISION)
    d["chosen"] = 59
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "chosen_out_of_range" in reason


def test_decision_chosen_out_of_range_high_rejected():
    d = dict(VALID_DECISION)
    d["chosen"] = 3601
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "chosen_out_of_range" in reason


def test_decision_chosen_non_int_rejected():
    d = dict(VALID_DECISION)
    d["chosen"] = "1800"
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "chosen_out_of_range" in reason


def test_decision_missing_trigger_rejected():
    d = dict(VALID_DECISION)
    d.pop("change_trigger")
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "change_trigger_required" in reason


def test_decision_empty_trigger_rejected():
    d = dict(VALID_DECISION)
    d["change_trigger"] = "   "
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "change_trigger_required" in reason


def test_decision_long_trigger_rejected():
    d = dict(VALID_DECISION)
    d["change_trigger"] = "x" * (steward.DECISION_MAX_TRIGGER + 1)
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "change_trigger_too_long" in reason


def test_decision_bad_confidence_rejected():
    d = dict(VALID_DECISION)
    d["confidence"] = "certain"
    ok, reason = steward.validate_decision_record(d)
    assert ok is False
    assert "confidence_must_be_low_medium_high" in reason


# ---------------------------------------------------------------------------
# extract_rationale
# ---------------------------------------------------------------------------

def test_extract_rationale_from_valid_state():
    text = steward.extract_rationale(VALID_STATE)
    assert "600s: feed unchanged, conserving energy." in text


def test_extract_rationale_no_section_returns_empty():
    assert steward.extract_rationale("## Current State\nNo rationale here.") == ""


def test_extract_rationale_stops_at_next_header():
    content = (
        "## Current State\nx\n\n## Next Wake Rationale\n600s: reason here.\n\n"
        "## Extra Section\nnot part of rationale\n"
    )
    text = steward.extract_rationale(content)
    assert "600s: reason here." in text
    assert "not part of rationale" not in text

# ---------------------------------------------------------------------------
# validate_state — literal escaped newlines diagnostic
# ---------------------------------------------------------------------------

def test_literal_escaped_newlines_rejected():
    content = VALID_STATE.replace("\n", "\\n")
    ok, reason = steward.validate_state(content)
    assert ok is False
    assert "literal_escaped_newlines_detected" in reason


def test_real_newlines_accepted():
    ok, reason = steward.validate_state(VALID_STATE)
    assert ok is True
    assert reason == "OK"


def test_escaped_newlines_detected_before_header_check():
    # A document that is otherwise header-complete and large enough to pass the
    # size check, but uses literal \n sequences instead of real newlines.
    content = (
        "## Current State\\n" + ("x" * 60) + "\\n\\n"
        "## Anomalies\\n" + ("x" * 60) + "\\n\\n"
        "## Next Wake Rationale\\n" + ("x" * 60) + "\\n"
    )
    ok, reason = steward.validate_state(content)
    assert ok is False
    assert "literal_escaped_newlines_detected" in reason
    assert "missing_required_header" not in reason