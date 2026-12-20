"""Text-to-speech provider interface."""
from abc import ABC, abstractmethod
from pathlib import Path


class TTSProvider(ABC):
    """Synthesise spoken audio from text. Implementations must be local-first
    where possible and must never require a paid key for Milestone 1."""

    @abstractmethod
    def synthesize(self, text: str, output_path: str | Path) -> Path:
        """Write spoken audio of `text` to `output_path` (WAV) and return the path."""

    @abstractmethod
    def list_voices(self) -> list[str]:
        """Return the voice names this provider can use."""
