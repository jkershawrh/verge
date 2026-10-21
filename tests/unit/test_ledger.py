"""TDD — the append-only hash-chained ledger (local are-immutable-ledger stand-in).

Red-first discipline: every test here was written and observed failing
before ``verge.ledger`` existed.

Normative properties under test:
- append-only: existing bytes are never rewritten or deleted
- hash-chained: index sequence, prev_hash linkage, digest correctness
- crash-atomic appends via tmp file + os.replace
- any tampered byte makes verify() fail at the tampered record's index
"""

import json

import pytest

pytestmark = pytest.mark.unit


def _record(reason: str) -> dict:
    return {
        "record_id": "0" * 64,
        "capability_id": "1" * 64,
        "event_type": "qualify",
        "reason": reason,
        "recorded_at": "2026-10-21T00:00:00Z",
    }


def _ledger(tmp_path, name="promotion.jsonl"):
    from verge.ledger.chain import HashChainLedger

    return HashChainLedger(tmp_path / name)


# -- append -----------------------------------------------------------------


def test_append_assigns_genesis_chain_to_first_record(tmp_path):
    from verge.ledger.chain import GENESIS_HASH

    ledger = _ledger(tmp_path)
    stored = ledger.append(_record("first"))

    assert stored["chain"]["index"] == 0
    assert stored["chain"]["prev_hash"] == "0" * 64
    assert stored["chain"]["prev_hash"] == GENESIS_HASH
    assert len(stored["chain"]["hash"]) == 64
    assert int(stored["chain"]["hash"], 16) >= 0  # hex digest
    assert set(stored) == {
        "record_id",
        "capability_id",
        "event_type",
        "reason",
        "recorded_at",
        "chain",
    }


def test_chain_hash_is_digest_of_record_with_chain_minus_hash(tmp_path):
    from verge.hashing import digest_json

    ledger = _ledger(tmp_path)
    stored = ledger.append(_record("first"))

    payload = {key: value for key, value in stored.items() if key != "chain"}
    payload["chain"] = {
        "index": stored["chain"]["index"],
        "prev_hash": stored["chain"]["prev_hash"],
    }
    assert stored["chain"]["hash"] == digest_json(payload)


def test_append_links_each_record_to_previous_hash(tmp_path):
    ledger = _ledger(tmp_path)
    first = ledger.append(_record("first"))
    second = ledger.append(_record("second"))
    third = ledger.append(_record("third"))

    assert second["chain"]["index"] == 1
    assert second["chain"]["prev_hash"] == first["chain"]["hash"]
    assert third["chain"]["index"] == 2
    assert third["chain"]["prev_hash"] == second["chain"]["hash"]
    assert len(ledger) == 3


def test_append_replaces_any_caller_supplied_chain_block(tmp_path):
    from verge.ledger.chain import GENESIS_HASH

    ledger = _ledger(tmp_path)
    poisoned = _record("first")
    poisoned["chain"] = {"index": 99, "prev_hash": "forged", "hash": "forged"}
    stored = ledger.append(poisoned)

    assert stored["chain"]["index"] == 0
    assert stored["chain"]["prev_hash"] == GENESIS_HASH
    assert ledger.verify() == (True, None)


def test_append_preserves_existing_bytes_as_prefix(tmp_path):
    path = tmp_path / "promotion.jsonl"
    ledger = _ledger(tmp_path)

    ledger.append(_record("first"))
    after_first = path.read_bytes()
    ledger.append(_record("second"))
    after_second = path.read_bytes()
    ledger.append(_record("third"))
    after_third = path.read_bytes()

    assert after_second.startswith(after_first)
    assert after_third.startswith(after_second)


# -- reading ----------------------------------------------------------------


