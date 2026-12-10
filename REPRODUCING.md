# Reproducing every VERGE claim

Everything runs on one machine. Prerequisites: `uv` (Python 3.12+), and
for real-model experiments a local Ollama server or the racmaas gateway.

## Quality gate (five-part rubric)

```bash
uv sync                          # create .venv from the pinned lock
uv run python rubric/score.py    # TDD/BDD/EDD/CDD/CBT matrix
```

Expected at time of writing: PASS — all five suites GREEN (~1,193–1,195
executed tests; CDD 25: the 9th schema's golden pair plus a hardened
completeness test joined on 2026-12-10). Matrix counts are snapshots —
the current count lives in the EVIDENCE_REGISTER freshness note;
the matrix refuses to average statuses: any failed suite is RED,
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
uv run python -m experiments.e9_proposer_pooling.run  # multi-proposer pooling
uv run python -m experiments.e10_expressiveness.run   # opset coverage corpus
uv run python -m experiments.e11_repetition.run       # production repetition rate
uv run python -m experiments.e13_coding_ladder.run    # difficulty frontier
```

## Real-model experiments

```bash
# Local tiers (Ollama)
uv run python -m experiments.e1_real.run granite3.3:8b qwen2.5:7b
uv run python -m experiments.e8_real.run granite3.3:8b qwen2.5:7b

# Frontier tier via racmaas (owner-authorized bounded use, D-015)
uv run python -m experiments.e1_real.run racmaas:claude-haiku-4-5 --run=run-2-racmaas
uv run python -m experiments.e8_real.run racmaas:claude-haiku-4-5 qwen2.5:7b --run=run-2-racmaas

# Free tier via EnMaaS (GLM 5.3 — no usage cost per the portal)
uv run python -m experiments.e1_real.run enmaas

# Consensus oracle (all three real proposers)
uv run python -m experiments.e12_consensus.run
```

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
