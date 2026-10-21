"""MVP task families for simulated backends.

Each family declares: example input, schemas, the input/output keys, and the
REFERENCE semantics (ground truth the simulator embodies — used as the
differential oracle). Families are restricted to the frozen opset v1.0.0
(no filter/higher-order-with-extra-inputs — those land with the opset
extension after integration).
"""

from __future__ import annotations

from typing import Any, Callable

FAMILIES: dict[str, dict[str, Any]] = {
    "data.string.normalize_email_list": {
        "input_key": "emails",
        "output_key": "normalized",
        "example_input": {"emails": ["  Alice@Example.COM ", "bob@example.com"]},
        "input_schema": {
            "type": "object",
            "required": ["emails"],
            "properties": {"emails": {"type": "array", "items": {"type": "string"}}},
        },
        "output_schema": {
            "type": "object",
            "required": ["normalized"],
            "properties": {"normalized": {"type": "array", "items": {"type": "string"}}},
        },
        "reference": lambda inp: {
            "normalized": [e.strip().lower() for e in inp["emails"]]
        },
    },
    "data.list.sort_words": {
        "input_key": "words",
        "output_key": "sorted",
        "example_input": {"words": ["  banana", "apple", " cherry "]},
        "input_schema": {
            "type": "object",
            "required": ["words"],
            "properties": {"words": {"type": "array", "items": {"type": "string"}}},
        },
        "output_schema": {
            "type": "object",
            "required": ["sorted"],
            "properties": {"sorted": {"type": "array", "items": {"type": "string"}}},
        },
        "reference": lambda inp: {
            "sorted": sorted(w.strip() for w in inp["words"])
        },
    },
    "data.string.upper_join": {
        "input_key": "words",
        "output_key": "joined",
        "example_input": {"words": ["hello", "world", "verge"]},
        "input_schema": {
            "type": "object",
            "required": ["words"],
            "properties": {"words": {"type": "array", "items": {"type": "string"}}},
        },
        "output_schema": {
            "type": "object",
            "required": ["joined"],
            "properties": {"joined": {"type": "string"}},
        },
        "reference": lambda inp: {
            "joined": ", ".join(w.upper() for w in inp["words"])
        },
    },
    "data.number.abs_sum": {
        "input_key": "values",
        "output_key": "total",
        "example_input": {"values": [-1, 2, -3, 4]},
        "input_schema": {
            "type": "object",
            "required": ["values"],
            "properties": {"values": {"type": "array", "items": {"type": "number"}}},
        },
        "output_schema": {
            "type": "object",
            "required": ["total"],
            "properties": {"total": {"type": "number"}},
        },
        "reference": lambda inp: {"total": sum(abs(v) for v in inp["values"])},
    },
    "data.list.reverse_words": {
        "input_key": "words",
        "output_key": "reversed",
        "example_input": {"words": ["  first", "second", "third "]},
        "input_schema": {
            "type": "object",
            "required": ["words"],
            "properties": {"words": {"type": "array", "items": {"type": "string"}}},
        },
        "output_schema": {
            "type": "object",
            "required": ["reversed"],
            "properties": {"reversed": {"type": "array", "items": {"type": "string"}}},
        },
        "reference": lambda inp: {
            "reversed": [w.strip() for w in reversed(inp["words"])]
        },
    },
}

ReferenceFn = Callable[[dict], dict]