def test_iter_records_roundtrips_stored_records(tmp_path):
    ledger = _ledger(tmp_path)
    first = ledger.append(_record("first"))
    second = ledger.append(_record("second"))

    assert list(ledger.iter_records()) == [first, second]

    # on-disk format is JSON lines
    lines = (tmp_path / "promotion.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0]) == first
    assert json.loads(lines[1]) == second


def test_ledger_persists_across_instances(tmp_path):
    path = tmp_path / "promotion.jsonl"
    ledger = _ledger(tmp_path)
    ledger.append(_record("first"))
    ledger.append(_record("second"))

    reopened = _ledger(tmp_path)
    assert len(reopened) == 2
    assert reopened.verify() == (True, None)
    assert [r["reason"] for r in reopened.iter_records()] == ["first", "second"]


def test_len_and_verify_on_missing_ledger(tmp_path):
    ledger = _ledger(tmp_path)
    assert len(ledger) == 0
    assert list(ledger.iter_records()) == []
    assert ledger.verify() == (True, None)


# -- verify -----------------------------------------------------------------


def test_verify_ok_on_intact_chain(tmp_path):
    ledger = _ledger(tmp_path)
    for reason in ("first", "second", "third"):
        ledger.append(_record(reason))
    assert ledger.verify() == (True, None)


def test_verify_reports_index_of_tampered_byte(tmp_path):
    path = tmp_path / "promotion.jsonl"
    ledger = _ledger(tmp_path)
    for reason in ("first", "second", "third"):
        ledger.append(_record(reason))
    assert ledger.verify() == (True, None)

    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    assert '"second"' in lines[1]
    lines[1] = lines[1].replace('"second"', '"sec0nd"')  # same length, new byte
    path.write_text("".join(lines), encoding="utf-8")

    assert ledger.verify() == (False, 1)


def test_verify_detects_tampered_hash_field(tmp_path):
    path = tmp_path / "promotion.jsonl"
    ledger = _ledger(tmp_path)
    stored = ledger.append(_record("first"))
    ledger.append(_record("second"))

    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    original_hash = stored["chain"]["hash"]
    forged = ("0" if original_hash[0] != "0" else "1") + original_hash[1:]
    assert forged != original_hash
    lines[0] = lines[0].replace(original_hash, forged)
    path.write_text("".join(lines), encoding="utf-8")

    assert ledger.verify() == (False, 0)


def test_verify_detects_tampered_index_field(tmp_path):
    path = tmp_path / "promotion.jsonl"
    ledger = _ledger(tmp_path)
    ledger.append(_record("first"))
    ledger.append(_record("second"))

    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    record = json.loads(lines[1])
    record["chain"]["index"] = 7
    lines[1] = json.dumps(record, separators=(",", ":")) + "\n"
    path.write_text("".join(lines), encoding="utf-8")

    assert ledger.verify() == (False, 1)


def test_verify_detects_tampered_prev_hash_linkage(tmp_path):
    path = tmp_path / "promotion.jsonl"
    ledger = _ledger(tmp_path)
    ledger.append(_record("first"))
    ledger.append(_record("second"))
    ledger.append(_record("third"))

    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    record = json.loads(lines[2])
    record["chain"]["prev_hash"] = "a" * 64
    lines[2] = json.dumps(record, separators=(",", ":")) + "\n"
    path.write_text("".join(lines), encoding="utf-8")

    assert ledger.verify() == (False, 2)


def test_verify_detects_corrupt_json_line(tmp_path):
    path = tmp_path / "promotion.jsonl"
    ledger = _ledger(tmp_path)
    ledger.append(_record("first"))
    ledger.append(_record("second"))

    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    lines[0] = "{" + lines[0]  # unparseable byte corruption
    path.write_text("".join(lines), encoding="utf-8")

    assert ledger.verify() == (False, 0)


# -- crash atomicity ---------------------------------------------------------


def test_append_is_crash_atomic(tmp_path, monkeypatch):
    import verge.ledger.chain as chain_module

    path = tmp_path / "promotion.jsonl"
    ledger = _ledger(tmp_path)
    ledger.append(_record("first"))
    before = path.read_bytes()

    def failing_replace(src, dst):
        raise OSError("simulated crash before replace")

    monkeypatch.setattr(chain_module.os, "replace", failing_replace)
    with pytest.raises(OSError):
        ledger.append(_record("second"))
    monkeypatch.undo()

    # the ledger is byte-for-byte the pre-crash content: no partial line
    assert path.read_bytes() == before
    assert len(ledger) == 1
    assert ledger.verify() == (True, None)
    # the temporary file was cleaned up
    assert [p.name for p in sorted(tmp_path.iterdir())] == ["promotion.jsonl"]

    # and the ledger is still usable after the failed append
    second = ledger.append(_record("second"))
    assert second["chain"]["index"] == 1
    assert len(ledger) == 2
    assert ledger.verify() == (True, None)


# -- compute_record_id --------------------------------------------------------


def test_compute_record_id_ignores_the_id_field_itself():
    from verge.ledger.chain import compute_record_id

    record = {"record_id": "declared-but-ignored", "payload": {"b": 2, "a": 1}}
    left = compute_record_id(record, "record_id")
    record["record_id"] = "also-ignored"
    right = compute_record_id(record, "record_id")

    assert left == right
    assert len(left) == 64


def test_compute_record_id_changes_when_body_changes():
    from verge.ledger.chain import compute_record_id

    assert compute_record_id({"x": 1}, "record_id") != compute_record_id(
        {"x": 2}, "record_id"
    )


def test_compute_record_id_uses_the_named_id_field():
    from verge.ledger.chain import compute_record_id

    assert compute_record_id({"capability_id": "z", "x": 1}, "capability_id") == (
        compute_record_id({"x": 1}, "capability_id")
    )
    assert compute_record_id({"record_id": "z", "x": 1}, "record_id") == (
        compute_record_id({"x": 1}, "record_id")
    )
