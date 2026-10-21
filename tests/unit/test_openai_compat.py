"""TDD — the OpenAI-compatible transport (racmaas/LiteLLM/vLLM/KServe).

Red-first: written before verge.backends.openai_compat existed. Hermetic
via injected post; the racmaas gateway itself is exercised by the
experiment runners (bounded, owner-authorized — D-015).
"""

import json

import pytest

pytestmark = pytest.mark.unit

NOW = "2026-10-21T00:00:00Z"

VALID_PROPOSAL = {
    "steps": [
        {"step_id": "s0", "op": "map.get",
         "inputs": {"map": {"ref": "input"}, "key": "values"}},
        {"step_id": "s1", "op": "list.map", "inputs": {"l": {"ref": "$s0"}},
         "config": {"op": "number.abs"}},
        {"step_id": "s2", "op": "list.sum", "inputs": {"l": {"ref": "$s1"}}},
    ],
    "output_binding": {"total": {"ref": "$s2"}},
}


def _task():
    from verge.backends.families import FAMILIES

    fam = FAMILIES["data.number.abs_sum"]
    return {
        "task_id": "oai00000-0000-4000-8000-000000000000",
        "task_type": "data.number.abs_sum",
        "contract_version": "1.0.0",
        "input": fam["example_input"],
        "input_schema": fam["input_schema"],
        "output_schema": fam["output_schema"],
        "acceptance": {
            "properties": [],
            "test_cases": [{"name": "e", "input": fam["example_input"],
                            "expected": fam["reference"](fam["example_input"])}],
        },
        "provenance": {"origin": "test", "created_at": NOW},
    }


def _openai_ok(content, pin=800, pout=200):
    def post(url, payload, timeout):
        assert url.endswith("/chat/completions"), url
        return {
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": pin, "completion_tokens": pout},
        }
    return post


def test_identity_prefix_and_real_api_kind():
    from verge.backends import OpenAICompatBackend

    backend = OpenAICompatBackend(
        "claude-sonnet-4-6", url="http://127.0.0.1:8788/v1",
        identity_prefix="racmaas",
    )
    ident = backend.identity()
    assert ident["kind"] == "real-api"
    assert ident["identity"] == "racmaas:claude-sonnet-4-6@127.0.0.1:8788/v1"


def test_openai_transport_payload_shape_and_usage():
    from verge.backends import OpenAICompatBackend
    from verge.contracts import validate

    seen = {}

    def post(url, payload, timeout):
        seen.update(payload)
        return _openai_ok(json.dumps(VALID_PROPOSAL))(url, payload, timeout)

    backend = OpenAICompatBackend("claude-haiku-4-5", post=post)
    trace = backend.solve(_task(), seed=0, now=NOW)
    validate(trace, "verge.trace")
    # OpenAI payload shape: no ollama-specific fields; temperature 0.
    assert seen["model"] == "claude-haiku-4-5"
    assert seen["temperature"] == 0.0
    assert "format" not in seen and "stream" not in seen
    # Usage extracted from OpenAI fields.
    assert trace["cost"]["llm_tokens_in"] == 800
    assert trace["cost"]["llm_tokens_out"] == 200


def test_api_key_loaded_from_file(tmp_path):
    from verge.backends import OpenAICompatBackend

    key_file = tmp_path / "test.key"
    key_file.write_text("test-key-value-123\n")
    backend = OpenAICompatBackend(
        "claude-haiku-4-5", api_key_file=key_file,
        post=_openai_ok(json.dumps(VALID_PROPOSAL)),
    )
    assert backend._api_key == "test-key-value-123"
    # The key never leaks into identity or traces.
    assert "test-key-value-123" not in json.dumps(backend.identity())
    trace = backend.solve(_task(), seed=0, now=NOW)
    assert "test-key-value-123" not in json.dumps(trace)


def test_make_backend_parses_enmaas_spec():
    from verge.backends import OpenAICompatBackend, make_backend

    backend = make_backend("enmaas")
    assert isinstance(backend, OpenAICompatBackend)
    assert backend.identity()["identity"].startswith(
        "enmaas:rits/zai-org/glm-5-3"
    )
    assert backend.identity()["kind"] == "real-api"
    from verge.backends import OpenAICompatBackend, make_backend

    backend = make_backend("racmaas:claude-sonnet-4-6")
    assert isinstance(backend, OpenAICompatBackend)
    assert backend.identity()["identity"].startswith("racmaas:claude-sonnet-4-6")
    # Plain spec → Ollama transport.
    from verge.backends import OllamaBackend

    assert isinstance(make_backend("granite3.3:8b"), OllamaBackend)


def test_retry_feedback_works_over_openai_transport():
    from verge.backends import OpenAICompatBackend

    calls = []

    def post(url, payload, timeout):
        calls.append(payload)
        if len(calls) == 1:
            return _openai_ok("garbage not json")(url, payload, timeout)
        return _openai_ok(json.dumps(VALID_PROPOSAL))(url, payload, timeout)

    backend = OpenAICompatBackend("claude-sonnet-4-6", post=post)
    trace = backend.solve(_task(), seed=0, now=NOW)
    assert trace["cost"]["llm_calls"] == 2
    assert trace["cost"]["llm_tokens_in"] == 1600  # 800 × 2 attempts


def test_make_backend_parses_racmaas_spec():
    from verge.backends import OpenAICompatBackend, make_backend

    backend = make_backend("racmaas:claude-sonnet-4-6")
    assert isinstance(backend, OpenAICompatBackend)
    assert backend.identity()["identity"].startswith("racmaas:claude-sonnet-4-6")
    from verge.backends import OllamaBackend

    assert isinstance(make_backend("granite3.3:8b"), OllamaBackend)
