"""TDD — per-tenant rate limiting (Phase 5 SaaS)."""

import time

import pytest

pytestmark = pytest.mark.unit


def test_rate_limiter_allows_under_limit():
    from verge.saas import RateLimiter

    limiter = RateLimiter(max_calls=5, window_seconds=60)
    for i in range(5):
        assert limiter.check(tenant="acme", tool="submit_task") is True


def test_rate_limiter_blocks_over_limit():
    from verge.saas import RateLimiter

    limiter = RateLimiter(max_calls=3, window_seconds=60)
    for i in range(3):
        assert limiter.check(tenant="acme", tool="submit_task") is True
    # 4th call should be blocked
    assert limiter.check(tenant="acme", tool="submit_task") is False


def test_rate_limiter_is_per_tenant():
    from verge.saas import RateLimiter

    limiter = RateLimiter(max_calls=2, window_seconds=60)
    assert limiter.check(tenant="acme", tool="submit_task") is True
    assert limiter.check(tenant="acme", tool="submit_task") is True
    assert limiter.check(tenant="acme", tool="submit_task") is False
    # Different tenant has their own budget
    assert limiter.check(tenant="beta", tool="submit_task") is True


def test_rate_limiter_is_per_tool():
    from verge.saas import RateLimiter

    limiter = RateLimiter(max_calls=2, window_seconds=60)
    assert limiter.check(tenant="acme", tool="submit_task") is True
    assert limiter.check(tenant="acme", tool="submit_task") is True
    assert limiter.check(tenant="acme", tool="submit_task") is False
    # Different tool has its own budget
    assert limiter.check(tenant="acme", tool="list_capabilities") is True


def test_rate_limiter_resets_after_window():
    from verge.saas import RateLimiter

    limiter = RateLimiter(max_calls=1, window_seconds=0.1)
    assert limiter.check(tenant="acme", tool="submit_task") is True
    assert limiter.check(tenant="acme", tool="submit_task") is False
    # Wait for window to expire
    time.sleep(0.15)
    assert limiter.check(tenant="acme", tool="submit_task") is True


def test_rate_limiter_returns_retry_after():
    from verge.saas import RateLimiter

    limiter = RateLimiter(max_calls=1, window_seconds=60)
    limiter.check(tenant="acme", tool="submit_task")
    result = limiter.check_with_details(tenant="acme", tool="submit_task")
    assert result["allowed"] is False
    assert "retry_after_seconds" in result
    assert result["retry_after_seconds"] > 0
