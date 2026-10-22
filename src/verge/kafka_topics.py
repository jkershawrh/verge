"""VERGE Kafka topics — the event backbone (Phase 2).

Topic design for the platform. Each topic is a Kafka topic with:
- A defined event_type vocabulary
- Retention policy (how long events are kept for replay)
- Partitioning key (for ordering guarantees)
- Consumer groups (which components subscribe)

The event envelope (verge.event-envelope) wraps all payloads.
"""

# Topic names and their purposes
TOPICS = {
    "signals.raw": {
        "description": "Raw signals from collectors, before any processing",
        "producers": ["collector.k8s", "collector.prom", "collector.jira",
                       "collector.git", "collector.custom"],
        "consumers": ["cascade"],
        "retention_hours": 720,  # 30 days
        "partition_key": "tenant.signal_type",
        "event_types": ["signal.raw"],
    },
    "signals.classified": {
        "description": "Cascade's classification output",
        "producers": ["cascade"],
        "consumers": ["verge", "eval-cards", "are"],
        "retention_hours": 720,
        "partition_key": "tenant.signal_type",
        "event_types": ["signal.classified", "signal.suppressed",
                        "signal.escalated"],
    },
    "tasks.submitted": {
        "description": "Tasks submitted by agents or arf",
        "producers": ["arf", "agent", "gateway"],
        "consumers": ["verge"],
        "retention_hours": 168,  # 7 days
        "partition_key": "tenant.task_type",
        "event_types": ["task.submitted"],
    },
    "tasks.completed": {
        "description": "VERGE execution results",
        "producers": ["verge"],
        "consumers": ["cascade", "eval-cards", "are", "vef"],
        "retention_hours": 720,
        "partition_key": "tenant.capability_id",
        "event_types": ["task.completed", "task.failed", "task.rejected"],
    },
    "capabilities.lifecycle": {
        "description": "Capability admission, qualification, authorization, revocation",
        "producers": ["verge"],
        "consumers": ["are", "arf", "gateway"],
        "retention_hours": -1,  # infinite (audit trail)
        "partition_key": "capability_id",
        "event_types": ["capability.admitted", "capability.qualified",
                        "capability.authorized", "capability.revoked",
                        "capability.reactivated"],
    },
    "evidence.produced": {
        "description": "Verification evidence from VERGE and eval-cards",
        "producers": ["verge", "eval-cards"],
        "consumers": ["are", "eval-cards"],
        "retention_hours": -1,  # infinite
        "partition_key": "evidence_id",
        "event_types": ["evidence.verification", "evidence.evaluation",
                        "evidence.negative"],
    },
    "authority.changed": {
        "description": "EAK authority grants and revocations",
        "producers": ["eak"],
        "consumers": ["are", "gateway", "guardian"],
        "retention_hours": -1,
        "partition_key": "agent_id",
        "event_types": ["authority.granted", "authority.revoked",
                        "authority.expired"],
    },
    "model.performance": {
        "description": "Model qualification updates from eval-cards",
        "producers": ["eval-cards"],
        "consumers": ["sdavl", "cascade", "verge"],
        "retention_hours": 2160,  # 90 days
        "partition_key": "model_id",
        "event_types": ["model.qualified", "model.degraded",
                        "model.requalified"],
    },
    "audit.events": {
        "description": "Mirror of ARE ledger entries for Kafka consumers",
        "producers": ["are-adapter"],
        "consumers": ["any"],
        "retention_hours": -1,
        "partition_key": "entry_type",
        "event_types": ["audit.entry", "audit.chain_verified"],
    },
}

# Topic creation commands (for AMQ Streams / Strimzi on OpenShift)
def topic_creation_commands() -> list[str]:
    """Generate kafka-topics.sh commands for all VERGE topics."""
    commands = []
    for topic_name, config in TOPICS.items():
        retention = config["retention_hours"]
        retention_ms = retention * 3600 * 1000 if retention > 0 else -1
        commands.append(
            f"kafka-topics.sh --create "
            f"--topic {topic_name} "
            f"--partitions 3 "
            f"--replication-factor 3 "
            f"--config retention.ms={retention_ms}"
        )
    return commands


# Domain kit schema (Phase 4)
DOMAIN_KIT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "VERGE Domain Kit",
    "description": "Configuration that provisions the platform for a specific domain",
    "type": "object",
    "required": ["metadata", "spec"],
    "properties": {
        "metadata": {
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {"type": "string"},
                "tenant": {"type": "string", "default": "default"},
                "description": {"type": "string"},
            },
        },
        "spec": {
            "type": "object",
            "required": ["collectors", "prompt_template"],
            "properties": {
                "collectors": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["type"],
                        "properties": {
                            "type": {
                                "type": "string",
                                "enum": ["kubernetes-events", "prometheus-alerts",
                                         "jira", "github", "confluence",
                                         "kafka-connect-http", "custom"],
                            },
                            "config": {"type": "object"},
                        },
                    },
                },
                "domain_pack": {
                    "type": ["object", "null"],
                    "description": "Cascade domain pack configuration (signal types, rules, thresholds).",
                },
                "prompt_template": {
                    "type": "string",
                    "description": "Instruction template for LLM proposers in this domain.",
                },
                "oracle": {
                    "type": "object",
                    "properties": {
                        "source": {
                            "type": "string",
                            "enum": ["cascade-memory", "declared-examples", "consensus"],
                            "default": "cascade-memory",
                        },
                        "recall_limit": {"type": "integer", "default": 10},
                        "consensus_threshold": {"type": "number", "default": 0.6},
                    },
                },
                "bootstrap": {
                    "type": "object",
                    "properties": {
                        "kafka_topic": {"type": "string"},
                        "replay_from": {"type": "string", "enum": ["beginning", "latest"]},
                        "historical_data_path": {"type": ["string", "null"]},
                    },
                },
            },
        },
    },
}
