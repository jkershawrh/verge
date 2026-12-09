"""TDD — path traversal hardening (audit A4).

Two unsanitized strings reached the filesystem through gateway tools:

- ``consume_events`` joined ``events_root / f"{topic}.jsonl"`` with an
  unsanitized ``topic``: ``../executions`` read the registry's execution
  log (or any .jsonl outside the events root), and an absolute path
  discarded the root entirely.
- ``provision_domain`` passed ``metadata.name`` unchecked into the
  domain-kit provisioner, which mkdirs/writes under
  ``<root>/domains/<name>`` — and it had no role gate at all, so any
  authenticated principal could scribble directories.

The fix, pinned here red-first: topics and kit names are validated
against strict safe patterns, the resolved final path is containment-
checked inside its root (defense in depth), provision_domain requires
the admin role, and every refusal creates nothing on disk.
"""

import json

import pytest

pytestmark = pytest.mark.unit

TOKEN = "traversal-test-token"


def _client(tmp_path):
    from fastapi.testclient import TestClient

    from verge.gateway import create_gateway

    return TestClient(create_gateway(
        verge_root=tmp_path / "registry", token=TOKEN))


def _call(client, name, args, token=TOKEN):
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": name, "arguments": args}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200, r.text
    return json.loads(r.json()["result"]["content"][0]["text"])


def _kit(name):
    return {
        "metadata": {"name": name, "tenant": "acme",
                     "description": "traversal probe"},
        "spec": {"prompt_template": "probe"},
    }


# ─── consume_events: unsanitized topic → arbitrary .jsonl read ────────


def _write_secret(path, marker: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"secret": marker}) + "\n")


@pytest.mark.parametrize("topic", [
    "../executions",
    "tasks/../executions",
])
def test_consume_events_rejects_dotdot_traversal(tmp_path, topic):
    """:code:`../`-shaped topics must not read .jsonl files outside the
    events root (pre-fix: the registry's execution log was readable)."""
    client = _client(tmp_path)
    marker = "leak-me-if-you-can"
    # A sensitive file OUTSIDE the events root but reachable via ../
    # from it (events_root = <registry>/events).
    _write_secret(tmp_path / "registry" / "executions.jsonl", marker)

    result = _call(client, "consume_events", {"topic": topic})

    assert "error" in result, result
    assert result["events"] == []
    assert marker not in json.dumps(result)


def test_consume_events_rejects_absolute_path(tmp_path):
    """An absolute topic discards the events root entirely on join —
    it must be refused (pre-fix: any absolute .jsonl was readable)."""
    client = _client(tmp_path)
    marker = "absolute-path-secret"
    outside = tmp_path / "outside.jsonl"
    _write_secret(outside, marker)

    result = _call(client, "consume_events",
                   {"topic": str(tmp_path / "outside")})

    assert "error" in result, result
    assert result["events"] == []
    assert marker not in json.dumps(result)


@pytest.mark.parametrize("topic", [
    "..",
    ".",
    "a/b",
    "a\\b",
    ".hidden",
    "%2e%2e%2fexecutions",
])
def test_consume_events_rejects_unsafe_topic_shapes(tmp_path, topic):
    """Unsafe topic shapes — parent refs, path separators (both kinds),
    leading dots and URL-encoded traversal sent as data — are refused
    with a typed error, never silently looked up."""
    client = _client(tmp_path)

    result = _call(client, "consume_events", {"topic": topic})

    assert "error" in result, (
        f"topic {topic!r} must be rejected with an error, got {result}"
    )
    assert result["events"] == []


def test_consume_events_allows_ordinary_dotted_topics(tmp_path):
    """Validation must not over-block: real topics like
    'tasks.completed' (letters/digits/dots/underscore/hyphen) still read."""
    from verge.kafka_publisher import EventPublisher

    publisher = EventPublisher(root=tmp_path / "registry" / "events")
    publisher.publish("tasks.completed", {"capability_id": "cap1"})
    client = _client(tmp_path)

    result = _call(client, "consume_events",
                   {"topic": "tasks.completed", "limit": 10})

    assert result.get("events"), result
    assert "error" not in result


# ─── provision_domain: unchecked name + missing role gate ─────────────


def _kits_on_disk(tmp_path):
    return sorted(str(p) for p in tmp_path.rglob("kit.json"))


def test_provision_domain_requires_admin_role(tmp_path):
    """provision_domain is a mutating platform operation: a producer (or
    any non-admin) is refused and nothing is created (pre-fix: anyone
    authenticated could provision)."""
    from verge.auth import TokenStore

    client = _client(tmp_path)
    store = TokenStore(tmp_path / "tokens")  # the gateway's sibling store
    producer = store.issue("producer-1", "producer", "t1")

    result = _call(client, "provision_domain", {"kit": _kit("legit-name")},
                   token=producer.token)

    assert result.get("status") == "refused", result
    assert "admin" in result.get("note", "").lower()
    assert _kits_on_disk(tmp_path) == [], "a refused provision created files"


def test_provision_domain_rejects_traversal_names(tmp_path):
    """metadata.name is validated against a DNS-label pattern before any
    mkdir/write: traversal-shaped names are refused and create nothing
    (pre-fix: '../../evil' escaped the domains root)."""
    client = _client(tmp_path)

    for name in ("../evil", "..", "a/b"):
        result = _call(client, "provision_domain", {"kit": _kit(name)})
        assert "error" in result or result.get("status") == "refused", (
            f"name {name!r} was not refused: {result}"
        )

    assert _kits_on_disk(tmp_path) == [], (
        "traversal kit names must not create any files"
    )
    assert not (tmp_path / "evil").exists()


def test_provision_domain_rejects_absolute_name(tmp_path):
    """An absolute metadata.name escapes the domains root on join — the
    classic write-anywhere primitive. Refused, nothing written."""
    client = _client(tmp_path)
    target = tmp_path / "pwned"

    result = _call(client, "provision_domain",
                   {"kit": _kit(str(target))})

    assert "error" in result or result.get("status") == "refused", result
    assert not target.exists(), "an absolute kit name created a directory"


def test_provision_domain_rejects_non_dns_label_names(tmp_path):
    """Even without traversal, only DNS-label-shaped names (lowercase
    alphanumerics and hyphens) are accepted."""
    client = _client(tmp_path)

    for name in ("Upper-Case", "under_score", "dot.ted", "-leading", ""):
        result = _call(client, "provision_domain", {"kit": _kit(name)})
        assert "error" in result or result.get("status") == "refused", (
            f"name {name!r} was not refused: {result}"
        )

    assert _kits_on_disk(tmp_path) == []


def test_provision_domain_accepts_modern_dns_labels(tmp_path):
    """Control: valid kit names keep provisioning cleanly."""
    client = _client(tmp_path)

    result = _call(client, "provision_domain",
                   {"kit": _kit("fraud-detection-2")})

    assert result.get("domain") == "fraud-detection-2", result
    assert _kits_on_disk(tmp_path), "the valid kit must be provisioned"
