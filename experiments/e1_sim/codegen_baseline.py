"""E1 baseline: direct source-code generation agreement.

Simulates what raw code-generation backends produce: semantically correct
but stylistically divergent Python. Agreement between two backends' code is
measured as (a) exact source equality and (b) name-normalized AST equality —
the code analogue of graph canonical identity. This is the comparison arm
for E1: graph IR + canonicalization vs raw codegen.

Honesty: like the graph backends, these are deterministic simulated styles,
not real models (D-003).
"""

from __future__ import annotations

import ast

ALPHA_CODE = {
    "data.string.normalize_email_list": (
        'def solve(data):\n'
        '    return {"normalized": [e.strip().lower() for e in data["emails"]]}\n'
    ),
    "data.list.sort_words": (
        'def solve(data):\n'
        '    return {"sorted": sorted(w.strip() for w in data["words"])}\n'
    ),
    "data.string.upper_join": (
        'def solve(data):\n'
        '    return {"joined": ", ".join(w.upper() for w in data["words"])}\n'
    ),
    "data.number.abs_sum": (
        'def solve(data):\n'
        '    return {"total": sum(abs(v) for v in data["values"])}\n'
    ),
    "data.list.reverse_words": (
        'def solve(data):\n'
        '    return {"reversed": [w.strip() for w in reversed(data["words"])]}\n'
    ),
}

BETA_CODE = {
    # Reversed commutative order (lower∘trim) + named intermediates.
    "data.string.normalize_email_list": (
        'def solve(payload):\n'
        '    lowered = [email.lower() for email in payload["emails"]]\n'
        '    cleaned = [item.strip() for item in lowered]\n'
        '    result = {"normalized": cleaned}\n'
        '    return result\n'
    ),
    "data.list.sort_words": (
        'def solve(payload):\n'
        '    trimmed = [word.strip() for word in payload["words"]]\n'
        '    ordered = sorted(trimmed)\n'
        '    result = {"sorted": ordered}\n'
        '    return result\n'
    ),
    "data.string.upper_join": (
        'def solve(payload):\n'
        '    uppered = [word.upper() for word in payload["words"]]\n'
        '    text = ", ".join(uppered)\n'
        '    result = {"joined": text}\n'
        '    return result\n'
    ),
    "data.number.abs_sum": (
        'def solve(payload):\n'
        '    magnitudes = [abs(value) for value in payload["values"]]\n'
        '    total = sum(magnitudes)\n'
        '    result = {"total": total}\n'
        '    return result\n'
    ),
    "data.list.reverse_words": (
        'def solve(payload):\n'
        '    order = list(reversed(payload["words"]))\n'
        '    cleaned = [word.strip() for word in order]\n'
        '    result = {"reversed": cleaned}\n'
        '    return result\n'
    ),
}


def generate_code(family: str, style: str) -> str:
    table = ALPHA_CODE if style == "alpha" else BETA_CODE
    if family not in table:
        raise NotImplementedError(f"no codegen strategy for {family}")
    return table[family]


def normalized_ast(source: str) -> str:
    """AST dump with canonical function name and first-appearance renaming
    of identifiers — the closest code analogue of graph canonicalization."""
    tree = ast.parse(source)
    renames: dict[str, str] = {}

    class Renamer(ast.NodeTransformer):
        def visit_Name(self, node: ast.Name) -> ast.Name:
            self.generic_visit(node)
            node.id = renames.setdefault(node.id, f"v{len(renames)}")
            return node

        def visit_arg(self, node: ast.arg) -> ast.arg:
            self.generic_visit(node)
            node.arg = renames.setdefault(node.arg, f"v{len(renames)}")
            return node

        def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
            self.generic_visit(node)
            node.name = "fn"
            return node

    Renamer().visit(tree)
    return ast.dump(tree, annotate_fields=False, include_attributes=False)


def codegen_agreement(families: list[str]) -> dict:
    """Agreement rates between alpha and beta codegen across families."""
    n = len(families)
    if n == 0:
        return {"exact_match_rate": 0.0, "ast_normalized_match_rate": 0.0}
    exact = sum(
        generate_code(f, "alpha") == generate_code(f, "beta") for f in families
    )
    structural = sum(
        normalized_ast(generate_code(f, "alpha"))
        == normalized_ast(generate_code(f, "beta"))
        for f in families
    )
    return {
        "exact_match_rate": exact / n,
        "ast_normalized_match_rate": structural / n,
    }
