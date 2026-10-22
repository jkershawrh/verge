"""Per-principal tokens and MCP access logging (Phase A).

Every MCP call is now logged with:
- WHO made the call (principal, from their token)
- WHAT tool they called
- WHEN they called it (timestamp)
- HOW LONG it took (duration)
- WHAT happened (status)

Tokens are per-principal: each team/agent gets their own token.
The token maps to a principal identity with role and tenant.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any


# ─── Principal tokens ─────────────────────────────────────────────────

class PrincipalToken:
    """A per-principal authentication token with role and tenant."""

    def __init__(self, token: str, principal: str, role: str, tenant: str):
        self.token = token
        self.principal = principal
        self.role = role  # admin | producer | consumer | auditor
        self.tenant = tenant

    def to_dict(self) -> dict:
        return {
            "principal": self.principal,
            "role": self.role,
            "tenant": self.tenant,
        }


class TokenStore:
    """Manages per-principal tokens. Filesystem-backed for the prototype;
    swap for Vault or a database in production."""

    def __init__(self, root: Path):
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)
        self._tokens_file = self._root / "tokens.json"

    def _load(self) -> dict[str, dict]:
        if self._tokens_file.exists():
            return json.loads(self._tokens_file.read_text())
        return {}

    def _save(self, tokens: dict) -> None:
        self._tokens_file.write_text(json.dumps(tokens, indent=2) + "\n")

    def issue(self, principal: str, role: str, tenant: str) -> PrincipalToken:
        """Issue a new token for a principal."""
        token = secrets.token_hex(24)
        tokens = self._load()
        # Store hash, not the raw token
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        tokens[token_hash] = {
            "principal": principal,
            "role": role,
            "tenant": tenant,
            "issued_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        self._save(tokens)
        return PrincipalToken(token, principal, role, tenant)

    def verify(self, token: str) -> PrincipalToken | None:
        """Verify a token and return the principal, or None if invalid."""
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        tokens = self._load()
        entry = tokens.get(token_hash)
        if entry is None:
            return None
        return PrincipalToken(
            token, entry["principal"], entry["role"], entry["tenant"]
        )

    def revoke(self, token: str) -> bool:
        """Revoke a token."""
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        tokens = self._load()
        if token_hash in tokens:
            del tokens[token_hash]
            self._save(tokens)
            return True
        return False

    def list_principals(self) -> list[dict]:
        """List all issued tokens (for admin use)."""
        tokens = self._load()
        return [
            {"principal": v["principal"], "role": v["role"],
             "tenant": v["tenant"], "issued_at": v["issued_at"]}
            for v in tokens.values()
        ]


# ─── Access logging ───────────────────────────────────────────────────

class AccessLogger:
    """Structured MCP access logging — every call recorded."""

    def __init__(self, log_path: Path | None = None):
        self._path = log_path
        self._entries: list[dict] = []

    def log(
        self,
        *,
        principal: str,
        role: str,
        tenant: str,
        tool: str,
        status: str,
        duration_ms: float,
        arguments_summary: str = "",
    ) -> None:
        entry = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "principal": principal,
            "role": role,
            "tenant": tenant,
            "tool": tool,
            "status": status,
            "duration_ms": round(duration_ms, 2),
            "arguments": arguments_summary[:200],  # bounded
        }
        self._entries.append(entry)
        if self._path:
            with open(self._path, "a") as fh:
                fh.write(json.dumps(entry) + "\n")

    def recent(self, limit: int = 100, principal: str | None = None,
               tool: str | None = None) -> list[dict]:
        """Recent access log entries, optionally filtered."""
        entries = self._entries
        if principal:
            entries = [e for e in entries if e["principal"] == principal]
        if tool:
            entries = [e for e in entries if e["tool"] == tool]
        return entries[-limit:]

    def stats(self) -> dict:
        """Access statistics."""
        total = len(self._entries)
        if not total:
            return {"total_calls": 0}
        by_tool: dict[str, int] = {}
        by_principal: dict[str, int] = {}
        for e in self._entries:
            by_tool[e["tool"]] = by_tool.get(e["tool"], 0) + 1
            by_principal[e["principal"]] = by_principal.get(e["principal"], 0) + 1
        avg_duration = sum(e["duration_ms"] for e in self._entries) / total
        return {
            "total_calls": total,
            "unique_principals": len(by_principal),
            "avg_duration_ms": round(avg_duration, 2),
            "top_tools": sorted(by_tool.items(), key=lambda x: -x[1])[:5],
            "top_principals": sorted(by_principal.items(), key=lambda x: -x[1])[:5],
        }
