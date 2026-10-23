"""TDD — reasoning-effort control for reasoning models over EnMaaS.

Found live on the pilot (2026-10-23): GLM 5.3 is a reasoning model; the
backend's chat payload set no reasoning controls, so solve prompts
generated minutes of chain-of-thought while the socket streamed — read
timeouts never fired, and submit_task hung indefinitely (every external
attempt died at the 50s load-balancer wall; localhost hung past 10
minutes). Measured on EnMaaS: a classify prompt runs 13.4s baseline vs
3.0s at ``reasoning_effort: low`` with identical answers.

Rules pinned here:
- ``make_enmaas`` backends default to ``reasoning_effort: low``
- the payload carries it when set, omits it when not
- the default is overridable (deliberation wanted for harder tasks)
"""

import pytest

pytestmark = pytest.mark.unit


def test_enmaas_backend_defaults_to_low_reasoning_effort(monkeypatch):
    from verge.backends import openai_compat

    monkeypatch.setattr(openai_compat, "_enmaas_key", lambda: "test-key")
    backend = openai_compat.make_enmaas()
    assert backend._reasoning_effort == "low"


def test_reasoning_effort_flows_into_the_payload(monkeypatch):
    from verge.backends import openai_compat

    monkeypatch.setattr(openai_compat, "_enmaas_key", lambda: "test-key")
    captured = {}

    def fake_post(url, payload, timeout, headers=None):
        captured["payload"] = payload
        return {"choices": [{"message": {"content": "ok"}}], "usage": {}}

    backend = openai_compat.make_enmaas(post=fake_post)
    backend._call([{"role": "user", "content": "hi"}])
    assert captured["payload"].get("reasoning_effort") == "low"


def test_reasoning_effort_overridable_and_omittable(monkeypatch):
    from verge.backends import openai_compat

    monkeypatch.setattr(openai_compat, "_enmaas_key", lambda: "test-key")
    captured = {}

    def fake_post(url, payload, timeout, headers=None):
        captured["payload"] = payload
        return {"choices": [{"message": {"content": "ok"}}], "usage": {}}

    high = openai_compat.make_enmaas(post=fake_post, reasoning_effort="high")
    high._call([{"role": "user", "content": "hi"}])
    assert captured["payload"]["reasoning_effort"] == "high"

    none = openai_compat.make_enmaas(post=fake_post, reasoning_effort=None)
    none._call([{"role": "user", "content": "hi"}])
    assert "reasoning_effort" not in captured["payload"]
