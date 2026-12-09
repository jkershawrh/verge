"""Domain kit provisioning service (Phase 4).

Takes a domain kit YAML/JSON definition and provisions:
1. Kafka topics (if they don't exist)
2. Cascade domain pack (signal types, rules)
3. VERGE prompt template (for LLM proposers)
4. Oracle configuration (CascadeMemoryOracle settings)
5. Bootstrap job (replay historical data if provided)

This makes domain onboarding a single API call or YAML apply.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from verge.hashing import digest_json

#: Safe domain names (audit A4 follow-up): DNS-label-like — lowercase
#: letters, digits, hyphens; at most 63 characters. No path separators,
#: no dots, no parent refs: ``metadata.name`` reaches
#: ``<root>/domains/<name>`` on the filesystem when the provisioner is
#: called directly, not only through the gateway's boundary check.
_SAFE_DOMAIN_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


class InvalidDomainName(ValueError):
    """A kit's ``metadata.name`` is not safe to provision (audit A4).

    Subclasses ``ValueError`` — the house validation error — so both the
    typed ``except InvalidDomainName`` and a conventional
    ``except ValueError`` catch it.
    """


class DomainKitProvisioner:
    """Provisions the platform for a specific domain from a kit definition."""

    def __init__(self, *, platform_root: Path):
        self._root = Path(platform_root)
        self._root.mkdir(parents=True, exist_ok=True)

    def provision(self, kit: dict) -> dict:
        """Provision a domain from a kit definition. Returns the result.

        ``metadata.name`` is validated HERE, inside the provisioner, not
        only at the gateway tool boundary (audit A4 follow-up): it must
        be a DNS-label-like identifier, and the resolved target
        directory must live inside the platform root. An unsafe name
        raises ``InvalidDomainName`` before any filesystem work, so a
        refused kit creates nothing.
        """
        name = kit["metadata"]["name"]
        tenant = kit["metadata"].get("tenant", "default")
        if not isinstance(name, str) or not _SAFE_DOMAIN_NAME.fullmatch(name):
            raise InvalidDomainName(
                "metadata.name must be a DNS-label-like identifier "
                "(lowercase letters, digits, hyphens; max 63 chars), "
                f"got {name!r}"
            )
        domain_root = self._root / "domains" / name
        # Defense in depth: a pattern-clean name can still land outside
        # the platform root when a path component is a symlink; the
        # resolved target must stay inside the resolved root.
        if not domain_root.resolve().is_relative_to(self._root.resolve()):
            raise InvalidDomainName(
                f"metadata.name {name!r} resolves outside the platform root"
            )
        domain_root.mkdir(parents=True, exist_ok=True)

        result = {
            "domain": name,
            "tenant": tenant,
            "provisioned": [],
            "errors": [],
        }

        # 1. Store the kit definition
        kit_path = domain_root / "kit.json"
        kit_path.write_text(json.dumps(kit, indent=2) + "\n")
        result["provisioned"].append("kit_definition")

        # 2. Configure the oracle
        oracle_config = kit.get("spec", {}).get("oracle", {})
        oracle_path = domain_root / "oracle.json"
        oracle_path.write_text(json.dumps({
            "source": oracle_config.get("source", "cascade-memory"),
            "recall_limit": oracle_config.get("recall_limit", 10),
            "consensus_threshold": oracle_config.get("consensus_threshold", 0.6),
        }, indent=2) + "\n")
        result["provisioned"].append("oracle_config")

        # 3. Store the prompt template
        prompt = kit.get("spec", {}).get("prompt_template", "")
        if prompt:
            prompt_path = domain_root / "prompt.txt"
            prompt_path.write_text(prompt)
            result["provisioned"].append("prompt_template")

        # 4. Store the domain pack (Cascade configuration)
        domain_pack = kit.get("spec", {}).get("domain_pack")
        if domain_pack:
            pack_path = domain_root / "domain_pack.json"
            pack_path.write_text(json.dumps(domain_pack, indent=2) + "\n")
            result["provisioned"].append("domain_pack")

        # 5. Configure collectors
        collectors = kit.get("spec", {}).get("collectors", [])
        if collectors:
            collectors_path = domain_root / "collectors.json"
            collectors_path.write_text(json.dumps(collectors, indent=2) + "\n")
            result["provisioned"].append("collectors")

        # 6. Bootstrap configuration
        bootstrap = kit.get("spec", {}).get("bootstrap", {})
        if bootstrap:
            bootstrap_path = domain_root / "bootstrap.json"
            bootstrap_path.write_text(json.dumps(bootstrap, indent=2) + "\n")
            result["provisioned"].append("bootstrap_config")

        # 7. Record provisioning
        result["kit_digest"] = digest_json(kit)
        result["domain_root"] = str(domain_root)
        return result

    def list_domains(self) -> list[dict]:
        """List all provisioned domains."""
        domains = []
        domains_dir = self._root / "domains"
        if not domains_dir.exists():
            return domains
        for domain_dir in sorted(domains_dir.iterdir()):
            if not domain_dir.is_dir():
                continue
            kit_path = domain_dir / "kit.json"
            if kit_path.exists():
                try:
                    kit = json.loads(kit_path.read_text())
                    domains.append({
                        "name": kit["metadata"]["name"],
                        "tenant": kit["metadata"].get("tenant", "default"),
                        "description": kit["metadata"].get("description", ""),
                    })
                except (ValueError, KeyError):
                    continue
        return domains

    def get_domain(self, name: str) -> dict | None:
        """Get a provisioned domain's configuration."""
        kit_path = self._root / "domains" / name / "kit.json"
        if not kit_path.exists():
            return None
        return json.loads(kit_path.read_text())


# The first domain kit: observability/ops
OBSERVABILITY_KIT = {
    "metadata": {
        "name": "observability-ops",
        "tenant": "default",
        "description": "Alert enrichment, signal normalization, and routing for Kubernetes and Prometheus observability",
    },
    "spec": {
        "collectors": [
            {"type": "kubernetes-events", "config": {"watch": ["pods", "deployments", "services"]}},
            {"type": "prometheus-alerts", "config": {"alertmanager_url": "http://alertmanager:9093"}},
        ],
        "domain_pack": {
            "signal_types": [
                "event_unhealthy", "event_failedcreate", "event_failedattachvolume",
                "event_claimmisbound", "event_volumefaileddelete", "event_logging",
                "metric_pod_high_restarts", "pool_low", "claim_provision_failed",
            ],
            "nano_rules": [
                {"name": "transient-info-suppression", "pattern": "event_*", "severity": "info"},
                {"name": "repeat-dedup", "pattern": "event_*", "window": "5m"},
            ],
            "escalation_thresholds": {
                "critical": "immediate",
                "high": "5m",
                "medium": "30m",
            },
        },
        "prompt_template": (
            "You are enriching observability signals for a Kubernetes cluster.\n"
            "Given a signal (type, severity, content), produce a structured enrichment "
            "that includes: the affected resource (pod/deployment/namespace), the "
            "recommended action, and the severity classification.\n"
            "Use the fewest ops from the catalog that correctly compute the enrichment."
        ),
        "oracle": {
            "source": "cascade-memory",
            "recall_limit": 10,
            "consensus_threshold": 0.6,
        },
        "bootstrap": {
            "kafka_topic": "signals.raw",
            "replay_from": "beginning",
            "historical_data_path": None,
        },
    },
}
