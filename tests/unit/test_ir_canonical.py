"""TDD — graph canonicalization and structural hashing (verge.ir).

Red-first discipline: every test below was written and observed failing
before ``verge.ir.canonical`` existed, then driven green.

Public API under test:
- ``verge.ir.canonicalize_graph(graph) -> dict`` — prune unreachable nodes,
  deterministic topological order with tie-break (op, structural signature of
  inputs/config, original node_id), alpha-rename to n0, n1, ..., rewrite all
  refs. Returns a NEW graph, never mutates the input.
- ``verge.ir.graph_digest(graph) -> str`` — ``digest_json`` of the canonical
  form; equal digests mean structurally identical graphs (same ops, same
  literal values, same wiring) modulo node naming, node order and dead nodes.

Honest scope of digest equality (asserted below, not assumed):
- Alpha-renaming and reordering of isomorphic graphs → identical digests.
- Dead (unreachable) nodes are pruned → identical digests.
- NO commutative folding: ``add(x, y)`` and ``add(y, x)`` digest DIFFERENTLY.
  Structural identity is not semantic equivalence; reassociation is future
  equality-saturation work.
- Greedy canonical labeling is incomplete for structural twins: when two
  nodes are indistinguishable by (op, signature) but referenced
  asymmetrically, a renaming that reverses their lexicographic order yields a
  different canonical form. This is documented as a known limitation test —
  it asserts current (honest) behavior, not desired behavior.
"""

import copy
import re

import pytest

pytestmark = pytest.mark.unit

G_ORIG = {
    "ir_version": "1.0.0",
    "opset_version": "3.1.4",
    "nodes": [
        {
            "node_id": "zebra",
            "op": "map.get",
            "inputs": {"map": {"ref": "input"}, "key": "emails"},
        },
        {
            "node_id": "yak",
            "op": "list.map",
            "inputs": {"list": {"ref": "$zebra"}},
            "config": {"op": "string.trim"},
        },
        {
            "node_id": "xenon",
            "op": "list.map",
            "inputs": {"list": {"ref": "$yak"}},
            "config": {"op": "string.to_lower"},
        },
    ],
    "output_binding": {"normalized": {"ref": "$xenon"}},
}

# Same graph, different node names, nodes listed in a different order.
G_RENAMED = {
    "ir_version": "1.0.0",
    "opset_version": "3.1.4",
    "nodes": [
        {
            "node_id": "case_fold",
            "op": "list.map",
            "inputs": {"list": {"ref": "$trimmer"}},
            "config": {"op": "string.to_lower"},
        },
        {
            "node_id": "trimmer",
            "op": "list.map",
            "inputs": {"list": {"ref": "$source"}},
            "config": {"op": "string.trim"},
        },
        {
            "node_id": "source",
            "op": "map.get",
            "inputs": {"map": {"ref": "input"}, "key": "emails"},
        },
    ],
    "output_binding": {"normalized": {"ref": "$case_fold"}},
}


def make_graph(nodes, output_binding):
    return {
        "ir_version": "1.0.0",
        "opset_version": "1.0.0",
        "nodes": nodes,
        "output_binding": output_binding,
    }


# ---------------------------------------------------------------------------
# purity and shape
# ---------------------------------------------------------------------------


def test_canonicalize_returns_new_graph_and_never_mutates_input():
    from verge.ir import canonicalize_graph

    g = copy.deepcopy(G_ORIG)
    snapshot = copy.deepcopy(g)
    result = canonicalize_graph(g)
    assert g == snapshot
    assert result is not g
    assert result["nodes"] is not g["nodes"]

    # mutating the result must not leak into the input
    result["nodes"][0]["op"] = "mutated.op"
    result["output_binding"]["normalized"]["ref"] = "$mutated"
    assert g == snapshot


def test_canonical_form_shape_and_alpha_rename():
    from verge.ir import canonicalize_graph

    c = canonicalize_graph(G_ORIG)
    assert [n["node_id"] for n in c["nodes"]] == ["n0", "n1", "n2"]
    assert c["nodes"][0]["op"] == "map.get"
    assert c["nodes"][0]["inputs"] == {"map": {"ref": "input"}, "key": "emails"}
    assert c["nodes"][1]["op"] == "list.map"
    assert c["nodes"][1]["inputs"] == {"list": {"ref": "$n0"}}
    assert c["nodes"][1]["config"] == {"op": "string.trim"}
    assert c["nodes"][2]["inputs"] == {"list": {"ref": "$n1"}}
    assert c["output_binding"] == {"normalized": {"ref": "$n2"}}
    assert c["ir_version"] == "1.0.0"
    assert c["opset_version"] == "3.1.4"


def test_literals_and_input_refs_preserved():
    from verge.ir import canonicalize_graph

    g = make_graph(
        [
            {
                "node_id": "keeper",
                "op": "any.echo",
                "inputs": {
                    "value": {"literal": {"a": [1, 2]}},
                    "other": {"ref": "input.user.name"},
                },
            }
        ],
        {"ref": "$keeper"},
    )
    c = canonicalize_graph(g)
    assert c["nodes"][0]["node_id"] == "n0"
    assert c["nodes"][0]["inputs"] == {
        "value": {"literal": {"a": [1, 2]}},
        "other": {"ref": "input.user.name"},
    }


