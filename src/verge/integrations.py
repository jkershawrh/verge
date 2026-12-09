"""Component integrations — real implementations for gateway tools.

Each integration connects to the actual component service. If the service
is unreachable, the tool degrades gracefully to an honest "unavailable"
response — never a fake result.
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any


def _http_post(url: str, payload: dict, timeout: float = 10) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _http_get(url: str, timeout: float = 5, headers: dict | None = None) -> dict:
    request = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


# ─── ARE Ledger Integration ──────────────────────────────────────────

class AreLedgerClient:
    """Client for the ARE immutable ledger."""

    def __init__(self, grpc_url: str = "localhost:9092",
                 rest_url: str = "http://localhost:18080"):
        self._grpc_url = grpc_url
        self._rest_url = rest_url

    def available(self) -> bool:
        try:
            _http_get(f"{self._rest_url}/healthz", timeout=3)
            return True
        except Exception:
            return False

    def verify_receipt(self, receipt: dict, card: dict | None = None) -> dict:
        """Verify a proof receipt against the ledger chain."""
        if not self.available():
            return {
                "verified": False,
                "error": "ARE ledger unreachable",
                "status": "unavailable",
            }
        try:
            payload = {"receipt": receipt}
            if card:
                payload["card"] = card
            result = _http_post(
                f"{self._rest_url}/api/receipts/verify", payload
            )
            return {
                "verified": result.get("valid", False),
                "chain_hash": result.get("chain_hash"),
                "entry_index": result.get("entry_index"),
                "status": "verified" if result.get("valid") else "invalid",
            }
        except Exception as exc:
            return {"verified": False, "error": str(exc), "status": "error"}

    def chain_status(self) -> dict:
        """Verify the entire ledger chain integrity."""
        if not self.available():
            return {
                "valid": False,
                "error": "ARE ledger unreachable",
                "status": "unavailable",
            }
        try:
            result = _http_get(f"{self._rest_url}/api/verify")
            return {
                "valid": result.get("valid", False),
                "tip_hash": result.get("tip_hash"),
                "total_entries": result.get("total_entries", 0),
                "status": "ok" if result.get("valid") else "broken",
            }
        except Exception as exc:
            return {"valid": False, "error": str(exc), "status": "error"}


# ─── EAK Integration ─────────────────────────────────────────────────

class EakClient:
    """Client for the Earned Authority Kit."""

    def __init__(self, url: str = "http://localhost:8091"):
        self._url = url.rstrip("/")

    def available(self) -> bool:
        try:
            _http_get(f"{self._url}/health", timeout=3)
            return True
        except Exception:
            return False

    def check_authority(self, agent_id: str, action: str) -> dict:
        """Check whether an agent has authority for an action."""
        if not self.available():
            return {
                "authorized": False,
                "status": "unavailable",
                "error": "EAK service unreachable; defaulting to DENY (fail-closed)",
            }
        try:
            result = _http_post(
                f"{self._url}/api/v1/authority/evaluate/{agent_id}",
                {"action": action},
            )
            return {
                "authorized": result.get("authorized", False),
                "tier": result.get("tier"),
                "reason": result.get("reason", ""),
                "status": "checked",
            }
        except Exception as exc:
            return {
                "authorized": False,
                "status": "error",
                "error": f"EAK check failed: {exc} (fail-closed)",
            }


# ─── Guardian Integration ────────────────────────────────────────────

class GuardianClient:
    """Client for the Guardian safety coprocessor.

    Real response contract (POST /validate) is
    {"allowed": bool, "reason": str, "verdict_id": str, "confidence": float}.
    The previous code read a "safe"/"violations"/"compliance" shape the
    real service never sends, so a reachable Guardian's verdicts were
    effectively ignored: every live response mapped to safe=False defaults.

    Degraded-mode posture is explicit and configurable. Default is
    fail-open and documented: the VERGE sandbox is the hard runtime gate
    and Guardian is an advisory validation signal, so an unreachable
    Guardian reports "unavailable" rather than inventing a verdict. Pass
    fail_closed=True (or set VERGE_GUARDIAN_FAIL_CLOSED=1) to make an
    unreachable or erroring Guardian deny the validation instead.
    """

    def __init__(self, url: str = "http://localhost:8080",
                 fail_closed: bool | None = None):
        import os

        self._url = url.rstrip("/")
        if fail_closed is None:
            fail_closed = os.environ.get(
                "VERGE_GUARDIAN_FAIL_CLOSED", ""
            ).strip().lower() in {"1", "true", "yes", "on"}
        self._fail_closed = fail_closed

    def available(self) -> bool:
        try:
            _http_get(f"{self._url}/health", timeout=3)
            return True
        except Exception:
            return False

    def validate_action(self, action: dict) -> dict:
        """Validate an action against safety and compliance rules."""
        if not self.available():
            if self._fail_closed:
                return {
                    "safe": False,
                    "validated": False,
                    "status": "unavailable",
                    "note": "Guardian unreachable; failing closed",
                }
            return {
                "safe": True,  # fail-open for safety validation (VERGE sandbox is the hard gate)
                "validated": False,
                "status": "unavailable",
                "note": "Guardian unreachable; VERGE sandbox constraints remain enforced",
            }
        try:
            result = _http_post(f"{self._url}/validate", {"action": action})
            safe = bool(result.get("allowed", False))
            response = {
                "safe": safe,
                "validated": True,
                "reason": result.get("reason", ""),
                "verdict_id": result.get("verdict_id", ""),
                "confidence": result.get("confidence"),
                "status": "checked",
            }
            if not safe:
                response["note"] = "Guardian denied the action"
            return response
        except Exception as exc:
            if self._fail_closed:
                return {
                    "safe": False,
                    "validated": False,
                    "status": "error",
                    "error": str(exc),
                    "note": "Guardian error; failing closed",
                }
            return {
                "safe": True,
                "validated": False,
                "status": "error",
                "error": str(exc),
            }


# ─── agent-passport Integration ─────────────────────────────────────

class PassportClient:
    """Client for agent-passport identity service."""

    def __init__(self, url: str = "http://localhost:8081"):
        self._url = url.rstrip("/")

    def available(self) -> bool:
        try:
            _http_get(f"{self._url}/health", timeout=3)
            return True
        except Exception:
            return False

    def verify_agent(self, credential: str) -> dict:
        """Verify an agent's credential (signed, scoped, time-bound)."""
        if not self.available():
            return {
                "valid": False,
                "status": "unavailable",
                "error": "agent-passport unreachable; cannot verify identity",
            }
        try:
            result = _http_post(
                f"{self._url}/api/v1/verify",
                {"credential": credential},
            )
            return {
                "valid": result.get("valid", False),
                "agent_id": result.get("agent_id"),
                "scope": result.get("scope"),
                "expires_at": result.get("expires_at"),
                "revoked": result.get("revoked", False),
                "status": "verified" if result.get("valid") else "invalid",
            }
        except Exception as exc:
            return {"valid": False, "status": "error", "error": str(exc)}
