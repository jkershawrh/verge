"""Execution-record construction conforming to the verge.execution-record contract.

Builds the telemetry record for one sandboxed execution: digests via
``verge.hashing.digest_json``, ``output_digest`` null unless the run
succeeded, and ``execution_id`` defined as the content digest of the record
body without the ``execution_id`` field itself.

This is a trusted platform API (unlike the graph input), so bad arguments
raise ``ValueError`` loudly rather than being swallowed.
"""

from __future__ import annotations

import math
import re
from typing import Any

from ..hashing import digest_json
from .interpreter import ExecutionOutcome
from .opset import OPSET_VERSION

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_STATUSES = {"ok", "error", "timeout", "rejected"}
_COST_FIELDS = ("llm_calls", "llm_tokens_in", "llm_tokens_out", "cpu_ms")
_COST_ALLOWED = {"llm_calls", "llm_tokens_in", "llm_tokens_out", "cpu_ms", "usd_estimate"}


def _hex64(field: str, value: Any) -> str:
    if not isinstance(value, str) or not _HEX64_RE.fullmatch(value):
        raise ValueError(f"{field} must be a 64-character lowercase hex digest")
    return value


def _non_negative_number(field: str, value: Any, integral: bool) -> Any:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a {'integer' if integral else 'number'} >= 0, got a boolean")
    if integral:
        if not isinstance(value, int):
            raise ValueError(f"{field} must be an integer >= 0, got {type(value).__name__}")
    elif not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number >= 0, got {type(value).__name__}")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{field} must be finite")
    if value < 0:
        raise ValueError(f"{field} must be >= 0, got {value}")
    return value


def _validated_cost(cost: Any) -> dict:
    if not isinstance(cost, dict):
        raise ValueError(f"cost must be an object, got {type(cost).__name__}")
    for field in _COST_FIELDS:
        if field not in cost:
            raise ValueError(f"cost is missing required field '{field}'")
    for field in ("llm_calls", "llm_tokens_in", "llm_tokens_out"):
        _non_negative_number(f"cost.{field}", cost[field], integral=True)
    _non_negative_number("cost.cpu_ms", cost["cpu_ms"], integral=False)
    if "usd_estimate" in cost:
        if cost["usd_estimate"] is not None:
            _non_negative_number("cost.usd_estimate", cost["usd_estimate"], integral=False)
    extra = set(cost) - _COST_ALLOWED
    if extra:
        raise ValueError(f"cost has unknown field(s) {sorted(extra)}")
    return dict(cost)


def build_execution_record(
    *,
    outcome: ExecutionOutcome,
    capability_id: str,
    graph_ref: str,
    task_digest: str | None,
    input_value: Any,
    runtime_backend: str,
    cost: dict,
    executed_at: str,
) -> dict:
    """Build an execution record conforming to ``verge.execution-record``.

    - ``input_digest`` is ``digest_json(input_value)``.
    - ``output_digest`` is ``digest_json(outcome.output)`` when the status
      is ``ok``, else null.
    - ``execution_id`` is ``digest_json`` of the record body without the
      ``execution_id`` field.
    - ``cost`` must contain ``llm_calls``, ``llm_tokens_in``,
      ``llm_tokens_out`` (integers >= 0) and ``cpu_ms`` (number >= 0);
      an optional ``usd_estimate`` (number >= 0 or null) is preserved.
    """
    status = getattr(outcome, "status", None)
    if status not in _STATUSES:
        raise ValueError(f"outcome.status must be one of {sorted(_STATUSES)}, got {status!r}")
    if not isinstance(runtime_backend, str) or not runtime_backend:
        raise ValueError("runtime_backend must be a non-empty string")
    if not isinstance(executed_at, str) or not executed_at:
        raise ValueError("executed_at must be a non-empty ISO-8601 date-time string")
    duration_ms = getattr(outcome, "duration_ms", None)
    if isinstance(duration_ms, bool) or not isinstance(duration_ms, (int, float)):
        raise ValueError("outcome.duration_ms must be a number >= 0")
    _non_negative_number("outcome.duration_ms", duration_ms, integral=False)

    body = {
        "capability_id": _hex64("capability_id", capability_id),
        "graph_ref": _hex64("graph_ref", graph_ref),
        "task_digest": None if task_digest is None else _hex64("task_digest", task_digest),
        "input_digest": digest_json(input_value),
        "output_digest": digest_json(outcome.output) if status == "ok" else None,
        "status": status,
        "error": outcome.error,
        "duration_ms": outcome.duration_ms,
        "cost": _validated_cost(cost),
        "runtime": {"backend": runtime_backend, "opset_version": OPSET_VERSION},
        "executed_at": executed_at,
    }
    return {"execution_id": digest_json(body), **body}
