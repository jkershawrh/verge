"""TDD — /health serves cached probe results (audit A3).

``/health`` calls ``_system_status``, which performs blocking urllib
probes against cascade and eval-cards with multi-second timeouts — on
the event loop. A deployment whose cascade endpoint is dead-but-slow
(a firewalled DROP instead of a refused connection) stalls /health for
the full probe timeout on every scrape, and the k8s liveness probe
kills the pod.

The fix: probe results are cached for a short TTL
(VERGE_PROBE_CACHE_SECONDS, default 10 s; malformed values fall back to
the default — fail-closed) and /health serves from that cache. The
refresh itself may run in a worker thread, never on the loop
(tested in test_event_loop_blocking.py).
"""

import time

import pytest

pytestmark = pytest.mark.unit

TOKEN = "probe-cache-token"


def _client(tmp_path):
    from fastapi.testclient import TestClient

    from verge.gateway import create_gateway

    app = create_gateway(verge_root=tmp_path / "registry", token=TOKEN)
    return TestClient(app)


@pytest.fixture
def dead_probe(monkeypatch):
    """urllib.urlopen that counts calls and fails like a dead endpoint.

    Patching urllib.request.urlopen works because the probe helpers do
    a local ``import urllib.request`` and call the module attribute at
    probe time.
    """
    calls = {"urlopen": 0}

    def fake_urlopen(url, timeout=None):
        calls["urlopen"] += 1
        raise OSError(f"dead endpoint (test): {url}")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    return calls


def test_health_serves_probes_from_cache(tmp_path, dead_probe):
    """Within the TTL a second /health must not re-probe the services."""
    client = _client(tmp_path)

    first = client.get("/health")
    assert first.status_code == 200
    assert first.json()["cascade"] == "unreachable"
    assert dead_probe["urlopen"] == 2  # cascade + eval-cards, probed once

    second = client.get("/health")
    assert second.status_code == 200
    assert dead_probe["urlopen"] == 2, (
        "the second /health re-probed the services — results must come "
        "from the probe cache within the TTL"
    )


def test_health_returns_promptly_with_dead_slow_endpoints(
    tmp_path, monkeypatch
):
    """/health is bounded even when the cascade endpoint hangs (a dead
    endpoint with a long socket timeout): the scrape is served from the
    probe cache instead of re-probing."""
    probe_seconds = 0.5

    def slow_dead_urlopen(url, timeout=None):
        time.sleep(probe_seconds)
        raise OSError(f"dead endpoint (test): {url}")

    monkeypatch.setattr("urllib.request.urlopen", slow_dead_urlopen)
    client = _client(tmp_path)

    warm = client.get("/health")  # cold cache: one probe round
    assert warm.status_code == 200

    t0 = time.monotonic()
    cached = client.get("/health")
    elapsed = time.monotonic() - t0
    assert cached.status_code == 200
    assert cached.json()["cascade"] == "unreachable"
    assert elapsed < 0.2, (
        f"/health took {elapsed:.2f}s with a dead cascade endpoint — it "
        "must serve from the probe cache, not re-probe per scrape"
    )


def test_probe_cache_ttl_is_env_configurable(tmp_path, monkeypatch,
                                             dead_probe):
    """VERGE_PROBE_CACHE_SECONDS tunes the cache; after expiry the next
    /health probes again."""
    monkeypatch.setenv("VERGE_PROBE_CACHE_SECONDS", "0.15")
    client = _client(tmp_path)

    client.get("/health")
    client.get("/health")
    assert dead_probe["urlopen"] == 2  # still cached

    time.sleep(0.2)  # TTL (0.15s) expires
    client.get("/health")
    assert dead_probe["urlopen"] == 4, "expired cache must be re-probed"


def test_invalid_probe_cache_env_falls_back_to_default(tmp_path, monkeypatch,
                                                       dead_probe):
    """A malformed TTL must not disable caching (fail-closed)."""
    monkeypatch.setenv("VERGE_PROBE_CACHE_SECONDS", "not-a-number")
    client = _client(tmp_path)

    client.get("/health")
    client.get("/health")
    assert dead_probe["urlopen"] == 2, (
        "a malformed VERGE_PROBE_CACHE_SECONDS must fall back to the "
        "default TTL, not disable the cache"
    )
