"""Video source interface."""
from abc import ABC, abstractmethod
from pathlib import Path


class VideoSource(ABC):
    """Supply video clips for a reel. A source returns local file paths that
    FFmpeg can assemble; it never downloads anything silently."""

    @abstractmethod
    def get_clips(self, topic: str, count: int) -> list[Path]:
        """Return up to `count` local clip paths relevant to `topic`."""

    @abstractmethod
    def name(self) -> str:
        """Short provider name, e.g. 'local_stock'."""


class VideoRenderer(ABC):
    """Render a storyboard + per-scene voice files into a finished MP4.

    The animated renderer and the stock-video renderer are alternative
    implementations of ONE interface (M7, §2.5). The orchestrator picks
    one by config; a renderer never knows which TTS voice, login, or
    storage provider is in use.
    """

    @abstractmethod
    def render(self, storyboard_path: str | Path, voice_dir: str | Path,
               out_path: str | Path, style: str | None = None,
               frames_dir: str | Path | None = None) -> Path:
        """Render and return the finished video path.

        ``frames_dir`` is where the renderer may stage per-frame images;
        when None the renderer picks its own temporary location. Callers
        that render many frames should pass a directory on a large
        filesystem (the VM's /tmp is a small tmpfs that a 10-scene
        1080x1920 render can fill)."""

    @abstractmethod
    def name(self) -> str:
        """Short renderer name, e.g. 'animated'."""