# ---------------------------------------------------------------------------
# isomorphism: renaming, reordering, pruning
# ---------------------------------------------------------------------------


def test_alpha_renaming_and_reordering_equivalence():
    from verge.ir import canonicalize_graph

    assert canonicalize_graph(G_ORIG) == canonicalize_graph(G_RENAMED)


def test_digest_equal_for_isomorphic_graphs():
    from verge.ir import graph_digest

    d1 = graph_digest(G_ORIG)
    d2 = graph_digest(G_RENAMED)
    assert d1 == d2
    assert re.fullmatch(r"[0-9a-f]{64}", d1)


def test_node_list_reordering_same_canonical_form():
    from verge.ir import canonicalize_graph

    g = copy.deepcopy(G_ORIG)
    g["nodes"] = list(reversed(g["nodes"]))
    assert canonicalize_graph(g) == canonicalize_graph(G_ORIG)


def test_prunes_unreachable_nodes():
    from verge.ir import canonicalize_graph, graph_digest

    g = copy.deepcopy(G_ORIG)
    g["nodes"].append(
        {"node_id": "dead", "op": "string.trim", "inputs": {"value": "unused"}}
    )
    assert canonicalize_graph(g) == canonicalize_graph(G_ORIG)
    assert graph_digest(g) == graph_digest(G_ORIG)


def test_prunes_transitive_dead_chain():
    from verge.ir import canonicalize_graph

    g = copy.deepcopy(G_ORIG)
    g["nodes"].append(
        {"node_id": "dead1", "op": "string.trim", "inputs": {"value": {"ref": "input"}}}
    )
    g["nodes"].append(
        {"node_id": "dead2", "op": "string.trim", "inputs": {"value": {"ref": "$dead1"}}}
    )
    # dead2 -> dead1 is a chain, but nothing reachable references either
    assert canonicalize_graph(g) == canonicalize_graph(G_ORIG)


def test_scalar_output_binding_prunes_all_nodes():
    from verge.ir import canonicalize_graph

    g = copy.deepcopy(G_ORIG)
    g["output_binding"] = "constant"
    c = canonicalize_graph(g)
    assert c["nodes"] == []
    assert c["output_binding"] == "constant"


# ---------------------------------------------------------------------------
# deterministic order: tie-break chain (op, structural signature, node id)
# ---------------------------------------------------------------------------


def test_tiebreak_by_op():
    from verge.ir import canonicalize_graph

    g = make_graph(
        [
            {"node_id": "bee", "op": "zzz.last", "inputs": {"value": {"ref": "input"}}},
            {"node_id": "ant", "op": "aaa.first", "inputs": {"value": {"ref": "input"}}},
        ],
        {"later": {"ref": "$bee"}, "earlier": {"ref": "$ant"}},
    )
    c = canonicalize_graph(g)
    # both ready initially; op 'aaa.first' sorts before 'zzz.last', so the
    # node listed SECOND becomes n0
    assert c["nodes"][0]["node_id"] == "n0"
    assert c["nodes"][0]["op"] == "aaa.first"
    assert c["nodes"][1]["op"] == "zzz.last"
    assert c["output_binding"] == {"later": {"ref": "$n1"}, "earlier": {"ref": "$n0"}}


def test_tiebreak_by_structural_signature():
    from verge.ir import canonicalize_graph

    g = make_graph(
        [
            {"node_id": "aaa", "op": "math.add", "inputs": {"left": 2, "right": 2}},
            {"node_id": "zzz", "op": "math.add", "inputs": {"left": 1, "right": 1}},
        ],
        {"big": {"ref": "$aaa"}, "small": {"ref": "$zzz"}},
    )
    c = canonicalize_graph(g)
    # same op, so the structural signature decides: literals (1, 1) sort
    # before (2, 2) even though node id 'zzz' > 'aaa'
    assert c["nodes"][0]["inputs"] == {"left": 1, "right": 1}
    assert c["nodes"][0]["node_id"] == "n0"
    assert c["output_binding"] == {"big": {"ref": "$n1"}, "small": {"ref": "$n0"}}


def _twin_graph(first_id, second_id):
    # two structurally identical nodes (same op, same literal wiring)
    return make_graph(
        [
            {"node_id": first_id, "op": "math.add", "inputs": {"left": 5, "right": 5}},
            {"node_id": second_id, "op": "math.add", "inputs": {"left": 5, "right": 5}},
        ],
        {"first": {"ref": f"${first_id}"}, "second": {"ref": f"${second_id}"}},
    )


def test_tiebreak_by_original_node_id():
    from verge.ir import canonicalize_graph

    g = _twin_graph("mm", "kk")  # mm listed first, but 'kk' < 'mm'
    c = canonicalize_graph(g)
    assert c["output_binding"] == {"first": {"ref": "$n1"}, "second": {"ref": "$n0"}}


