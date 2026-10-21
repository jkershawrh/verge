"""VERGE L4: LLM backends (simulated test doubles; real-API adapters are
budget-gated and never invoked by default — D-003)."""

from verge.backends.families import FAMILIES
from verge.backends.ollama_backend import OllamaBackend
from verge.backends.simulated import SimulatedBackend, make_alpha, make_beta

__all__ = [
    "FAMILIES",
    "OllamaBackend",
    "SimulatedBackend",
    "make_alpha",
    "make_beta",
]
