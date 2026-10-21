"""VERGE trace-to-graph compiler.

Public API:
- ``compile_trace(trace, *, opset_signatures=None, opset_version="1.0.0") -> dict``
- ``compile_trace_with_errors(trace, *, opset_signatures=None,
  opset_version="1.0.0") -> tuple[dict | None, list[str]]``
"""

from verge.compiler.trace_to_graph import compile_trace, compile_trace_with_errors

__all__ = ["compile_trace", "compile_trace_with_errors"]
