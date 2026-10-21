"""TDD — canonical JSON and digest primitives for content addressing.

Red-first discipline: observed failing before verge.hashing existed.

Canonical JSON rules (normative for all VERGE content addressing):
- keys sorted at every depth
- separators ',' and ':' with no whitespace
- UTF-8 text, non-ASCII preserved literally (ensure_ascii=False)
- NaN/Infinity rejected (allow_nan=False) — nondeterministic encodings forbidden
- integers and floats keep their JSON type: 1 and 1.0 are distinct canonical
  bytes and therefore distinct digests
"""

import pytest

pytestmark = pytest.mark.unit


def test_canonical_json_sorts_keys_at_all_depths():
    from verge.hashing import canonical_json

    assert (
        canonical_json({"b": {"d": 1, "c": 2}, "a": 3})
        == '{"a":3,"b":{"c":2,"d":1}}'
    )


def test_canonical_json_is_insertion_order_independent():
    from verge.hashing import canonical_json

    left = canonical_json(json := {"x": 1, "y": {"a": [1, 2], "b": 2}})
    right = canonical_json({"y": {"b": 2, "a": [1, 2]}, "x": 1})
    assert left == right


def test_canonical_json_preserves_non_ascii():
    from verge.hashing import canonical_json

    assert canonical_json({"k": "café"}) == '{"k":"café"}'


def test_canonical_json_rejects_nan_and_infinity():
    from verge.hashing import canonical_json

    with pytest.raises(ValueError):
        canonical_json({"bad": float("nan")})
    with pytest.raises(ValueError):
        canonical_json(float("inf"))


def test_canonical_json_distinguishes_int_and_float():
    from verge.hashing import canonical_json

    assert canonical_json(1) == "1"
    assert canonical_json(1.0) == "1.0"
    assert canonical_json(1) != canonical_json(1.0)


def test_sha256_hex_known_vectors():
    from verge.hashing import sha256_hex

    assert (
        sha256_hex("")
        == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )
    assert (
        sha256_hex("verge")
        == "4d22004ddf819fce8f173e24eb5c151ca470bf94b6d4c6adf46f2bf7658d8c22"
    )


def test_sha256_hex_accepts_str_and_bytes():
    from verge.hashing import sha256_hex

    assert sha256_hex("verge") == sha256_hex(b"verge")


def test_digest_json_is_stable_across_key_order():
    from verge.hashing import digest_json

    a = digest_json({"graph": {"nodes": [1, 2], "v": 1}, "v": 1})
    b = digest_json({"v": 1, "graph": {"v": 1, "nodes": [1, 2]}})
    assert a == b
    assert len(a) == 64


def test_digest_json_changes_when_content_changes():
    from verge.hashing import digest_json

    assert digest_json({"a": 1}) != digest_json({"a": 2})
    assert digest_json([1, 2]) != digest_json([2, 1])
