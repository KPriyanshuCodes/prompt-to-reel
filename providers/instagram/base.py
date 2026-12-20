"""Instagram provider interface (Milestone 1: no publishing).

There is intentionally no publish method here. Publishing is out of scope
for Milestone 1 and must never happen without explicit approval. Any future
publisher must be a separate, approval-gated implementation.
"""
from abc import ABC


class InstagramProvider(ABC):
    """Read-only account interface for Milestone 1. No publish method exists
    on purpose — see tests/test_approval_gate.py."""

    def __init__(self):
        raise NotImplementedError(
            "No Instagram provider is implemented in Milestone 1. "
            "Publishing is out of scope; content is saved locally for review.")
