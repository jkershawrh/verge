#!/usr/bin/env python3
"""Run and score VERGE's TDD/BDD/EDD/CDD/CBT quality gates.

Adapted from the tca rubric runner (same semantics, VERGE paths). The score
reflects executed tests; it does not copy one suite-wide result into every
component row, because that would claim coverage the repository does not have.

Red/amber/green mapping:
  GREEN — suite executed and passed.
  RED   — suite executed and failed.
  AMBER — evidence missing: suite could not run or collected no tests.

Statuses are not averaged into any production claim.
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Suite:
    name: str
    command: tuple[str, ...]


@dataclass(frozen=True)
class Result:
    total: int
    passed: int
    failed: int
    score: int
    status: str
    detail: str


SUITES = (
    Suite("TDD", (sys.executable, "-m", "pytest", "tests/unit", "-m", "unit", "-q", "--tb=no")),
    Suite("BDD", (sys.executable, "-m", "behave", "tests/bdd/features", "--no-capture", "-q")),
    Suite("EDD", (sys.executable, "-m", "pytest", "tests/examples", "-m", "edd", "-q", "--tb=no")),
    Suite("CDD", (sys.executable, "-m", "pytest", "tests/contracts", "-m", "cdd", "-q", "--tb=no")),
    Suite(
        "CBT",
        (sys.executable, "-m", "pytest", "tests/integration", "-m", "cbt", "-q", "--tb=no"),
    ),
)


def _count(pattern: str, output: str) -> int:
    matches = re.findall(pattern, output, flags=re.IGNORECASE)
    return sum(int(value) for value in matches)


def parse_counts(suite: Suite, output: str) -> tuple[int, int]:
    if suite.name == "BDD":
        passed = _count(r"(\d+) scenarios? passed", output)
        failed = _count(r"(\d+) scenarios? failed", output)
    else:
        passed = _count(r"(\d+) passed", output)
        failed = _count(r"(\d+) failed", output)
        failed += _count(r"(\d+) errors?", output)
    return passed, failed


def score(total: int, failed: int) -> int:
    if total == 0:
        return 0
    if failed:
        return 1
    if total < 5:
        return 1
    if total < 10:
        return 2
    return 3


def rag(status: str) -> str:
    if status == "PASS":
        return "GREEN"
    if status == "FAIL":
        return "RED"
    return "AMBER"


def run(suite: Suite) -> Result:
    try:
        completed = subprocess.run(  # noqa: S603 - commands are fixed above
            suite.command,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return Result(0, 0, 1, 0, "ERROR", "timed out after 600 seconds")

    output = completed.stdout + completed.stderr
    passed, failed = parse_counts(suite, output)
    total = passed + failed

    if total == 0:
        detail = "no tests collected" if completed.returncode == 5 else "suite could not run"
        return Result(0, 0, 0, 0, "MISSING", detail)

    suite_score = score(total, failed)
    status = "PASS" if completed.returncode == 0 and failed == 0 else "FAIL"
    detail = f"exit {completed.returncode}" if status == "FAIL" else "executed"
    return Result(total, passed, failed, suite_score, status, detail)


def main() -> int:
    print("VERGE quality matrix — executed evidence")
    print("Method  Passed  Failed  Total  Score  Status   RAG     Detail")
    print("------  ------  ------  -----  -----  -------  ------  -------")

    results = {suite.name: run(suite) for suite in SUITES}
    for suite in SUITES:
        result = results[suite.name]
        print(
            f"{suite.name:<6}  {result.passed:>6}  {result.failed:>6}  "
            f"{result.total:>5}  {result.score:>5}  {result.status:<7}  "
            f"{rag(result.status):<6}  ({result.detail})"
        )

    passed = all(result.status == "PASS" for result in results.values())
    print()
    if passed:
        print("QUALITY GATE: PASS (all five suites GREEN)")
        return 0

    not_green = ", ".join(
        f"{name}={rag(result.status)}" for name, result in results.items() if result.status != "PASS"
    )
    print(f"QUALITY GATE: FAIL ({not_green})")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
