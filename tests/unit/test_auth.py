"""TDD — per-principal tokens and MCP access logging."""

import json

import pytest

pytestmark = pytest.mark.unit


def test_token_store_issue_and_verify(tmp_path):
    from verge.auth import TokenStore

    store = TokenStore(tmp_path)
    token = store.issue("alice", "producer", "team-a")

    assert token.principal == "alice"
    assert token.role == "producer"
    assert token.tenant == "team-a"

    verified = store.verify(token.token)
    assert verified is not None
    assert verified.principal == "alice"


def test_token_store_invalid_token(tmp_path):
    from verge.auth import TokenStore

    store = TokenStore(tmp_path)
    assert store.verify("invalid-token") is None


def test_token_store_revoke(tmp_path):
    from verge.auth import TokenStore

    store = TokenStore(tmp_path)
    token = store.issue("bob", "consumer", "team-b")
    assert store.verify(token.token) is not None
    assert store.revoke(token.token) is True
    assert store.verify(token.token) is None


def test_token_store_persists_across_restart(tmp_path):
    from verge.auth import TokenStore

    store1 = TokenStore(tmp_path)
    token = store1.issue("carol", "admin", "team-c")

    # New store instance (simulates restart)
    store2 = TokenStore(tmp_path)
    verified = store2.verify(token.token)
    assert verified is not None
    assert verified.principal == "carol"


def test_access_logger_records_calls():
    from verge.auth import AccessLogger

    logger = AccessLogger()
    logger.log(principal="alice", role="producer", tenant="team-a",
               tool="submit_task", status="ok", duration_ms=150.0)
    logger.log(principal="bob", role="consumer", tenant="team-b",
               tool="list_capabilities", status="ok", duration_ms=5.0)

    entries = logger.recent()
    assert len(entries) == 2
    assert entries[0]["principal"] == "alice"
    assert entries[1]["principal"] == "bob"


def test_access_logger_stats():
    from verge.auth import AccessLogger

    logger = AccessLogger()
    for _ in range(10):
        logger.log(principal="alice", role="producer", tenant="t",
                   tool="submit_task", status="ok", duration_ms=100.0)
    for _ in range(5):
        logger.log(principal="bob", role="consumer", tenant="t",
                   tool="list_capabilities", status="ok", duration_ms=10.0)

    stats = logger.stats()
    assert stats["total_calls"] == 15
    assert stats["unique_principals"] == 2
    assert stats["top_tools"][0][0] == "submit_task"


def test_access_logger_filters():
    from verge.auth import AccessLogger

    logger = AccessLogger()
    logger.log(principal="alice", role="producer", tenant="t",
               tool="submit_task", status="ok", duration_ms=100.0)
    logger.log(principal="bob", role="consumer", tenant="t",
               tool="list_capabilities", status="ok", duration_ms=50.0)

    alice_entries = logger.recent(principal="alice")
    assert len(alice_entries) == 1
    assert alice_entries[0]["principal"] == "alice"
