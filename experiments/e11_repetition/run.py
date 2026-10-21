"""E11: family-repetition structure of a real production stream (Rub 3).

Measures the necessary condition for VERGE's accumulation economics on the
infra01 production state backups (cascade-compression): how many distinct
signal-type families vs total signals, concentration, and the hypothetical
avoidance rate if each family required one LLM qualification and every
signal thereafter were served without the LLM.

HONEST SCOPE: these are observability classification signals, not
data-transform tasks. This measures family STRUCTURE (repetition), the
necessary condition for accumulation economics — not end-to-end VERGE
value on this stream (classification rules, not graphs, serve this domain;
Cascade's promotion engine already exploits the same structure).
"""

from __future__ import annotations

import json
from pathlib import Path

from experiments._lib import write_result
from verge.hashing import sha256_hex

BACKUPS = Path(
    "/Users/jkershaw/Documents/cascade-compression/local-evidence"
    "/infra01-state-backups"
)
FILES = [
    "cascade-k8s-pre-fb88504.json",
    "cascade-aap-pre-fb88504.json",
    "cascade-knowledge-pre-fb88504.json",
    "cascade-memory-pre-fb88504.json",
]


def _int_counts(mapping: dict) -> dict[str, int]:
    out = {}
    for key, value in mapping.items():
        if isinstance(value, (int, float)):
            out[key] = int(value)
    return out


def _concentration(counts: dict[str, int], top_k: int = 10) -> float:
    total = sum(counts.values())
    if not total:
        return 0.0
    top = sum(v for _, v in sorted(counts.items(), key=lambda x: -x[1])[:top_k])
    return top / total


def main() -> int:
    digest = sha256_hex(
        "".join(sha256_hex((BACKUPS / f).read_bytes()) for f in FILES)
    )
    per_source = {}
    totals = {"signals": 0, "type_families": set(), "context_families": set()}

    for name in FILES:
        data = json.loads((BACKUPS / name).read_text())
        source = name.split("-")[1]
        noise = _int_counts(data.get("llm_noise_counts", {}))
        important = _int_counts(data.get("llm_important_counts", {}))
        contexts = _int_counts(data.get("llm_context_noise", {}))
        contexts_imp = _int_counts(data.get("llm_context_important", {}))

        all_types = {}
        for mapping in (noise, important):
            for t, c in mapping.items():
                all_types[t] = all_types.get(t, 0) + c
        all_contexts = {}
        for mapping in (contexts, contexts_imp):
            for t, c in mapping.items():
                all_contexts[t] = all_contexts.get(t, 0) + c

        n_signals = sum(all_types.values())
        n_types = len(all_types)
        n_contexts = len(all_contexts)
        totals["signals"] += n_signals
        totals["type_families"].update(all_types)
        totals["context_families"].update(all_contexts)

        activated = data.get("activated_agents", [])
        per_source[source] = {
            "signals": n_signals,
            "type_families": n_types,
            "context_families": n_contexts,
            "signals_per_type_avg": round(n_signals / n_types, 1) if n_types else 0,
            "top10_type_concentration": round(
                _concentration(all_types), 3),
            "activated_rule_agents": len(activated)
            if isinstance(activated, list) else len(activated or {}),
            "top_types": dict(
                sorted(all_types.items(), key=lambda x: -x[1])[:5]),
        }
        print(f"[e11] {source}: {n_signals:,} signals, {n_types} types, "
              f"{n_contexts} type:context families", flush=True)

    n_signals = totals["signals"]
    n_types = len(totals["type_families"])
    n_contexts = len(totals["context_families"])

    # Hypothetical accumulation economics on this stream:
    # one LLM qualification per family vs one LLM call per signal.
    calls_with = n_types
    calls_without = n_signals
    avoidance = 1 - (calls_with / calls_without) if calls_without else 0.0

    payload = {
        "scope": (
            "REAL production stream: infra01 cascade-compression state "
            "backups at commit fb88504 (four instances: k8s, aap, knowledge, "
            "memory). Observability classification signals — measures "
            "family STRUCTURE (the necessary condition for capability-"
            "accumulation economics), not end-to-end VERGE value on this "
            "domain. Hypothetical economics: one LLM qualification per "
            "family vs one call per signal."
        ),
        "dataset_digest": digest,
        "totals": {
            "signals": n_signals,
            "type_families": n_types,
            "context_families": n_contexts,
            "signals_per_type_family": round(n_signals / n_types, 1)
            if n_types else 0,
            "signals_per_context_family": round(n_signals / n_contexts, 1)
            if n_contexts else 0,
        },
        "hypothetical_accumulation_economics": {
            "llm_calls_with_accumulation": calls_with,
            "llm_calls_without": calls_without,
            "avoidance_rate": avoidance,
            "at_context_granularity": {
                "llm_calls_with_accumulation": n_contexts,
                "avoidance_rate": 1 - (n_contexts / n_signals)
                if n_signals else 0.0,
            },
        },
        "per_source": per_source,
        "thresholds": {
            "families_lt_signals_by_100x": n_signals > 100 * max(n_types, 1),
            "avoidance_rate_reported": True,
        },
        "status": "pass" if n_signals > 100 * max(n_types, 1) else "fail",
    }
    out = write_result("e11-repetition", payload)
    print(f"[e11] TOTAL: {n_signals:,} signals / {n_types} type families "
          f"({round(n_signals / n_types):,}x repetition) | avoidance "
          f"{avoidance:.6%} at type granularity, "
          f"{1 - (n_contexts / n_signals):.4%} at type:context -> {out}")
    return 0 if payload["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
