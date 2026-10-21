"""E13: the graded synthetic coding-task ladder.

Five difficulty levels of code-shaped transformation tasks, each with a
deterministic instance generator and a HIDDEN reference implementation
(never shown to proposers; used only for scoring):

  D1 lexical identifier cleanup        — current opset, shallow graphs
  D2 record field extraction           — expressible, deeper graphs
                                         (E10 t01 class: proposer-hard)
  D3 conditional severity mapping      — composed conditionals (known gap)
  D4 tree key rename                   — recursive traversal (hard gap)
  D5 interface-spec → code rendering   — multi-field templating + tostring
                                         (the far end)

Proposers see the example input→expected (acceptance criteria); truth is
the hidden reference over unseen probes. Measures, per level: format
validity, compile rate, solo admission, consensus admission + precision,
and graph node count (the "harder to compile together" curve).
"""

from __future__ import annotations

import random
from typing import Any, Callable

_LEVELS: dict[str, dict[str, Any]] = {}


def _level(name: str, description: str, schema_factory: Callable,
           reference: Callable, case_gen: Callable):
    _LEVELS[name] = {
        "level": name, "description": description,
        "schema_factory": schema_factory, "reference": reference,
        "case_gen": case_gen,
    }


# ---------------------------------------------------------------- D1
def _d1_schema():
    return (
        {"type": "object", "required": ["tokens"],
         "properties": {"tokens": {"type": "array",
                                   "items": {"type": "string"}}}},
        {"type": "object", "required": ["identifiers"],
         "properties": {"identifiers": {"type": "array",
                                        "items": {"type": "string"}}}},
    )


def _d1_ref(inp):
    return {"identifiers": sorted({t.strip().lower()
                                   for t in inp["tokens"]})}


def _d1_case(rng, *, disambiguate=False):
    words = ["foo_bar", "BAZ", "qux", "Zip_Zap", "mixin", "UTIL"]
    n = rng.randint(1, 8)
    tokens = [f" {rng.choice(words)} " for _ in range(n)]
    if disambiguate or rng.random() < 0.5:
        # Duplicate tokens must appear: the dedup requirement has to be
        # visible in the example or the task underdetermines its semantics.
        tokens.append(tokens[0])
    return {"tokens": tokens}


# ---------------------------------------------------------------- D2
def _d2_schema():
    return (
        {"type": "object", "required": ["records"],
         "properties": {"records": {"type": "array",
                                    "items": {"type": "object"}}}},
        {"type": "object", "required": ["names"],
         "properties": {"names": {"type": "array",
                                  "items": {"type": "string"}}}},
    )


def _d2_ref(inp):
    return {"names": [r["name"].strip() for r in inp["records"]
                      if r.get("active", True)]}


def _d2_case(rng, *, disambiguate=False):
    names = ["alpha", "beta", "gamma", "delta"]
    n = rng.randint(1, 6)
    records = [
        {"name": f" {rng.choice(names)} ",
         "value": rng.randint(0, 9),
         "active": rng.random() < 0.7}
        for _ in range(n)
    ]
    if disambiguate or rng.random() < 0.5:
        # At least one INACTIVE record must appear: the active-filter
        # requirement has to be visible in the example.
        records.append({"name": f" {rng.choice(names)} ",
                        "value": 0, "active": False})
    return {"records": records}


# ---------------------------------------------------------------- D3
def _d3_schema():
    return (
        {"type": "object", "required": ["scores"],
         "properties": {"scores": {"type": "array",
                                   "items": {"type": "number"}}}},
        {"type": "object", "required": ["labels"],
         "properties": {"labels": {"type": "array",
                                   "items": {"type": "string"}}}},
    )


def _d3_ref(inp):
    return {"labels": [
        "high" if s >= 80 else "medium" if s >= 50 else "low"
        for s in inp["scores"]
    ]}


def _d3_case(rng, *, disambiguate=False):
    if disambiguate:
        # All three bands must be visible in the example.
        return {"scores": [95, 65, 30]}
    return {"scores": [rng.randint(0, 100)
                       for _ in range(rng.randint(1, 8))]}


# ---------------------------------------------------------------- D4
def _d4_schema():
    return (
        {"type": "object", "required": ["tree"],
         "properties": {"tree": {"type": "object"}}},
        {"type": "object", "required": ["tree"],
         "properties": {"tree": {"type": "object"}}},
    )


def _rename_names(node, old, new):
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k == "name" and v == old:
                out[k] = new
            else:
                out[k] = _rename_names(v, old, new)
        return out
    if isinstance(node, list):
        return [_rename_names(x, old, new) for x in node]
    return node


