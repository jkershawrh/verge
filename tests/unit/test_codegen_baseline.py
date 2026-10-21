"""TDD — E1's direct-codegen baseline.

Two deterministic "codegen" styles (alpha: one-liner comprehensions; beta:
multi-line with intermediates and reversed commutative order) generate
semantically correct Python for each family. Agreement is measured two ways:
exact source match and name-normalized AST match — the analogue of graph
canonical identity for raw code.
"""

import pytest

pytestmark = pytest.mark.unit

FAMILIES_TO_TEST = [
    "data.string.normalize_email_list",
    "data.list.sort_words",
    "data.string.upper_join",
    "data.number.abs_sum",
    "data.list.reverse_words",
]


def test_generated_code_is_valid_python_both_styles():
    from experiments.e1_sim.codegen_baseline import generate_code

    for family in FAMILIES_TO_TEST:
        for style in ("alpha", "beta"):
            source = generate_code(family, style)
            compile(source, f"<{family}:{style}>", "exec")


def test_alpha_and_beta_code_are_behaviorally_correct():
    from verge.backends.families import FAMILIES

    from experiments.e1_sim.codegen_baseline import generate_code

    for family in FAMILIES_TO_TEST:
        example = FAMILIES[family]["example_input"]
        expected = FAMILIES[family]["reference"](example)
        for style in ("alpha", "beta"):
            namespace: dict = {}
            exec(generate_code(family, style), namespace)  # noqa: S102 - test-only
            assert namespace["solve"](example) == expected, (family, style)


def test_styles_differ_in_exact_source():
    from experiments.e1_sim.codegen_baseline import generate_code

    for family in FAMILIES_TO_TEST:
        assert generate_code(family, "alpha") != generate_code(family, "beta")


def test_ast_normalization_ignores_variable_naming():
    from experiments.e1_sim.codegen_baseline import normalized_ast

    a = "def solve(d):\n    x = d['a']\n    return x + 1\n"
    b = "def solve(data):\n    total = data['a']\n    return total + 1\n"
    assert normalized_ast(a) == normalized_ast(b)


def test_ast_normalization_detects_structural_differences():
    from experiments.e1_sim.codegen_baseline import normalized_ast

    a = "def solve(d):\n    return f(d) + 1\n"
    b = "def solve(d):\n    return 1 + f(d)\n"
    assert normalized_ast(a) != normalized_ast(b)


def test_agreement_measurement_reports_both_rates():
    from experiments.e1_sim.codegen_baseline import codegen_agreement

    result = codegen_agreement(FAMILIES_TO_TEST)
    assert 0.0 <= result["exact_match_rate"] <= 1.0
    assert 0.0 <= result["ast_normalized_match_rate"] <= 1.0
    assert result["exact_match_rate"] == 0.0  # styles never match exactly
