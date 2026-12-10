# VERGE

**V**erified **E**xecution & **R**ecursive **G**raph **E**volution.

A model-agnostic computational substrate that accumulates verified
executable capabilities — turning expensive probabilistic AI reasoning
into persistent, composable, free-to-reuse computation.

> A model-independent computational substrate can accumulate verified
> executable capabilities through multi-agent interaction, program synthesis,
> graph composition, and governed optimization — reducing the inference,
> latency, and computational cost of future tasks without retraining
> foundation models or sacrificing correctness.

**Status:** research Phase 5b in flight (opset v1.2 shipped; E13 v1.2 re-run
pending) · product Phase 4 complete (first domain kit: observability-ops).
**1,195 tests green** across the five-part matrix. Unified MCP gateway
(27 tools; every route — JSON-RPC and REST — fail-closed authenticated,
request bodies capped; authorization for oracle-less novel types is
held for an explicit admin step), pilot-deployed on infra01: 83/83
validation gate, 2026-11-20 (EVIDENCE_REGISTER row 39). Multi-user deployment remains
deliberately blocked — see DEPLOYMENT.md. See `ROADMAP.md` (research
track) and `docs/PRODUCT_ROADMAP.md` (product track).

## What it does

1. An LLM (any OpenAI-compatible endpoint or Ollama) proposes a solution
   as a structured trace
2. The trace compiles to a typed dataflow graph over a closed 53-op pure
   opset (v1.2), canonicalized and content-addressed
3. Verification (static + property + differential + adversarial cases)
   gates admission — wrong proposals fail closed at token cost
4. Verified capabilities live in a content-addressed registry with a
   hash-chain promotion ledger (optionally anchored on
   are-immutable-ledger for Postgres-backed tamper evidence)
5. Every subsequent task of the same family executes the graph at **zero
   LLM cost**, in milliseconds, from **any model** — including models that
   cannot compose the task themselves

## Key results (all evidence-linked)

| Result | Number | Evidence |
|---|---|---|
| Real-model cross-family transfer | claude→qwen: 50/50 correct, 0 LLM calls | `experiments/e8_real/results/run-2-racmaas/result.json` |
| Multi-proposer pooling | 5/5 coverage with ONE frontier call (1,841 tokens) | `experiments/e9_proposer_pooling/results/run-1/result.json` |
| Consensus oracle precision | **1.0** — zero false agreements | `experiments/e12_consensus/results/run-1/result.json` |
| Production repetition rate | 17.6M signals / 171 families (103,051×) | `experiments/e11_repetition/results/run-1/result.json` |
| LLM-call avoidance (simulated) | 90 → 5 calls (94%) at equal correctness | `experiments/e5_cumulative/results/run-1/result.json` |
| Adversarial hardening | 24 probes; 8 vectors closed, 5 registered | `experiments/adversarial/REPORT.md` |

## Quick start

```bash
uv sync                          # create .venv from the pinned lock
uv run python rubric/score.py    # five-part TDD/BDD/EDD/CDD/CBT matrix
```

## MCP server (producer-facing API)

```bash
export VERGE_MCP_TOKEN=$(openssl rand -hex 24)
uv run python -m verge.mcp_server    # port 8790, persistent registry
```

Tools: `verge_submit_task`, `verge_list_capabilities`,
`verge_get_capability`, `verge_stats`. JSON-RPC 2.0 over POST `/mcp`,
fail-closed authn. The production surface is the unified gateway
(`uv run python -m verge.gateway`, port 8791, 27 tools); this minimal
server is the hermetic fallback.

## Real-model experiments

```bash
# Local tiers (Ollama)
uv run python -m experiments.e1_real.run granite3.3:8b qwen2.5:7b

# Frontier tier via racmaas (owner-authorized bounded use)
uv run python -m experiments.e1_real.run racmaas:claude-haiku-4-5 --run=run-2-racmaas

# Free tier via EnMaaS (GLM 5.3)
uv run python -m experiments.e1_real.run enmaas
```

## Architecture (nine layers)

```
L1 Task contracts → L2 Cascade routing → L3 Capability registry
→ L4 LLM backends → L5 Trace→graph compiler → L6 Verification
→ L7 Authority & promotion → L8 Sandboxed runtime → L9 Memory
```

| Layer | Module | Detail |
|---|---|---|
| L1 | `contracts/schemas/` | 9 versioned JSON Schemas, each with golden valid+invalid examples (the completeness test derives from disk — a future 10th schema cannot silently skip CDD) |
| L2 | `src/verge/cascade/` | Domain-consumer adapter over real cascade-compression@3efd16e |
| L3 | `src/verge/registry/` | Content-addressed store; hash-chain ledger; optional ARE anchoring |
| L4 | `src/verge/backends/` | Simulated α/β + Ollama + OpenAI-compat (racmaas, EnMaaS, vLLM, KServe) |
| L5 | `src/verge/ir/`, `src/verge/compiler/` | Canonicalization, structural hashing, trace→graph |
| L6 | `src/verge/verification/` | Static/property/differential + adversarial case generation |
| L7 | `src/verge/registry/` + `src/verge/ledger/` | Policy gates, advisory/permanent revocation, evidence binding |
| L8 | `src/verge/runtime/` | 53-op pure opset v1.2 (incl. logic.case, chain configs, filter chains); sandboxed interpreter |
| L9 | `src/verge/registry/` + `src/verge/ledger/` | Capabilities, graphs, evidence, executions — all content-addressed |
| — | `src/verge/engine/` | Vertical-slice orchestrator (verify-before-admission, bounded repair) |
| — | `src/verge/mcp_server.py` | Minimal 4-tool MCP server (JSON-RPC, fail-closed authn) |
| — | `src/verge/gateway.py` | Unified MCP gateway — 27 tools, JSON-RPC + REST, bearer authn on every route, per-principal roles/tenants, rate limiting, body-size caps, single-writer mutations, admin-gated `authorize_capability` for held (oracle-less) capabilities |

## Artifacts

| File | Purpose |
|---|---|
| `ARCHITECTURE.md` | Nine-layer architecture and module boundaries |
| `RESEARCH_HYPOTHESES.md` | Falsifiable hypotheses with acceptance thresholds |
| `INTEGRATION_MATRIX.md` | Verified inventory of reused ecosystem components |
| `EXPERIMENTS.md` | Experiment definitions and protocols |
| `BENCHMARKS.md` | Benchmark methodology and results |
| `EVIDENCE_REGISTER.md` | Every claim bound to on-disk evidence |
| `RISK_REGISTER.md` | Known risks and mitigations |
| `DECISION_LOG.md` | Decision records (D-001 through D-016) |
| `ROADMAP.md` | Phase plan and current position |
| `DEPLOYMENT.md` | Pre-pilot deployment artifacts and blockers |
| `REPRODUCING.md` | Exact commands to reproduce every claim |
| `docs/RESEARCH_REPORT.md` | Formal research write-up |
| `docs/acceptance.md` | Normative testing rubric (TDD/EDD/CDD/BDD/CBT) |

## Model modality governance

The default session model is text-only. Never read image/PDF/binary files
directly; route visual verification to the `visual` subagent. All text
work stays on the default model.

## License

Apache-2.0 — see `LICENSE` (added after some docs said "TBD"; corrected
2026-12-09). Internal research use until the first external release; all
reused jkershawrh-repo derivatives must be license-regularized before
publication (DECISION_LOG D-006).
