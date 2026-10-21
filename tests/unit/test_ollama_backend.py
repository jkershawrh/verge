"""TDD — the real-model Ollama backend.

Red-first: written before verge.backends.ollama_backend existed. HTTP is
INJECTED (post callable) so unit tests are hermetic; real-call behavior is
covered by the CBT smoke test and the experiment runners against the live
local Ollama server.

Honesty model: real local models, kind "real-api", REAL token counts from
the server. No oracle — `reference` is deliberately absent (a real model
cannot be its own ground truth; the task's declared expectations and the
family reference are the oracles, via the engine's oracle seam).
"""

import json

import pytest

pytestmark = pytest.mark.unit

NOW = "2026-10-21T00:00:00Z"

VALID_PROPOSAL = {
    "steps": [
        {"step_id": "s0", "op": "map.get",
         "inputs": {"map": {"ref": "input"}, "key": "emails"}},
        {"step_id": "s1", "op": "list.map", "inputs": {"l": {"ref": "$s0"}},
         "config": {"op": "string.trim"}},
        {"step_id": "s2", "op": "list.map", "inputs": {"l": {"ref": "$s1"}},
         "config": {"op": "string.to_lower"}},
    ],
    "output_binding": {"normalized": {"ref": "$s2"}},
}


def _task():
    from verge.backends.families import FAMILIES

    fam = FAMILIES["data.string.normalize_email_list"]
    return {
        "task_id": "oll00000-0000-4000-8000-000000000000",
        "task_type": "data.string.normalize_email_list",
        "contract_version": "1.0.0",
        "input": fam["example_input"],
        "input_schema": fam["input_schema"],
        "output_schema": fam["output_schema"],
        "acceptance": {
            "properties": [],
            "test_cases": [{
                "name": "example", "input": fam["example_input"],
                "expected": fam["reference"](fam["example_input"]),
            }],
        },
        "provenance": {"origin": "test", "created_at": NOW},
    }


def _ok_response(content, pin=50, pout=17):
    def post(url, payload, timeout):
        return {"message": {"content": content},
                "prompt_eval_count": pin, "eval_count": pout}
    return post


def test_identity_is_real_api():
    from verge.backends.ollama_backend import OllamaBackend

    backend = OllamaBackend("granite3.3:2b", post=lambda u, p, t: {})
    ident = backend.identity()
    assert ident["kind"] == "real-api"
    assert "granite3.3:2b" in ident["identity"]


def test_solve_returns_contract_valid_trace_with_real_tokens():
    from verge.backends import OllamaBackend
    from verge.contracts import validate

    backend = OllamaBackend(
        "granite3.3:2b",
        post=_ok_response(json.dumps(VALID_PROPOSAL), pin=900, pout=180),
    )
    trace = backend.solve(_task(), seed=0, now=NOW)
    validate(trace, "verge.trace")
    assert trace["model"]["kind"] == "real-api"
    assert trace["steps"] == VALID_PROPOSAL["steps"]
    assert trace["cost"]["llm_calls"] == 1
    assert trace["cost"]["llm_tokens_in"] == 900
    assert trace["cost"]["llm_tokens_out"] == 180


def test_solve_retries_with_feedback_then_succeeds():
    from verge.backends import OllamaBackend

    calls = []

    def post(url, payload, timeout):
        calls.append(payload)
        if len(calls) == 1:
            return _ok_response("not json at all")(
                url, payload, timeout)
        # Second attempt: the feedback must have been included.
        assert any("not json" in json.dumps(m) for m in calls[1]["messages"])
        return _ok_response(json.dumps(VALID_PROPOSAL))(url, payload, timeout)

    backend = OllamaBackend("qwen2.5:1.5b", post=post)
    trace = backend.solve(_task(), seed=0, now=NOW)
    assert trace["cost"]["llm_calls"] == 2  # both attempts counted


def test_solve_gives_up_after_max_attempts_with_clear_error():
    from verge.backends import OllamaBackend

    backend = OllamaBackend(
        "qwen2.5:0.5b",
        post=_ok_response("{\"broken\": true}"),
        max_attempts=3,
    )
    with pytest.raises(NotImplementedError, match="valid trace"):
        backend.solve(_task(), seed=0, now=NOW)


