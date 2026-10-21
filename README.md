# VERGE

**V**erified **E**xecution & **R**ecursive **G**raph **E**volution.

A model-agnostic computational evolution platform. Research prototype testing
the hypothesis:

> A model-independent computational substrate can accumulate verified
> executable capabilities through multi-agent interaction, program synthesis,
> graph composition, and governed optimization — reducing the inference,
> latency, and computational cost of future tasks without retraining
> foundation models or sacrificing correctness.

**Status:** Phase 0/1 — repository reconnaissance and architecture. See
`EVIDENCE_REGISTER.md` for what has actually been demonstrated. No claim on
this page outranks its evidence link.

## Quick start

```bash
uv sync                 # create .venv, install pinned deps
uv run python rubric/score.py   # five-part TDD/BDD/EDD/CDD/CBT matrix
```

## Method

CDD → TDD → EDD → BDD, closed by CBT. Red/amber/green evidence rubric.
Normative detail in `docs/acceptance.md`.

## Artifacts

| Artifact | Purpose |
|---|---|
| `ARCHITECTURE.md` | Nine-layer architecture and module boundaries |
| `RESEARCH_HYPOTHESES.md` | Falsifiable hypotheses with acceptance thresholds |
| `INTEGRATION_MATRIX.md` | Verified inventory of reused ecosystem components |
| `EXPERIMENTS.md` | Experiment definitions and protocols |
| `BENCHMARKS.md` | Benchmark methodology and results |
| `EVIDENCE_REGISTER.md` | Every claim bound to on-disk evidence |
| `RISK_REGISTER.md` | Known risks and mitigations |
| `DECISION_LOG.md` | Decision records with rationale |
| `ROADMAP.md` | Phase plan and current position |

## License

TBD (decided at first external release; internal research use until then).
