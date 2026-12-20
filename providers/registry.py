"""Provider registry (M7, WS-A) — the single selection point for providers.

Pattern (from docs/interfaces/core-engine.md §2, extended in §2.5):
every provider category (``tts``, ``video``, ``ai``, ``storage``,
``video_renderer``) is a registry of name -> factory. Core code asks
the registry for a provider by name; it never imports a provider
implementation directly. Only the registry modules (``providers/*/``
``__init__.py``) import implementations, and only lazily inside their
factories.

Registering a name twice is an error (a duplicate registration means
two implementations claim the same config value). Unknown names raise
``ValueError`` with the list of registered names, so a typo in
``config/providers.yaml`` fails loudly instead of silently degrading.
"""
from __future__ import annotations

from typing import Callable

_REGISTRIES: dict[str, dict[str, Callable]] = {}


def register_provider(category: str, name: str, factory: Callable) -> None:
    """Register `factory` under (category, name). Duplicates raise ValueError."""
    bucket = _REGISTRIES.setdefault(category, {})
    if name in bucket:
        raise ValueError(f"provider {name!r} already registered for category {category!r}")
    bucket[name] = factory


def get_provider(category: str, name: str, *args, **kwargs):
    """Instantiate the provider registered as (category, name)."""
    bucket = _REGISTRIES.get(category, {})
    if name not in bucket:
        known = sorted(bucket) or ["<none registered>"]
        raise ValueError(
            f"unknown {category} provider {name!r}; registered: {', '.join(known)}")
    return bucket[name](*args, **kwargs)


def list_providers(category: str) -> list[str]:
    """Sorted registered provider names for a category (empty list if none)."""
    return sorted(_REGISTRIES.get(category, {}))


def has_provider(category: str, name: str) -> bool:
    return name in _REGISTRIES.get(category, {})


def _reset_for_tests() -> None:
    """Clear all registries. Tests only — never called by production code."""
    _REGISTRIES.clear()
