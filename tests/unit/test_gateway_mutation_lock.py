"""TDD — mutation serialization for concurrent gateway handlers (audit A5).

The gateway dispatches tools/call handlers through a threadpool, but
its state-mutating path is whole-file read-then-write everywhere: the
promotion ledger rewrites the entire JSONL file per append (with fsync
in the middle), the token store rewrites tokens.json per issue, the
domain provisioner mkdirs/writes. Two concurrent promotions therefore
read the same ledger, each append their own record, and the last
os.replace wins — records are silently lost. That is authority
corruption: a qualify/authorize/revoke record the operator believes is
durable simply never existed.

The fix pinned here: every state-mutating tool (submit_task,
revoke_capability, provision_domain, issue_token, rotate_token) holds
one coarse per-app lock, giving single-writer semantics. Read paths
stay lock-free.

N=8 concurrent submits of 8 DISTINCT task families run through the
production topology (one event loop, httpx ASGI transport, threadpool
dispatch): every family must land exactly its qualify + authorize pair
— 16 records — and the chain must verify.
"""

import asyncio
import json
import threading

import pytest

pytestmark = pytest.mark.unit

TOKEN = "mutation-lock-token"
FAMILY_TYPES = [f"data.demo.fam{i}" for i in range(8)]


def _install_stub_backend(monkeypatch, tmp_path):
    """An 8-family simulated backend so 8 submits each create their own
    capability (2 ledger records each: qualify + authorize)."""
    import verge.backends.families as families_mod
    from verge.backends.simulated import SimulatedBackend, _chain
    from verge.wiring import build_engine

    for task_type in FAMILY_TYPES:
        monkeypatch.setitem(
            families_mod.FAMILIES, task_type,
            {
                "input_key": "items",
                "output_key": "out",
                "example_input": {"items": ["  Alpha ", "Beta"]},
                "input_schema": {
                    "type": "object", "required": ["items"],
                    "properties": {"items": {"type": "array",
                                             "items": {"type": "string"}}},
                },
                "output_schema": {
                    "type": "object", "required": ["out"],
                    "properties": {"out": {"type": "array",
                                           "items": {"type": "string"}}},
                },
                "reference": lambda inp: {
                    "out": [s.strip().lower() for s in inp["items"]]
                },
            },
        )
    strategies = {
        task_type: _chain(
            "items", "out",
            [("list.map", {}, {"op": "string.trim"}),
             ("list.map", {}, {"op": "string.to_lower"})],
        )
        for task_type in FAMILY_TYPES
    }
    backend = SimulatedBackend("stub:mutation-lock@1.0.0", strategies)
    wired = build_engine(
        root=tmp_path / "registry", backend=backend,
        execution_log=tmp_path / "registry" / "executions.jsonl",
    )
    monkeypatch.setattr("verge.wiring.build_engine", lambda **kwargs: wired)
    return wired


def _task(task_type):
    return {
        "task_type": task_type,
        "input": {"items": ["  Alpha ", "Beta"]},
        "input_schema": {"type": "object", "required": ["items"],
                         "properties": {"items": {"type": "array",
                                                  "items": {"type": "string"}}}},
        "output_schema": {"type": "object", "required": ["out"],
                          "properties": {"out": {"type": "array",
                                                 "items": {"type": "string"}}}},
        "example_input": {"items": [" Gamma "]},
        "example_expected": {"out": ["gamma"]},
    }


def _fire_concurrent_submits(app, tasks):
    import httpx

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test",
        ) as client:
            bodies = [
                {"jsonrpc": "2.0", "id": i, "method": "tools/call",
                 "params": {"name": "submit_task", "arguments": task}}
                for i, task in enumerate(tasks)
            ]
            posts = [
                asyncio.create_task(client.post(
                    "/mcp", json=body,
                    headers={"Authorization": f"Bearer {TOKEN}"},
                ))
                for body in bodies
            ]
            responses = await asyncio.gather(*posts)
            return [
                json.loads(r.json()["result"]["content"][0]["text"])
                for r in responses
            ]

    return asyncio.run(scenario())


