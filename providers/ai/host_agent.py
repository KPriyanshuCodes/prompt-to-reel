"""Host-agent content generator (M7, WS-A) — the M1–M6 behaviour.

The host agent's LLM does the research and authors the storyboard
(by hand, with the instagram_research_content / instagram_generate_reel
skills). This provider does not generate anything itself: it loads
the storyboard the agent supplies, or fails loudly telling the
agent to author one. It is the default for agent-driven runs where
the script is hand-crafted; the ``template`` provider is the
default for fully automated runs.
"""
from __future__ import annotations

import json
from pathlib import Path

from .base import ContentGenerator


class HostAgentContentGenerator(ContentGenerator):
    """Storyboard supplied by the host agent — never generated here."""

    def name(self) -> str:
        return "host_agent"

    def research(self, topic: str) -> dict:
        return {"topic": topic,
                "note": "Research is done by the host agent (instagram_research_content skill)."}

    def generate_storyboard(self, topic: str, research: dict | None = None,
                            storyboard_path: str | Path | None = None) -> dict:
        if storyboard_path is None:
            raise RuntimeError(
                "host_agent AI provider needs a storyboard: the host agent "
                "must author one (instagram_generate_reel skill) and pass "
                "--storyboard, or set ai: template in config/providers.yaml "
                "for automated generation.")
        data = json.loads(Path(storyboard_path).read_text(encoding="utf-8"))
        data.setdefault("topic", topic)
        return data