def test_twin_renaming_order_preserving_is_equivalent():
    from verge.ir import canonicalize_graph, graph_digest

    # renaming twins kk->aa, mm->bb preserves their lexicographic order,
    # so the canonical forms coincide
    assert canonicalize_graph(_twin_graph("kk", "mm")) == canonicalize_graph(
        _twin_graph("aa", "bb")
    )
    assert graph_digest(_twin_graph("kk", "mm")) == graph_digest(_twin_graph("aa", "bb"))


def test_known_limitation_twin_order_reversing_rename_differs():
    # HONEST NEGATIVE EVIDENCE — documents a real limitation of greedy
    # canonical labeling, NOT desired behavior.
    #
    # g1 has twins kk < mm; g2 is the renaming kk->tt, mm->ss, which REVERSES
    # their lexicographic order (ss < tt). Both graphs are isomorphic, but
    # the (op, signature, original node_id) tie-break is naming-dependent, so
    # the twin that canonicalizes to n0 swaps and the referenced outputs
    # shift. Full canonical labeling (nauty-style refinement) is future work;
    # until then digest equality is sound but incomplete for twin configs.
    from verge.ir import canonicalize_graph, graph_digest

    g1 = _twin_graph("kk", "mm")
    g2 = _twin_graph("tt", "ss")
    assert canonicalize_graph(g1) != canonicalize_graph(g2)
    assert graph_digest(g1) != graph_digest(g2)


# ---------------------------------------------------------------------------
# honest scope: NO commutative folding
# ---------------------------------------------------------------------------


def _add_graph(left_ref, right_ref):
    return make_graph(
        [
            {
                "node_id": "sum",
                "op": "math.add",
                "inputs": {"left": {"ref": left_ref}, "right": {"ref": right_ref}},
            }
        ],
        {"ref": "$sum"},
    )


def test_no_commutative_folding():
    from verge.ir import canonicalize_graph, graph_digest

    add_xy = _add_graph("input.x", "input.y")
    add_yx = _add_graph("input.y", "input.x")
    # both are valid, structurally distinct graphs
    from verge.ir import validate_graph

    assert validate_graph(add_xy) == []
    assert validate_graph(add_yx) == []
    # semantically equivalent under commutativity of addition, but VERGE
    # digests assert STRUCTURAL identity only: no reassociation, no port
    # commutation. Honest assertion: the digests differ.
    assert graph_digest(add_xy) != graph_digest(add_yx)
    assert canonicalize_graph(add_xy)["nodes"][0]["inputs"] == {
        "left": {"ref": "input.x"},
        "right": {"ref": "input.y"},
    }
    assert canonicalize_graph(add_yx)["nodes"][0]["inputs"] == {
        "left": {"ref": "input.y"},
        "right": {"ref": "input.x"},
    }


# ---------------------------------------------------------------------------
# digest mechanics and failure modes
# ---------------------------------------------------------------------------


def test_canonicalization_is_idempotent():
    from verge.ir import canonicalize_graph

    c = canonicalize_graph(G_ORIG)
    assert canonicalize_graph(c) == c


def test_graph_digest_equals_digest_json_of_canonical_form():
    from verge.hashing import digest_json
    from verge.ir import canonicalize_graph, graph_digest

    assert graph_digest(G_ORIG) == digest_json(canonicalize_graph(G_ORIG))


def test_digest_changes_when_structure_changes():
    from verge.ir import graph_digest

    g = copy.deepcopy(G_ORIG)
    g["nodes"][0]["inputs"]["key"] = "addresses"
    assert graph_digest(g) != graph_digest(G_ORIG)

    g = copy.deepcopy(G_ORIG)
    g["nodes"][2]["config"] = {"op": "string.trim"}
    assert graph_digest(g) != graph_digest(G_ORIG)


def test_canonicalize_raises_on_cycle():
    from verge.ir import canonicalize_graph

    g = make_graph(
        [
            {"node_id": "a", "op": "string.trim", "inputs": {"value": {"ref": "$b"}}},
            {"node_id": "b", "op": "string.trim", "inputs": {"value": {"ref": "$a"}}},
        ],
        {"ref": "$a"},
    )
    with pytest.raises(ValueError, match=r"^cycle:"):
        canonicalize_graph(g)


def test_canonicalize_raises_on_dangling_output_ref():
    from verge.ir import canonicalize_graph

    g = make_graph(
        [{"node_id": "n", "op": "string.trim", "inputs": {"value": "x"}}],
        {"ref": "$ghost"},
    )
    with pytest.raises(ValueError, match=r"\$ghost"):
        canonicalize_graph(g)


def test_canonicalize_raises_on_dangling_ref_from_reachable_node():
    from verge.ir import canonicalize_graph

    g = make_graph(
        [
            {"node_id": "n", "op": "string.trim", "inputs": {"value": {"ref": "$ghost"}}},
        ],
        {"ref": "$n"},
    )
    with pytest.raises(ValueError, match=r"\$ghost"):
        canonicalize_graph(g)
