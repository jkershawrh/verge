"""Real-model backend over an OpenAI-compatible local endpoint (Ollama).

Honesty model (D-03 lineage, upgraded for real models):
- ``model.kind: "real-api"`` — these are real local models, not test doubles.
- REAL token counts from the server's own accounting.
- NO oracle: a real model is not its own ground truth. ``reference`` is
  deliberately absent; the engine's oracle seam supplies task-level ground
  truth (family references / declared expectations) for differential runs.
- HTTP is injectable (``post``) so unit tests are hermetic.
- Temperature 0, but hardware nondeterminism means traces may vary between
  runs; content addressing absorbs this — each run admits only what it
  verifies. Capability ids are therefore NOT guaranteed stable across runs
  for this backend (documented in the e1-real/e8-real manifests).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable

from verge.contracts import validation_errors
from verge.hashing import digest_json

Post = Callable[[str, dict, float], dict]

_SYSTEM_TEMPLATE = """You are a computational-graph composer for the VERGE platform.
Emit ONLY a JSON object of shape:
{"steps": [{"step_id": "s0", "op": "<op>", "inputs": {...}, "config": {...}?}, ...],
 "output_binding": {...}}

Strategy:
1. Study the Example input and Expected output — they define the exact transformation.
2. Express that transformation with the FEWEST ops from the catalog. The catalog contains DEDICATED single ops for common transformations — case changes (string.to_lower, string.to_upper), whitespace (string.trim), absolute value (number.abs), sorting (list.sort), summation (list.sum), joining (string.join). NEVER decompose a transformation the catalog already provides.
3. Verify your chain against the example before answering. STOP as soon as the transformation is complete — extra steps make the output WRONG.

Rules:
- Steps form a chain. An input port value is {"ref": "input.<path>"} or {"ref": "$<step_id>"} for a previous step's output, or a literal (wrap composite literals as {"literal": ...}).
- Use EXACTLY the input port names each op declares.
- The first step usually reads the task input: op "map.get" with inputs {"map": {"ref": "input"}, "key": "<input key>"}.
- output_binding assembles the result object, e.g. {"<output key>": {"ref": "$last"}}.

Powerful composition forms (USE THESE for multi-step per-element work):
- list.map with a CHAIN of element ops, each with its own config:
  {"op": "list.map", "inputs": {"l": {"ref": "$prev"}},
   "config": {"ops": [{"op": "map.get", "config": {"key": "name"}}, {"op": "string.trim"}]}}
  Each element flows through the chain; per-stage config keys bind remaining ports.
- list.filter with a CHAIN (final op must return boolean):
  {"op": "list.filter", "inputs": {"l": {"ref": "$prev"}},
   "config": {"ops": [{"op": "map.get", "config": {"key": "active"}}, {"op": "compare.eq", "config": {"b": true}}]}}
- logic.case for multi-way threshold/conditional mapping:
  {"op": "logic.case", "inputs": {"value": {"ref": "$prev"}},
   "config": {"cases": [{"gte": 80, "then": "high"}, {"gte": 50, "then": "medium"}], "default": "low"}}
  First match wins; non-numbers return the default.
- These compose: list.map can use logic.case as an element op for per-element classification.

Available ops:
{catalog}

