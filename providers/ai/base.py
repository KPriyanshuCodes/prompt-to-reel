"""AI / content-generation provider interface (M7, WS-A, §2.5).

Research + storyboard generation. Default is the host agent's LLM
(``host_agent`` — the agent authoring the storyboard, as in M1–M6)
or the free, local, deterministic template generator (``template``),
which is the default in config/providers.yaml so the pipeline never
needs a paid LLM and never stops to ask.

A generator never publishes, never approves, and never invents
claims about a tool: the template generator only uses the five
tools and the generic capabilities already verified in the M2
storyboards.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class ContentGenerator(ABC):
    """Produce research + a storyboard for a topic."""

    @abstractmethod
    def name(self) -> str:
        """Short provider name, e.g. 'template'."""

    @abstractmethod
    def research(self, topic: str) -> dict:
        """Return a research brief dict for `topic` (tools, angle)."""

    @abstractmethod
    def generate_storyboard(self, topic: str, research: dict | None = None,
                            storyboard_path: str | Path | None = None) -> dict:
        """Return a storyboard dict for `topic` (10 scenes, renderer schema)."""
