"""TDD — the solve prompt must show the model the full acceptance criteria.

Found while running the live PR-classify pilot: the user prompt included
only the FIRST test case and no acceptance property descriptions, while
the verifier deep-compares ALL declared cases. The model was asked to
satisfy four boundaries having seen one — an information asymmetry that
guarantees multi-boundary failures (the PR rule said ready_to_merge for
a 150-file refactor because the model never saw the large-PR case or
the rules).

Fix: the prompt includes every declared test case and every acceptance
property description. The model's job on a criteria-declared task
becomes transcription (read the rules, see the cases, implement), which
the verifier then enforces case-by-case.
"""

import pytest

pytestmark = pytest.mark.unit


def _task():
    return {
        "task_type": "demo.triage",
        "input_schema": {"type": "object", "required": ["x"],
                         "properties": {"x": {"type": "integer"}}},
        "output_schema": {"type": "object", "required": ["y"],
                          "properties": {"y": {"type": "string"}}},
        "acceptance": {
            "properties": [
                {"description": "x > 100 maps to large",
                 "kind": "invariant", "expression": None},
                {"description": "x < 0 maps to negative",
                 "kind": "invariant", "expression": None},
            ],
            "test_cases": [
                {"name": "small", "input": {"x": 1}, "expected": {"y": "small"}},
                {"name": "large", "input": {"x": 500}, "expected": {"y": "large"}},
                {"name": "negative", "input": {"x": -3}, "expected": {"y": "negative"}},
            ],
        },
    }


def _backend():
    from verge.backends.ollama_backend import OllamaBackend

    return OllamaBackend("test-model", "http://localhost:1")


def test_prompt_includes_all_test_cases():
    prompt = _backend()._user_prompt(_task())
    assert '"small"' in prompt or "small" in prompt
    assert '"large"' in prompt or "large" in prompt
    assert '"negative"' in prompt or "negative" in prompt
    assert prompt.count("Expected output:") >= 3


def test_prompt_includes_property_descriptions():
    prompt = _backend()._user_prompt(_task())
    assert "x > 100 maps to large" in prompt
    assert "x < 0 maps to negative" in prompt