Example (a DIFFERENT task family — format reference only):
{example}"""

_EXAMPLE = json.dumps(
    {
        "steps": [
            {"step_id": "s0", "op": "map.get",
             "inputs": {"map": {"ref": "input"}, "key": "words"}},
            {"step_id": "s1", "op": "list.map",
             "inputs": {"l": {"ref": "$s0"}}, "config": {"op": "string.to_upper"}},
            {"step_id": "s2", "op": "string.join",
             "inputs": {"list": {"ref": "$s1"}, "separator": ", "}},
        ],
        "output_binding": {"shouted": {"ref": "$s2"}},
    },
    indent=1,
)


def _op_catalog() -> str:
    from verge.runtime import list_ops, op_signature

    lines = []
    for op in list_ops():
        sig = op_signature(op)
        ports = ", ".join(f"{p}: {t}" for p, t in sig["inputs"].items())
        lines.append(f"- {op}({ports}) -> {sig['output']}")
    return "\n".join(lines)


def _default_post(url: str, payload: dict, timeout: float,
                  headers: dict | None = None) -> dict:
    import urllib.request

    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class OllamaBackend:
    """A real local model as a VERGE backend (OpenAI-compatible server)."""

    reference = None  # real models have no oracle (see module docstring)

    def __init__(
        self,
        model: str,
        url: str = "http://localhost:11434",
        *,
        post: Post | None = None,
        max_attempts: int = 3,
        timeout_s: float = 180.0,
    ):
        self._model = model
        self._url = url.rstrip("/")
        self._post = post or _default_post
        self._max_attempts = max(1, int(max_attempts))
        self._timeout_s = timeout_s
        # NB: replace(), not .format() — the template contains literal JSON
        # braces that must not be interpreted as format fields.
        self._system = (
            _SYSTEM_TEMPLATE.replace("{catalog}", _op_catalog())
            .replace("{example}", _EXAMPLE)
        )

    def identity(self) -> dict:
        host = self._url.split("//")[-1]
        return {
            "identity": f"ollama:{self._model}@{host}",
            "kind": "real-api",
        }

    # ------------------------------------------------------------------
    def _call(self, messages: list) -> tuple[str, int, int]:
        """One transport call → (content, tokens_in, tokens_out)."""
        response = self._post(
            f"{self._url}/api/chat",
            {
                "model": self._model,
                "stream": False,
                "format": "json",
                "options": {"temperature": 0.0},
                "messages": messages,
            },
            self._timeout_s,
        )
        return (
            (response.get("message") or {}).get("content", ""),
            int(response.get("prompt_eval_count") or 0),
            int(response.get("eval_count") or 0),
        )

    def solve(self, task: dict, *, seed: int = 0, now: str | None = None) -> dict:
        now = now or _now_iso()
        messages = [
            {"role": "system", "content": self._system},
            {"role": "user", "content": self._user_prompt(task)},
        ]
        return self._solve_messages(messages, task, now)

    def repair(
        self, task: dict, prior_trace: dict, feedback: list, *,
        seed: int = 0, now: str | None = None,
    ) -> dict:
        """One bounded repair round: re-solve with the rejection feedback.

        Cost accumulates honestly across solve + repair (the returned
        trace's cost includes the prior trace's counts)."""
        now = now or _now_iso()
        prior = {
            "steps": prior_trace["steps"],
            "output_binding": prior_trace["output_binding"],
        }
        messages = [
            {"role": "system", "content": self._system},
            {"role": "user", "content": self._user_prompt(task)},
            {"role": "assistant", "content": json.dumps(prior)},
            {
                "role": "user",
                "content": (
                    "Your proposal was rejected: "
                    + "; ".join(str(f) for f in feedback[:5])
                    + "\nEmit a corrected JSON object now, following the "
                    "format rules exactly (config keys nest under "
                    "\"config\"; higher-order element ops bind extra ports "
                    "via inner config)."
                ),
            },
        ]
        trace = self._solve_messages(messages, task, now)
        trace["cost"]["llm_calls"] += prior_trace["cost"]["llm_calls"]
        trace["cost"]["llm_tokens_in"] += prior_trace["cost"]["llm_tokens_in"]
        trace["cost"]["llm_tokens_out"] += prior_trace["cost"]["llm_tokens_out"]
        return trace

    def _solve_messages(self, messages: list, task: dict, now: str) -> dict:
        import urllib.error

        tokens_in = 0
        tokens_out = 0
        last_errors: list[str] = []
        for attempt in range(1, self._max_attempts + 1):
            try:
                content, pin, pout = self._call(messages)
            except (urllib.error.HTTPError, urllib.error.URLError,
                    TimeoutError, OSError) as exc:
                # Transient gateway/transport failures are retryable, never
                # run-killers (E13 lesson: a racmaas 502 must not crash the
                # experiment).
                last_errors = [
                    f"transport error: {type(exc).__name__}: {exc}"
                ]
                continue
            tokens_in += pin
            tokens_out += pout
            trace, errors = self._parse(task, content, now, attempt,
                                        tokens_in, tokens_out)
            if not errors:
                return trace
            last_errors = errors
            messages = messages + [
                {"role": "assistant", "content": content[:2000]},
                {
                    "role": "user",
                    "content": (
                        "Your previous output was rejected: "
                        + "; ".join(errors[:5])
                        + "\nEmit a corrected JSON object now, following the "
                        "format rules exactly."
                    ),
                },
            ]
        raise NotImplementedError(
            f"{self._model} failed to produce a valid trace after "
            f"{self._max_attempts} attempts: "
            + "; ".join(e[:200] for e in last_errors[:5])
            + ("" if any("transport" in e for e in last_errors)
               else " (transport)")
        )

    # ------------------------------------------------------------------
    def _user_prompt(self, task: dict) -> str:
        cases = [
            c for c in task["acceptance"]["test_cases"]
            if "expected" in c
        ]
        lines = [
            f"Task type: {task['task_type']}",
            f"Input schema: {json.dumps(task['input_schema'])}",
            f"Output schema: {json.dumps(task['output_schema'])}",
        ]
        # Declared criteria: the rules (property descriptions) and ALL
        # acceptance cases. Found live on the PR pilot: showing only the
        # first case while the verifier deep-compares every case is an
        # information asymmetry that guarantees multi-boundary failures.
        # The model's job on a criteria-declared task is transcription:
        # read the rules, see every case, implement the transformation.
        properties = task["acceptance"].get("properties") or []
        descriptions = [
            p.get("description") for p in properties
            if isinstance(p, dict) and p.get("description")
        ]
        if descriptions:
            lines.append("Criteria (implement these rules):")
            for d in descriptions:
                lines.append(f"- {d}")
        if cases:
            lines.append("Acceptance cases (your graph must satisfy ALL of them):")
            for case in cases:
                lines.append(f"  Input: {json.dumps(case['input'])}")
                lines.append(f"  Expected output: {json.dumps(case['expected'])}")
        lines.append(
            "Emit the JSON graph (steps + output_binding) that computes "
            "this transformation for ANY conforming input."
        )
        return "\n".join(lines)

    def _parse(
        self, task: dict, content: str, now: str, attempt: int,
        tokens_in: int, tokens_out: int,
    ) -> tuple[dict | None, list[str]]:
        text = content.strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:]
        try:
            proposal = json.loads(text)
        except ValueError as exc:
            return None, [f"response was not json: {exc}"]
        if not isinstance(proposal, dict):
            return None, ["response was not a JSON object"]
        errors: list[str] = []
        steps = proposal.get("steps")
        binding = proposal.get("output_binding")
        if not isinstance(steps, list) or not steps:
            return None, ["'steps' must be a non-empty array"]
        if binding is None:
            return None, ["'output_binding' is missing"]

        from verge.runtime import list_ops

        known_ops = set(list_ops())
        for step in steps:
            if not isinstance(step, dict):
                errors.append(
                    f"step {step!r} is not an object; every step must be an "
                    "object with step_id, op, inputs"
                )
                continue
            op = step.get("op")
            if op not in known_ops:
                errors.append(
                    f"unknown op {op!r} (step {step.get('step_id')!r}); use "
                    "only the listed ops"
                )

        body = {
            "model": self.identity(),
            "task_digest": digest_json(task),
            "steps": steps,
            "output_binding": binding,
            "cost": {
                "llm_calls": attempt,
                "llm_tokens_in": tokens_in,
                "llm_tokens_out": tokens_out,
            },
            "created_at": now,
        }
        trace = {"trace_id": digest_json(body), **body}
        contract_errors = validation_errors(trace, "verge.trace")
        errors.extend(contract_errors)
        if errors:
            return None, errors
        return trace, []
