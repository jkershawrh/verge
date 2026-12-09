"""TDD — self-service domain kit API (Phase 5).

Red-first. Agents and platform users provision new domains via MCP.
The API validates the kit, provisions it, and returns the result.

Audit A4: provision_domain requires the admin role (mirroring
issue_token's gate) — provisioning writes filesystem state, so it is
not a consumer operation. The kit's ``metadata.name`` is validated
against a DNS-label pattern (path traversal refused, nothing created).
"""

import json

import pytest

pytestmark = pytest.mark.unit

ADMIN_TOKEN = "domain-admin-token"

VALID_KIT = {
    "metadata": {
        "name": "fraud-detection",
        "tenant": "acme",
        "description": "Real-time fraud screening for financial transactions",
    },
    "spec": {
        "collectors": [
            {"type": "kafka-connect-http", "config": {"url": "https://acme.com/fraud-events"}},
        ],
        "prompt_template": (
            "You are analyzing financial transactions for fraud indicators. "
            "Given a transaction (type, amount, origin, destination, channel), "
            "produce a structured risk assessment."
        ),
        "oracle": {
            "source": "cascade-memory",
            "recall_limit": 15,
            "consensus_threshold": 0.7,
        },
    },
}


def _client(tmp_path):
    from verge.gateway import create_gateway
    from fastapi.testclient import TestClient

    app = create_gateway(verge_root=tmp_path / "registry",
                         token=ADMIN_TOKEN)
    # Wire the provisioner
    from verge.domain_kit import DomainKitProvisioner

    provisioner = DomainKitProvisioner(platform_root=tmp_path / "domains")
    app.state.provisioner = provisioner
    return TestClient(app)


def _rpc(client, method, params=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params:
        body["params"] = params
    r = client.post("/mcp", json=body,
                    headers={"Authorization": f"Bearer {ADMIN_TOKEN}"})
    assert r.status_code == 200
    return r.json()


def _call(client, name, args):
    result = _rpc(client, "tools/call", {"name": name, "arguments": args})
    return json.loads(result["result"]["content"][0]["text"])


def test_provision_domain_tool_creates_kit(tmp_path):
    client = _client(tmp_path)
    result = _call(client, "provision_domain", {"kit": VALID_KIT})
    assert result["domain"] == "fraud-detection"
    assert "oracle_config" in result["provisioned"]
    assert result["kit_digest"]


def test_list_domains_tool(tmp_path):
    client = _client(tmp_path)
    _call(client, "provision_domain", {"kit": VALID_KIT})
    result = _call(client, "list_domains", {})
    assert any(d["name"] == "fraud-detection" for d in result["domains"])


def test_provision_rejects_invalid_kit(tmp_path):
    client = _client(tmp_path)
    result = _call(client, "provision_domain", {"kit": {"bad": "kit"}})
    assert "error" in result or result.get("provisioned") == []


def test_tenant_isolation(tmp_path):
    """Two tenants can have same-named domains without collision."""
    from verge.domain_kit import DomainKitProvisioner

    provisioner = DomainKitProvisioner(platform_root=tmp_path)
    kit_a = json.loads(json.dumps(VALID_KIT))
    kit_a["metadata"]["tenant"] = "acme"
    kit_b = json.loads(json.dumps(VALID_KIT))
    kit_b["metadata"]["tenant"] = "beta-corp"

    result_a = provisioner.provision(kit_a)
    result_b = provisioner.provision(kit_b)

    assert result_a["domain"] == "fraud-detection"
    assert result_b["domain"] == "fraud-detection"
    assert result_a["tenant"] == "acme"
    assert result_b["tenant"] == "beta-corp"
