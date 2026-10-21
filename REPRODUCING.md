# Reproducing every VERGE claim

Everything runs on one machine. Prerequisites: `uv` (Python 3.12+), and
for real-model experiments a local Ollama server or the racmaas gateway.

## Quality gate (five-part rubric)

```bash
uv sync                          # create .venv from the pinned lock
uv run python rubric/score.py    # TDD/BDD/EDD/CDD/CBT matrix
```

Expected at time of writing: PASS — all five suites GREEN (807+ executed
tests). The matrix refuses to average statuses: any failed suite is RED,
any missing suite is AMBER.

## Simulated-backend experiments (no models required)

```bash
uv run python -m experiments.e1_sim.run          # cross-backend agreement
uv run python -m experiments.e2_selfcompile.run  # self-compiling workflow
uv run python -m experiments.e5_cumulative.run   # accumulation vs baselines
uv run python -m experiments.e6_economics.run    # cost per verified task
uv run python -m experiments.e7_revocation.run   # enforcement invariants
uv run python -m experiments.e8_transfer.run     # cross-backend transfer
uv run python -m experiments.e4_evolution.run    # graph rewrites + selection
```

Each reads only its frozen dataset (`experiments/<id>/dataset.jsonl`,
digest bound in `<id>/manifest.json` before any run) and writes
`experiments/<id>/results/<run>/result.json` with environment + commit
stamps. Wall-clock figures vary by machine; deterministic figures
(outputs, rates, evaluation counts) reproduce exactly.

## Real-model experiments

Local tiers (models must be present on the Ollama server):

```bash
uv run python -m experiments.e1_real.run granite3.3:8b qwen2.5:7b
uv run python -m experiments.e8_real.run granite3.3:8b qwen2.5:7b
```

Frontier tier via racmaas (owner-authorized bounded use, D-015; key read
from the mode-600 file, never logged):

```bash
uv run python -m experiments.e1_real.run racmaas:claude-haiku-4-5 --run=run-2-racmaas
uv run python -m experiments.e8_real.run racmaas:claude-haiku-4-5 qwen2.5:7b --run=run-2-racmaas
```

Hardware nondeterminism at temperature 0 means **rates, not capability
ids**, are the comparable metric across runs. Admissions/correctness
reproduce within model-stability limits; a proposer may occasionally fail
a family it previously solved (and vice versa) — the manifests record
per-family outcomes.

## Adversarial artifacts

```bash
uv run python experiments/adversarial/<attack>.py   # 6 attack scripts
cat experiments/adversarial/REPORT.md               # 24-probe outcome table
```

Attacks marked BYPASSED in the report that are listed as closed in
`RISK_REGISTER.md` will now fail (regression tests pin the fixes); the
remaining open vectors reproduce their bypass — that is the point of
retaining them.

## Claim chain

`EVIDENCE_REGISTER.md` maps every claim to its artifact. The three
iteration reports (`evidence/ITERATION_REPORT_ROUND{1,2,3}.md`) record
what was attempted, measured, and decided per round, including failures.