def _ledger(tmp_path):
    from verge.registry import CapabilityRegistry

    return CapabilityRegistry(tmp_path / "registry").ledger


def test_concurrent_submits_land_all_ledger_records(tmp_path, monkeypatch):
    """8 concurrent submits must append all 16 promotion records (8
    qualify + 8 authorize) with an intact chain. Pre-fix, the
    read-all-then-rewrite ledger silently drops records under this
    exact interleaving."""
    from verge.gateway import create_gateway

    _install_stub_backend(monkeypatch, tmp_path)
    app = create_gateway(verge_root=tmp_path / "registry", token=TOKEN)

    results = _fire_concurrent_submits(app, [_task(t) for t in FAMILY_TYPES])

    for result in results:
        assert result["status"] == "ok", result
        assert result["created_capability"] is True, result

    records = list(_ledger(tmp_path).iter_records())
    assert len(records) == 2 * len(FAMILY_TYPES), (
        f"{len(records)} of {2 * len(FAMILY_TYPES)} promotion records "
        "survived 8 concurrent submits — the rest were silently lost to "
        "unsynchronized whole-file ledger rewrites"
    )
    ok, first_bad = _ledger(tmp_path).verify()
    assert ok, f"ledger chain broken at index {first_bad}"
    promoted = {
        record["capability_id"]
        for record in records
        if record.get("event_type") == "authorize"
    }
    assert len(promoted) == len(FAMILY_TYPES), (
        "each family must end with its own authorized capability"
    )


def test_concurrent_submits_have_single_writer_ledger_access(
    tmp_path, monkeypatch
):
    """The single-writer invariant itself: at most ONE thread is inside
    HashChainLedger.append at any moment, measured across 8 concurrent
    submits (pre-fix the appends demonstrably overlap)."""
    import verge.ledger.chain as chain_mod
    from verge.gateway import create_gateway

    original = chain_mod.HashChainLedger.append
    state = {"active": 0, "peak": 0}
    guard = threading.Lock()

    def spy(self, record):
        with guard:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
        try:
            return original(self, record)
        finally:
            with guard:
                state["active"] -= 1

    monkeypatch.setattr(chain_mod.HashChainLedger, "append", spy)
    _install_stub_backend(monkeypatch, tmp_path)
    app = create_gateway(verge_root=tmp_path / "registry", token=TOKEN)

    results = _fire_concurrent_submits(app, [_task(t) for t in FAMILY_TYPES])
    assert all(r["status"] == "ok" for r in results)
    assert state["active"] == 0
    assert state["peak"] == 1, (
        f"{state['peak']} threads were inside the ledger append at once "
        "— mutations must have single-writer semantics"
    )


def test_concurrent_token_issuance_keeps_all_tokens(tmp_path, monkeypatch):
    """issue_token rewrites the whole tokens.json per call; concurrent
    issuances must not lose each other's writes (8 tokens issued, 8
    tokens verifiable)."""
    import httpx

    from verge.gateway import create_gateway

    _install_stub_backend(monkeypatch, tmp_path)
    app = create_gateway(verge_root=tmp_path / "registry", token=TOKEN)

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test",
        ) as client:
            bodies = [
                {"jsonrpc": "2.0", "id": i, "method": "tools/call",
                 "params": {"name": "issue_token", "arguments": {
                     "principal": f"principal-{i}", "role": "consumer",
                     "tenant": f"tenant-{i}",
                 }}}
                for i in range(8)
            ]
            posts = [
                asyncio.create_task(client.post(
                    "/mcp", json=body,
                    headers={"Authorization": f"Bearer {TOKEN}"},
                ))
                for body in bodies
            ]
            responses = await asyncio.gather(*posts)
            return [
                json.loads(r.json()["result"]["content"][0]["text"])
                for r in responses
            ]

    issued = asyncio.run(scenario())
    assert all(t["status"] == "issued" for t in issued), issued

    from verge.auth import TokenStore

    store = TokenStore(tmp_path / "tokens")
    for entry in issued:
        verified = store.verify(entry["token"])
        assert verified is not None, (
            f"token for {entry['principal']} was lost — tokens.json "
            "rewrites are not serialized"
        )
        assert verified.principal == entry["principal"]
