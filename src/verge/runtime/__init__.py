"""Sandboxed deterministic runtime for VERGE capability graphs.

Public surface (other agents build against these):

- :mod:`verge.runtime.opset` — ``OPSET_VERSION``,
  ``SUPPORTED_OPSET_VERSIONS``, ``OpError``, ``list_ops``,
  ``op_signature``, ``evaluate_op``: the closed pure-op registry (v1.2.0,
  additive over v1.0.0/v1.1.0 — chained ``list.map``/``list.filter``
  configs with per-stage configs, and the ``logic.case`` op).
- :mod:`verge.runtime.interpreter` — ``ExecutionLimits``,
  ``ExecutionOutcome``, ``execute_graph``: structural pre-validation plus
  lazy, memoized, resource-bounded evaluation.
- :mod:`verge.runtime.records` — ``build_execution_record``: telemetry
  conforming to the ``verge.execution-record`` contract.

Safety posture: executed graphs are untrusted input. The runtime performs
pure data transformation only — no dynamic code execution, no network, no
filesystem, no process spawning, no module loading at evaluation time.
Evaluation budget, wall-clock timeout, per-value operand/result caps, a
cumulative allocation budget and output size are enforced by construction.
"""

from .interpreter import ExecutionLimits, ExecutionOutcome, execute_graph
from .opset import (
    OPSET_VERSION,
    SUPPORTED_OPSET_VERSIONS,
    OpError,
    evaluate_op,
    list_ops,
    op_signature,
)
from .records import build_execution_record

__all__ = [
    "OPSET_VERSION",
    "SUPPORTED_OPSET_VERSIONS",
    "OpError",
    "ExecutionLimits",
    "ExecutionOutcome",
    "execute_graph",
    "build_execution_record",
    "evaluate_op",
    "list_ops",
    "op_signature",
]
