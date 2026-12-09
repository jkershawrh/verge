"""Guardian integration contract tests (TDD).

The GuardianClient must speak the REAL Guardian Agent contract
(POST /validate -> {"allowed", "reason", "verdict_id", ...}), and its
degraded-mode posture must be explicit and configurable:
fail-open by default (the VERGE sandbox is the hard runtime gate,
Guardian is an advisory validation signal), fail-closed when asked.
"""

from __future__ import annotations

from verge.integrations import GuardianClient


def _client(fail_closed=None, **kwargs):
    return GuardianClient(url="http://localhost:8080", fail_closed=fail_closed, **kwargs)


class TestGuardianClientContract:
    def test_unreachable_fails_open_by_default(self, monkeypatch):
        monkeypatch.setattr("verge.integrations._http_get", lambda *a, **k: (_ for _ in ()).throw(Exception("down")))
        result = _client().validate_action({"type": "file_write"})
        assert result["safe"] is True
        assert result["validated"] is False
        assert result["status"] == "unavailable"
        assert "sandbox" in result["note"].lower()

    def test_unreachable_fails_closed_when_configured(self, monkeypatch):
        monkeypatch.setattr(
            "verge.integrations._http_get",
            lambda *a, **k: (_ for _ in ()).throw(Exception("down")),
        )
        result = _client(fail_closed=True).validate_action({"type": "file_write"})
        assert result["safe"] is False
        assert result["validated"] is False

    def test_fail_closed_from_environment(self, monkeypatch):
        monkeypatch.setattr(
            "verge.integrations._http_get",
            lambda *a, **k: (_ for _ in ()).throw(Exception("down")),
        )
        monkeypatch.setenv("VERGE_GUARDIAN_FAIL_CLOSED", "1")
        result = _client().validate_action({"type": "file_write"})
        assert result["safe"] is False

    def test_reads_the_real_guardian_verdict_denied(self, monkeypatch):
        """A reachable Guardian returning allowed=false must deny.

        The previous code read a 'safe' key the real service never sends,
        so real verdicts were effectively ignored.
        """
        monkeypatch.setattr("verge.integrations._http_get", lambda *a, **k: {"status": "healthy"})
        monkeypatch.setattr(
            "verge.integrations._http_post",
            lambda url, payload, timeout=10: {
                "allowed": False,
                "reason": "blocked by policy: action_type field",
                "verdict_id": "v_123",
                "confidence": 1.0,
            },
        )
        result = _client().validate_action({"action_type": "scale"})
        assert result["safe"] is False
        assert result["validated"] is True
        assert result["reason"] == "blocked by policy: action_type field"
        assert result["verdict_id"] == "v_123"
        assert result["status"] == "checked"

    def test_reads_the_real_guardian_verdict_allowed(self, monkeypatch):
        monkeypatch.setattr("verge.integrations._http_get", lambda *a, **k: {"status": "healthy"})
        monkeypatch.setattr(
            "verge.integrations._http_post",
            lambda url, payload, timeout=10: {"allowed": True, "reason": "ok", "verdict_id": "v_124"},
        )
        result = _client().validate_action({"terms": ["latency_cost"]})
        assert result["safe"] is True
        assert result["validated"] is True

    def test_http_error_fails_open_by_default(self, monkeypatch):
        monkeypatch.setattr("verge.integrations._http_get", lambda *a, **k: {"status": "healthy"})
        monkeypatch.setattr(
            "verge.integrations._http_post",
            lambda url, payload, timeout=10: (_ for _ in ()).throw(Exception("boom")),
        )
        result = _client().validate_action({"type": "file_write"})
        assert result["safe"] is True
        assert result["validated"] is False
        assert result["status"] == "error"

    def test_http_error_fails_closed_when_configured(self, monkeypatch):
        monkeypatch.setattr("verge.integrations._http_get", lambda *a, **k: {"status": "healthy"})
        monkeypatch.setattr(
            "verge.integrations._http_post",
            lambda url, payload, timeout=10: (_ for _ in ()).throw(Exception("boom")),
        )
        result = _client(fail_closed=True).validate_action({"type": "file_write"})
        assert result["safe"] is False
        assert result["validated"] is False