def test_invalid_op_names_are_rejected_by_contract_feedback():
    from verge.backends import OllamaBackend

    bad = json.loads(json.dumps(VALID_PROPOSAL))
    bad["steps"][1]["op"] = "string.not_a_real_op"
    attempts = []

    def post(url, payload, timeout):
        attempts.append(payload)
        if len(attempts) == 1:
            return _ok_response(json.dumps(bad))(url, payload, timeout)
        return _ok_response(json.dumps(VALID_PROPOSAL))(url, payload, timeout)

    backend = OllamaBackend("granite3.3:2b", post=post)
    trace = backend.solve(_task(), seed=0, now=NOW)
    assert trace["cost"]["llm_calls"] == 2


def test_backend_has_no_oracle():
    from verge.backends import OllamaBackend

    backend = OllamaBackend("granite3.3:2b", post=lambda u, p, t: {})
    assert not callable(getattr(backend, "reference", None))


def test_string_steps_are_format_errors_not_crashes():
    """Adversarial robustness: a proposal whose steps are STRINGS (or any
    non-dict) is a retryable format error, never an AttributeError."""
    from verge.backends import OllamaBackend

    attempts = []

    def post(url, payload, timeout):
        attempts.append(payload)
        if len(attempts) == 1:
            return _ok_response('{"steps": ["s0", "s1"], '
                                '"output_binding": {"x": {"ref": "$s1"}}}')(
                url, payload, timeout)
        return _ok_response(json.dumps(VALID_PROPOSAL))(url, payload, timeout)

    backend = OllamaBackend("qwen2.5:7b", post=post)
    trace = backend.solve(_task(), seed=0, now=NOW)
    assert trace["cost"]["llm_calls"] == 2


def test_malformed_step_fields_are_format_errors():
    from verge.backends import OllamaBackend

    attempts = []

    def post(url, payload, timeout):
        attempts.append(payload)
        if len(attempts) == 1:
            bad = {"steps": [{"step_id": "s0", "op": "map.get",
                              "inputs": "not-a-dict"}],
                   "output_binding": {"x": {"ref": "$s0"}}}
            return _ok_response(json.dumps(bad))(url, payload, timeout)
        return _ok_response(json.dumps(VALID_PROPOSAL))(url, payload, timeout)

    backend = OllamaBackend("qwen2.5:7b", post=post)
    trace = backend.solve(_task(), seed=0, now=NOW)
    assert trace["cost"]["llm_calls"] == 2
    from verge.backends import OllamaBackend

    seen = {}

    def post(url, payload, timeout):
        seen.update(payload)
        return _ok_response(json.dumps(VALID_PROPOSAL))(url, payload, timeout)

    backend = OllamaBackend("granite3.3:2b", post=post)
    backend.solve(_task(), seed=0, now=NOW)
    assert seen["model"] == "granite3.3:2b"
    assert seen["stream"] is False
    assert seen["format"] == "json"
    assert seen["options"]["temperature"] == 0
    system = seen["messages"][0]["content"]
    assert "list.map" in system  # op catalog present
    assert "map.get" in system


def test_transport_errors_are_retried_not_crashes():
    """A gateway 502/timeout mid-run is a retryable transport error, never
    an unhandled exception that kills the experiment."""
    import urllib.error

    from verge.backends import OllamaBackend

    calls = []

    def post(url, payload, timeout):
        calls.append(payload)
        if len(calls) == 1:
            raise urllib.error.HTTPError(
                url, 502, "upstream connect failed", hdrs=None, fp=None)
        return _ok_response(json.dumps(VALID_PROPOSAL))(url, payload, timeout)

    backend = OllamaBackend("granite3.3:8b", post=post)
    trace = backend.solve(_task(), seed=0, now=NOW)
    assert trace["cost"]["llm_calls"] == 2


def test_transport_errors_exhaust_into_clean_failure():
    import urllib.error

    from verge.backends import OllamaBackend

    def post(url, payload, timeout):
        raise urllib.error.URLError("connection refused")

    backend = OllamaBackend("granite3.3:8b", post=post, max_attempts=2)
    with pytest.raises(NotImplementedError, match="transport"):
        backend.solve(_task(), seed=0, now=NOW)
