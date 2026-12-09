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


# ─── audit A4 follow-up: the provisioner itself validates names ────────
#
# The gateway tool gates ``metadata.name`` at the call boundary, but
# DomainKitProvisioner is callable directly (scripts, tests, future code
# paths); an unchecked name reaches ``<root>/domains/<name>`` with mkdir
# and writes, which is a write primitive. The provisioner must refuse
# unsafe names itself and create nothing on violation.


@pytest.mark.parametrize("bad_name", [
    "../../escape",   # parent traversal out of the root
    "..",             # bare parent ref → the root itself
    ".",              # the domains dir itself
    "UPPER",          # not a DNS label
    "Mixed-Case",     # the case rule applies to every character
    "a.b",            # dots are separators — refused outright
    "with space",     # whitespace
    "",               # empty
    "x" * 64,         # one past the 63-char label bound
])
def test_provision_refuses_unsafe_names(tmp_path, bad_name):
    """Unsafe metadata.name → InvalidDomainName, nothing created (A4)."""
    from verge.domain_kit import DomainKitProvisioner, InvalidDomainName

    provisioner = DomainKitProvisioner(platform_root=tmp_path)
    kit = {"metadata": {"name": bad_name}, "spec": {}}
    with pytest.raises(InvalidDomainName):
        provisioner.provision(kit)
    # a refused kit creates nothing under the platform root
    assert not (tmp_path / "domains").exists()
    assert list(tmp_path.rglob("*")) == []


def test_provision_refuses_absolute_path_name(tmp_path):
    """An absolute metadata.name replaces the domains prefix entirely."""
    from verge.domain_kit import DomainKitProvisioner, InvalidDomainName

    stolen = tmp_path / "stolen"
    provisioner = DomainKitProvisioner(platform_root=tmp_path)
    kit = {"metadata": {"name": str(stolen)}, "spec": {}}
    with pytest.raises(InvalidDomainName):
        provisioner.provision(kit)
    assert not stolen.exists()
    assert list(tmp_path.rglob("*")) == []


def test_provision_refuses_non_string_name(tmp_path):
    """Untrusted kits may carry non-string names; refuse, don't TypeError."""
    from verge.domain_kit import DomainKitProvisioner, InvalidDomainName

    provisioner = DomainKitProvisioner(platform_root=tmp_path)
    for bad in (123, None):
        with pytest.raises(InvalidDomainName):
            provisioner.provision({"metadata": {"name": bad}, "spec": {}})
    assert list(tmp_path.rglob("*")) == []


def test_provision_refuses_name_resolving_outside_root(tmp_path):
    """Defense in depth: even a DNS-clean name must not escape the root
    through a symlinked ``domains`` directory."""
    from verge.domain_kit import DomainKitProvisioner, InvalidDomainName

    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "platform"
    root.mkdir()
    (root / "domains").symlink_to(outside)
    provisioner = DomainKitProvisioner(platform_root=root)
    kit = {"metadata": {"name": "trapped"}, "spec": {}}
    with pytest.raises(InvalidDomainName):
        provisioner.provision(kit)
    assert list(outside.rglob("*")) == []  # nothing written through the link
    assert not (root / "domains" / "trapped").exists()


def test_provision_valid_names_still_provision(tmp_path):
    """Control: DNS-label names (the common case) provision unchanged."""
    from verge.domain_kit import DomainKitProvisioner

    provisioner = DomainKitProvisioner(platform_root=tmp_path)
    minimal = {"metadata": {"name": "billing-prod"}, "spec": {}}
    result = provisioner.provision(minimal)
    assert result["domain"] == "billing-prod"
    assert "kit_definition" in result["provisioned"]
    assert (tmp_path / "domains" / "billing-prod" / "kit.json").exists()

    # boundary: a 63-char label (the pattern's maximum) is still valid
    longest = "x" * 63
    result = provisioner.provision({"metadata": {"name": longest}, "spec": {}})
    assert result["domain"] == longest
