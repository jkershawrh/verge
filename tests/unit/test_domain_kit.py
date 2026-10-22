"""TDD — domain kit provisioning (Phase 4)."""

import json

import pytest

pytestmark = pytest.mark.unit


def test_provision_observability_kit(tmp_path):
    from verge.domain_kit import OBSERVABILITY_KIT, DomainKitProvisioner

    provisioner = DomainKitProvisioner(platform_root=tmp_path)
    result = provisioner.provision(OBSERVABILITY_KIT)

    assert result["domain"] == "observability-ops"
    assert "oracle_config" in result["provisioned"]
    assert "prompt_template" in result["provisioned"]
    assert "domain_pack" in result["provisioned"]
    assert "collectors" in result["provisioned"]
    assert result["kit_digest"]

    # Files exist on disk
    domain_dir = tmp_path / "domains" / "observability-ops"
    assert (domain_dir / "kit.json").exists()
    assert (domain_dir / "oracle.json").exists()
    assert (domain_dir / "prompt.txt").exists()
    assert (domain_dir / "domain_pack.json").exists()
    assert (domain_dir / "collectors.json").exists()


def test_list_and_get_domains(tmp_path):
    from verge.domain_kit import OBSERVABILITY_KIT, DomainKitProvisioner

    provisioner = DomainKitProvisioner(platform_root=tmp_path)
    provisioner.provision(OBSERVABILITY_KIT)

    domains = provisioner.list_domains()
    assert len(domains) == 1
    assert domains[0]["name"] == "observability-ops"

    kit = provisioner.get_domain("observability-ops")
    assert kit is not None
    assert kit["metadata"]["name"] == "observability-ops"


def test_get_unknown_domain_returns_none(tmp_path):
    from verge.domain_kit import DomainKitProvisioner

    provisioner = DomainKitProvisioner(platform_root=tmp_path)
    assert provisioner.get_domain("nonexistent") is None


def test_oracle_config_stored_correctly(tmp_path):
    from verge.domain_kit import OBSERVABILITY_KIT, DomainKitProvisioner

    provisioner = DomainKitProvisioner(platform_root=tmp_path)
    provisioner.provision(OBSERVABILITY_KIT)

    oracle = json.loads(
        (tmp_path / "domains" / "observability-ops" / "oracle.json").read_text()
    )
    assert oracle["source"] == "cascade-memory"
    assert oracle["recall_limit"] == 10
    assert oracle["consensus_threshold"] == 0.6


def test_kit_produces_valid_prompt_and_pack(tmp_path):
    from verge.domain_kit import OBSERVABILITY_KIT, DomainKitProvisioner

    provisioner = DomainKitProvisioner(platform_root=tmp_path)
    provisioner.provision(OBSERVABILITY_KIT)

    prompt = (tmp_path / "domains" / "observability-ops" / "prompt.txt").read_text()
    assert "enriching observability signals" in prompt
    assert "Kubernetes" in prompt

    pack = json.loads(
        (tmp_path / "domains" / "observability-ops" / "domain_pack.json").read_text()
    )
    assert "event_unhealthy" in pack["signal_types"]
    assert len(pack["nano_rules"]) >= 1
