"""Simulated deterministic LLM backends (D-003).

Simulated backends are honest test doubles: every trace carries
``model.kind: "simulated"``. They demonstrate VERGE's *mechanism* (trace
production, compilation, verification, cross-backend reuse), never
independence between real foundation models.

Two reference styles:
- ``alpha`` — linear minimal graphs (trim → lower ordering).
- ``beta`` — structurally different but behaviorally equivalent graphs
  (reversed commutative op order where safe; identity-rebinding nodes).

Cost model (visible assumption, tested):
- llm_calls = 1 per solve
- tokens_in = 180 + len(canonical_json(task)) // 4
- tokens_out = len(canonical_json(steps + binding)) // 4
- trace_id digests the trace body WITHOUT created_at (content identity is
  timestamp-free, so traces are reproducible).
"""

from __future__ import annotations

import random
from datetime import datetime, timezone
from typing import Any, Callable

from verge.backends.families import FAMILIES
from verge.contracts import validate
from verge.hashing import canonical_json, digest_json

Strategy = Callable[[dict, random.Random], tuple[list, dict]]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _step(step_id: str, op: str, inputs: dict, config: dict | None = None) -> dict:
    step = {"step_id": step_id, "op": op, "inputs": inputs}
    if config is not None:
        step["config"] = config
    return step


def _get_input_step(input_key: str) -> dict:
    return _step(
        "s0",
        "map.get",
        {"map": {"ref": "input"}, "key": input_key},
    )


def _wrap_output(output_key: str, last_step: str) -> dict:
    return {output_key: {"ref": f"${last_step}"}}


def _chain(input_key: str, output_key: str, chain: list[tuple[str, dict]]) -> Strategy:
    """Build a linear strategy from (op, inputs-beyond-prev, config) triples.

    ``inputs-beyond-prev`` are extra literal input ports for the op; the main
    port (``value`` or ``list``) is wired to the previous step automatically.
    """

    def strategy(task: dict, rng: random.Random) -> tuple[list, dict]:
        steps = [_get_input_step(input_key)]
        prev = "s0"
        for i, (op, extra_inputs, config) in enumerate(chain, start=1):
            sid = f"s{i}"
            if op == "string.join":
                main_port = "list"
            elif op.startswith("list."):
                main_port = "l"  # canonical opset port (list alias only on map/filter)
            else:
                main_port = "value"
            inputs = {main_port: {"ref": f"${prev}"}}
            inputs.update(extra_inputs)
            steps.append(_step(sid, op, inputs, config))
            prev = sid
        return steps, _wrap_output(output_key, prev)

    return strategy


def _alpha_strategies() -> dict[str, Strategy]:
    return {
        "data.string.normalize_email_list": _chain(
            "emails", "normalized",
            [("list.map", {}, {"op": "string.trim"}),
             ("list.map", {}, {"op": "string.to_lower"})],
        ),
        "data.list.sort_words": _chain(
            "words", "sorted",
            [("list.map", {}, {"op": "string.trim"}),
             ("list.sort", {}, None)],
        ),
        "data.string.upper_join": _chain(
            "words", "joined",
            [("list.map", {}, {"op": "string.to_upper"}),
             ("string.join", {"separator": ", "}, None)],
        ),
        "data.number.abs_sum": _chain(
            "values", "total",
            [("list.map", {}, {"op": "number.abs"}),
             ("list.sum", {}, None)],
        ),
        "data.list.reverse_words": _chain(
            "words", "reversed",
            [("list.map", {}, {"op": "string.trim"}),
             ("list.reverse", {}, None)],
        ),
    }


def _beta_strategies() -> dict[str, Strategy]:
    return {
        # Reversed commutative op order: trim∘lower == lower∘trim.
        "data.string.normalize_email_list": _chain(
            "emails", "normalized",
            [("list.map", {}, {"op": "string.to_lower"}),
             ("list.map", {}, {"op": "string.trim"})],
        ),
        # Identity rebinding inserted before sort.
        "data.list.sort_words": _chain(
            "words", "sorted",
            [("list.map", {}, {"op": "string.trim"}),
             ("core.identity", {}, None),
             ("list.sort", {}, None)],
        ),
        "data.string.upper_join": _chain(
            "words", "joined",
            [("list.map", {}, {"op": "string.to_upper"}),
             ("core.identity", {}, None),
             ("string.join", {"separator": ", "}, None)],
        ),
        "data.number.abs_sum": _chain(
            "values", "total",
            [("list.map", {}, {"op": "number.abs"}),
             ("core.identity", {}, None),
             ("list.sum", {}, None)],
        ),
        # Reversed composition order: reverse∘trim == trim∘reverse.
        "data.list.reverse_words": _chain(
            "words", "reversed",
            [("list.reverse", {}, None),
             ("list.map", {}, {"op": "string.trim"})],
        ),
    }


class SimulatedBackend:
    """Deterministic simulated LLM backend."""

    def __init__(self, identity: str, strategies: dict[str, Strategy]):
        self._identity = identity
        self._strategies = strategies

    def identity(self) -> dict:
        return {"identity": self._identity, "kind": "simulated"}

    def reference(self, task_type: str, input_value: Any) -> Any:
        """Ground-truth semantics this simulator embodies (differential oracle)."""
        family = FAMILIES.get(task_type)
        if family is None:
            raise NotImplementedError(f"no reference for {task_type}")
        return family["reference"](input_value)

    def solve(self, task: dict, *, seed: int = 0, now: str | None = None) -> dict:
        task_type = task["task_type"]
        strategy = self._strategies.get(task_type)
        if strategy is None:
            raise NotImplementedError(
                f"simulated backend {self._identity} has no strategy for {task_type}"
            )
        rng = random.Random(f"{self._identity}|{digest_json(task)}|{seed}")
        steps, output_binding = strategy(task, rng)
        body = {
            "model": {"identity": self._identity, "kind": "simulated"},
            "task_digest": digest_json(task),
            "steps": steps,
            "output_binding": output_binding,
            "cost": {
                "llm_calls": 1,
                "llm_tokens_in": 180 + len(canonical_json(task)) // 4,
                "llm_tokens_out": len(
                    canonical_json({"steps": steps, "output_binding": output_binding})
                )
                // 4,
            },
            "created_at": now or _now_iso(),
        }
        trace = {"trace_id": digest_json(body), **body}
        validate(trace, "verge.trace")
        return trace


def make_alpha() -> SimulatedBackend:
    return SimulatedBackend("simulated:alpha@1.0.0", _alpha_strategies())


def make_beta() -> SimulatedBackend:
    return SimulatedBackend("simulated:beta@1.0.0", _beta_strategies())
