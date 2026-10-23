"""OpenAI-compatible backend: /v1/chat/completions transport.

Shares the prompt/parse/retry core with :class:`OllamaBackend` (subclass),
overriding only the transport: standard OpenAI chat-completions payload and
usage accounting. Targets the racmaas LiteLLM gateway (Claude via the local
stripping proxy), vLLM, KServe — any OpenAI-compatible endpoint.

Credentials: injected ``api_key`` or read at construction from
``api_key_file`` (mode-600 file). The key is never logged, never serialized
into traces — only its LENGTH-neutral provenance (identity prefix) is.

Governance note (D-015): racmaas Claude models are reserved for non-text
work by the standing modality rules; their use here is an explicit,
owner-authorized, bounded programmatic exception for VERGE's real-model
experiments (structured graph proposals only, ~tens of calls).
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from verge.backends.ollama_backend import OllamaBackend, _default_post

#: Local stripping proxy → Red Hat MaaS LiteLLM gateway (Vertex Claude).
RACMAAS_BASE_URL = "http://127.0.0.1:8788/v1"
RACMAAS_KEY_FILE = Path.home() / ".config" / "opencode" / "racmaas.key"


def make_racmaas(model: str, **kwargs) -> "OpenAICompatBackend":
    """Backend for a racmaas-served model (key loaded from the 600-mode file)."""
    return OpenAICompatBackend(
        model,
        url=RACMAAS_BASE_URL,
        api_key_file=RACMAAS_KEY_FILE,
        identity_prefix="racmaas",
        **kwargs,
    )


#: EnMaaS gateway (GLM 5.3 — no usage cost per the supplied portal).
ENMAAS_BASE_URL = "https://api.enmaas.devshift.net/v1"
ENMAAS_MODEL = "rits/zai-org/glm-5-3"
_OPENCODE_CONFIG = Path.home() / ".config" / "opencode" / "opencode.json"


def _enmaas_key() -> str:
    """API key: env var first, then the opencode-materialized temp file.
    Never logged."""
    import os

    key = os.environ.get("ENMAAS_API_KEY", "")
    if key and not key.startswith("{env:"):
        return key.strip()
    candidates = [
        Path("/private/var/folders/qh/kgyp2lln3nb8t1rt2yc1rr4w0000gn/T"
             "/opencode/enmaas-key"),
        Path.home() / ".config" / "opencode" / "enmaas.key",
    ]
    for path in candidates:
        if path.is_file():
            value = path.read_text().strip()
            if value and not value.startswith("{env:"):
                return value
    raise RuntimeError(
        "EnMaaS API key not found: set ENMAAS_API_KEY or create "
        "~/.config/opencode/enmaas.key"
    )


def make_enmaas(model: str = ENMAAS_MODEL, **kwargs) -> "OpenAICompatBackend":
    """Backend for the EnMaaS gateway (GLM 5.3 — free per the portal).

    GLM 5.3 is a reasoning model: uncontrolled, solve prompts generate
    minutes of chain-of-thought while the socket streams (read timeouts
    never fire — found live on the pilot). Default ``reasoning_effort:
    low`` caps the deliberation (measured: 13.4s → 3.0s on a classify
    prompt, identical answers); override per-backend if deliberation
    is wanted.
    """
    kwargs.pop("timeout_s", None)  # OpenAICompatBackend handles it
    kwargs.setdefault("reasoning_effort", "low")
    return OpenAICompatBackend(
        model,
        url=ENMAAS_BASE_URL,
        api_key=_enmaas_key(),
        identity_prefix="enmaas",
        **kwargs,
    )


def make_backend(spec: str, **kwargs):
    """Parse a model spec: 'racmaas:<model>' → racmaas gateway;
    'enmaas' (or 'enmaas:<model>') → EnMaaS/GLM; anything else is an
    Ollama model name on the local server."""
    if spec.startswith("racmaas:"):
        return make_racmaas(spec.split(":", 1)[1], **kwargs)
    if spec == "enmaas" or spec.startswith("enmaas:"):
        model = spec.split(":", 1)[1] if ":" in spec else ENMAAS_MODEL
        return make_enmaas(model, **kwargs)
    return OllamaBackend(spec, **kwargs)


class OpenAICompatBackend(OllamaBackend):
    """Real-model backend over the OpenAI chat-completions protocol."""

    def __init__(
        self,
        model: str,
        url: str = "http://localhost:11434/v1",
        *,
        api_key: str | None = None,
        api_key_file: Path | None = None,
        post: Callable | None = None,
        max_attempts: int = 3,
        timeout_s: float = 240.0,
        identity_prefix: str = "openai-compat",
        reasoning_effort: str | None = None,
    ):
        if api_key is None and api_key_file is not None:
            api_key = Path(api_key_file).read_text(encoding="utf-8").strip()
        super().__init__(
            model, url, post=post, max_attempts=max_attempts,
            timeout_s=timeout_s,
        )
        self._api_key = api_key
        self._identity_prefix = identity_prefix
        # Reasoning models (e.g. GLM 5.3 via EnMaaS) emit long chain-of-
        # thought before the answer; uncontrolled, a complex solve prompt
        # generates for minutes while the socket streams (read timeouts
        # never fire). ``reasoning_effort`` caps the deliberation. Measured
        # on EnMaaS: a classify prompt runs 13.4s baseline vs 3.0s at
        # ``low`` with identical answers.
        self._reasoning_effort = reasoning_effort
        if post is None and api_key is not None:
            key = api_key
            self._post = lambda u, p, t: _default_post(
                u, p, t, headers={"Authorization": f"Bearer {key}"}
            )

    def identity(self) -> dict:
        host = self._url.split("//")[-1]
        return {
            "identity": f"{self._identity_prefix}:{self._model}@{host}",
            "kind": "real-api",
        }

    def _call(self, messages: list) -> tuple[str, int, int]:
        payload = {
            "model": self._model,
            "messages": messages,
            "temperature": 0.0,
        }
        if self._reasoning_effort:
            payload["reasoning_effort"] = self._reasoning_effort
        response = self._post(
            f"{self._url}/chat/completions", payload, self._timeout_s
        )
        choices = response.get("choices") or [{}]
        usage = response.get("usage") or {}
        return (
            (choices[0].get("message") or {}).get("content", ""),
            int(usage.get("prompt_tokens") or 0),
            int(usage.get("completion_tokens") or 0),
        )
