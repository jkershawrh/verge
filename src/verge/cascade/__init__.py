"""VERGE L2: Cascade adapter (domain-consumer pattern)."""

from verge.cascade.adapter import (
    CASCADE_PIN,
    Classification,
    VergeTaskAgent,
    classify_task,
    task_to_signal,
)

__all__ = [
    "CASCADE_PIN",
    "Classification",
    "VergeTaskAgent",
    "classify_task",
    "task_to_signal",
]