def _d4_ref(inp):
    return {"tree": _rename_names(inp["tree"], inp["old"], inp["new"])}


def _d4_case(rng, *, disambiguate=False):
    if disambiguate:
        # Nested tree with the target name at multiple depths, visible.
        return {"tree": {"type": "call", "name": "old",
                         "args": [
                             {"type": "call", "name": "old",
                              "args": [{"type": "lit", "name": "old",
                                        "value": 1}]},
                             {"type": "lit", "name": "keep", "value": 2},
                         ]},
                "old": "old", "new": "renamed"}

    def node(depth):
        if depth == 0 or rng.random() < 0.3:
            return {"type": "lit", "name": "old", "value": rng.randint(0, 9)}
        return {"type": "call", "name": "old",
                "args": [node(depth - 1) for _ in range(rng.randint(1, 2))]}
    return {"tree": node(3), "old": "old", "new": "renamed"}


# ---------------------------------------------------------------- D5
def _d5_schema():
    return (
        {"type": "object", "required": ["interface"],
         "properties": {"interface": {"type": "object"}}},
        {"type": "object", "required": ["code"],
         "properties": {"code": {"type": "string"}}},
    )


def _d5_ref(inp):
    iface = inp["interface"]
    params = ", ".join(iface["params"])
    return {"code": f"def {iface['name']}({params}):\n    pass\n"}


def _d5_case(rng, *, disambiguate=False):
    if disambiguate:
        # Two params and a multi-char name: the render template must be
        # inferable from the example.
        return {"interface": {"name": "combine", "params": ["a", "b"]}}
    names = ["add", "mul", "combine", "transform"]
    params = ["a", "b", "c", "x", "y"]
    k = rng.randint(0, 3)
    return {"interface": {"name": rng.choice(names),
                          "params": params[:k] or ["a"]}}


for name, desc, sf, ref, gen in [
    ("D1-lexical", "identifier cleanup (trim/lower/dedup/sort)",
     _d1_schema, _d1_ref, _d1_case),
    ("D2-structural", "record field extraction (per-record get + filter)",
     _d2_schema, _d2_ref, _d2_case),
    ("D3-conditional", "three-way threshold severity mapping",
     _d3_schema, _d3_ref, _d3_case),
    ("D4-tree", "recursive tree key rename",
     _d4_schema, _d4_ref, _d4_case),
    ("D5-codegen", "interface spec to function code rendering",
     _d5_schema, _d5_ref, _d5_case),
]:
    _level(name, desc, sf, ref, gen)


def ladder_tasks(tasks_per_level: int = 4) -> list[dict]:
    """Deterministic task specs: level, schemas, example, hidden reference.

    The FIRST instance of each level uses a disambiguating example (the
    example must exhibit every discriminating feature of the reference
    semantics — duplicates, inactive records, all threshold bands, nested
    renames, multi-param interfaces — or the task underdetermines its own
    semantics and 'wrong' proposals are actually ambiguity artifacts)."""
    tasks = []
    for name, spec in _LEVELS.items():
        rng = random.Random(f"e13|{name}")
        input_schema, output_schema = spec["schema_factory"]()
        example = spec["case_gen"](rng, disambiguate=True)
        tasks.append({
            "task_id": f"e13-{name}",
            "task_type": f"code.ladder.{name.lower()}",
            "level": name,
            "description": spec["description"],
            "input_schema": input_schema,
            "output_schema": output_schema,
            "example_input": example,
            "example_expected": spec["reference"](example),
            "reference": spec["reference"],
            "case_gen": spec["case_gen"],
        })
        for i in range(tasks_per_level - 1):
            case = spec["case_gen"](rng)
            tasks.append({
                "task_id": f"e13-{name}-{i}",
                "task_type": f"code.ladder.{name.lower()}",
                "level": name,
                "description": spec["description"],
                "input_schema": input_schema,
                "output_schema": output_schema,
                "example_input": case,
                "example_expected": spec["reference"](case),
                "reference": spec["reference"],
                "case_gen": spec["case_gen"],
            })
    return tasks


def probes_for(task: dict, n_seeded: int = 12) -> list[dict]:
    """Unseen probe inputs (example first) for truth + consensus checks."""
    from verge.verification import generate_cases
    from verge.verification.adversarial import adversarial_cases

    probes = [task["example_input"]]
    probes += [p["input"] for p in adversarial_cases(
        task["input_schema"],
        [{"name": "d", "input": task["example_input"]}],
    )]
    probes += [p["input"] for p in generate_cases(
        input_schema=task["input_schema"],
        declared_cases=[{"name": "d", "input": task["example_input"]}],
        n=n_seeded, seed=0,
    )]
    return probes
