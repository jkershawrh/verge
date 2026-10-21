"""Behave environment: a fresh wired engine per scenario."""

import tempfile
from pathlib import Path


def before_scenario(context, scenario):
    from verge.wiring import build_engine

    context._tmp = tempfile.TemporaryDirectory()
    root = Path(context._tmp.name)
    wired = build_engine(root=root, execution_log=root / "executions.jsonl")
    context.engine = wired.engine
    context.registry = wired.registry
    context.root = root
    context.now = "2026-10-21T00:00:00Z"
    context.llm_total = 0
    context.result = None
    context.family = None
    context.task_input = None
    context.capability_id = None


def after_scenario(context, scenario):
    context._tmp.cleanup()
