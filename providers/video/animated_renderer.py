"""Animated video renderer as a VideoRenderer provider (M7, WS-A).

Adapter only: delegates to the existing scripts/video/animated.py
renderer (M2, reused as-is). The `style` argument selects a style
definition from config/styles/ (default "whiteboard", the locked
look); styles are data, never a second renderer.
"""
from __future__ import annotations

from pathlib import Path

from .base import VideoRenderer


class AnimatedRenderer(VideoRenderer):
    def __init__(self, style: str | None = None):
        self.style = style or "whiteboard"

    def name(self) -> str:
        return "animated"

    def render(self, storyboard_path: str | Path, voice_dir: str | Path,
               out_path: str | Path, style: str | None = None,
               frames_dir: str | Path | None = None) -> Path:
        from scripts.video import animated

        return Path(animated.render(str(storyboard_path), str(voice_dir),
                                    str(out_path), style=style or self.style,
                                    frames_dir=frames_dir))
