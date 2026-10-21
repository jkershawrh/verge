# AGENTS.md — VERGE

Verified Execution & Recursive Graph Evolution. Research prototype building a
model-agnostic substrate that accumulates verified executable capabilities.

## Mission

Transform expensive probabilistic AI reasoning into persistent, composable,
verified executable capabilities; discover alternative computational graphs;
evaluate them for correctness and efficiency; retain qualified improvements.
The central hypothesis is falsifiable and must be tested, not assumed.

## Non-negotiables

- Build working software, not just plans.
- Reuse existing ecosystem components (cascade-compression, earned-authority,
  are-immutable-ledger, agentic-memory-cascade, …) before creating replacements.
- Never confuse classifier agreement, successful execution, or passing tests
  with formal correctness. Distinguish proven equivalence from empirical
  confidence.
- Separate discovery, verification, authorization, and execution.
- Measure total cost per successfully verified task.
- Retain failed experiments and negative evidence.
- Never claim an experiment ran unless its evidence exists on disk.
- Semantic similarity is never proof of equivalence.

## Method (normative: docs/acceptance.md)

CDD → TDD → EDD → BDD, closed by CBT across the surface. Five-part matrix:

```bash
uv run python rubric/score.py
```

Red/amber/green: green requires tests, contracts, builds and independent
checks all passing within the stated evidence scope; red = measured failure;
amber = missing evidence. Never average statuses into a production claim.

## Safety boundaries

- MVP scope: pure data transformations and read-only operations only. No
  privileged or irreversible actions.
- All model-generated code, tool responses and traces are untrusted. Sandboxed
  runtime with resource limits, timeouts, no network, no filesystem writes
  unless explicitly permitted.
- No paid API usage without a configured spending limit. Simulated/determinist
  backends are used for experiments unless a budget is explicitly authorized.
- No production deployments, no protected-branch modification, no destructive
  infrastructure actions.
- Verification and authorization are independent. A verified operation never
  automatically gains permission to act.
- A revoked capability must be impossible to execute.

## Budget

Max 5 optimization rounds per milestone; max 3 competing implementations per
round; max 4 concurrent implementation subagents. Stop on: acceptance met,
budget exhausted, two consecutive non-improving rounds, safety invariant
failure, or insufficient verification confidence.

## Layout

- `contracts/schemas/` — versioned JSON Schema contracts (CDD)
- `src/verge/` — the platform package
- `tests/{unit,contracts,examples,integration,bdd}` — five-part suite
- `rubric/score.py` — quality-matrix runner
- `experiments/` — frozen, reproducible experiment runners + result manifests
- `benchmarks/` — performance and cost benchmarks
- `evidence/` — red/amber/green evidence reports and raw artifacts
- `ARCHITECTURE.md`, `RESEARCH_HYPOTHESES.md`, `INTEGRATION_MATRIX.md`,
  `EXPERIMENTS.md`, `BENCHMARKS.md`, `EVIDENCE_REGISTER.md`,
  `RISK_REGISTER.md`, `DECISION_LOG.md`, `ROADMAP.md` — required artifacts.

## Model modality governance

The default session model (GLM 5.3 via EnMaaS) is text-only. Never read image,
PDF or other binary visual files directly; route visual verification to the
`visual` subagent and keep all text work on the default model.
