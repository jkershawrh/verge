"""VERGE L4: LLM backends (simulated test doubles; real-API adapters are
budget-gated and never invoked by default — D-003)."""

from verge.backends.families import FAMILIES
from verge.backends.ollama_backend import OllamaBackend
from verge.backends.openai_compat import (
    ENMAAS_MODEL,
    OpenAICompatBackend,
    make_backend,
    make_enmaas,
    make_racmaas,
)
from verge.backends.simulated import SimulatedBackend, make_alpha, make_beta

__all__ = [
    "ENMAAS_MODEL",
    "FAMILIES",
    "OllamaBackend",
    "OpenAICompatBackend",
    "SimulatedBackend",
    "make_alpha",
    "make_backend",
    "make_beta",
    "make_enmaas",
    "make_racmaas",
]
