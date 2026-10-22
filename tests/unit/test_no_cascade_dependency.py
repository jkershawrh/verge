"""TDD — the platform must run without the cascade_compression package.

The container image does not install cascade_compression; Cascade is
deliberately optional (not deployed for the pilot — the user's call).
Every code path must degrade to the compat lane instead of importing
the package.

Found live on OpenShift (verge-pilot, infra01): submit_task returned
``ModuleNotFoundError: No module named 'cascade_compression'`` because
the compat lane reused ``VergeTaskAgent.process``, which imports the
cascade protocol unguarded. The compat lane must classify without
constructing cascade protocol objects.
"""

import importlib.abc
import json
import sys

import pytest

pytestmark = pytest.mark.unit

TASK = {
    "task_type": "data.string.normalize_email_list",
    "input": {"emails": ["  Alice@Example.COM "]},
    "input_schema": {
        "type": "object", "required": ["emails"],
        "properties": {"emails": {"type": "array", "items": {"type": "string"}}},
    },
    "output_schema": {
        "type": "object", "required": ["normalized"],
        "properties": {"normalized": {"type": "array", "items": {"type": "string"}}},
    },
    "example_input": {"emails": [" Bob@Example.COM "]},
    "example_expected": {"normalized": ["bob@example.com"]},
}


class _CascadeBlocker(importlib.abc.MetaPathFinder):
    """Simulate an environment without cascade_compression installed.

    Also has to evict any cached modules: function-level imports
    succeed from sys.modules even when the finder is blocked.
    """

    BLOCKED_PREFIX = "cascade_compression"

    def find_spec(self, name, path=None, target=None):
        if name == self.BLOCKED_PREFIX or name.startswith(self.BLOCKED_PREFIX + "."):
            raise ModuleNotFoundError(f"No module named '{name}'", name=name)
        return None


@pytest.fixture
def without_cascade():
    blocker = _CascadeBlocker()
    saved = {
        k: v for k, v in sys.modules.items()
        if k == _CascadeBlocker.BLOCKED_PREFIX
        or k.startswith(_CascadeBlocker.BLOCKED_PREFIX + ".")
    }
    for key in saved:
        del sys.modules[key]
    sys.meta_path.insert(0, blocker)
    try:
        yield
    finally:
        sys.meta_path.remove(blocker)
        sys.modules.update(saved)


def _submit(client, task):
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "submit_task", "arguments": task}},
        headers={"Authorization": "Bearer t"},
    )
    assert r.status_code == 200, r.text
    envelope = r.json()
    assert envelope.get("error") is None, envelope.get("error")
    return json.loads(envelope["result"]["content"][0]["text"])


def test_submit_task_works_without_cascade_compression(tmp_path, without_cascade):
    from fastapi.testclient import TestClient

    from verge.gateway import create_gateway

    app = create_gateway(token="t", verge_root=tmp_path / "registry")
    client = TestClient(app)

    first = _submit(client, TASK)
    assert first["error"] is None, first["error"]
    assert first["status"] == "ok", first
    assert first["output"] == {"normalized": ["alice@example.com"]}, first
    assert first["created_capability"] is True, first

    # Second submit of the same task must be a registry (cache) hit with
    # zero LLM calls — the entire point of the platform.
    second = _submit(client, TASK)
    assert second["error"] is None, second["error"]
    assert second["status"] == "ok", second
    assert second["lane"] == "registry", second
    assert second["llm_calls"] == 0, second
    assert second["created_capability"] is False, second
