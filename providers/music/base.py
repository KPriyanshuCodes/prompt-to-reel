"""Music provider interface.

``music: none`` (the default) means voice only. ``music: local_bgm``
(``providers/music/local_bgm.py``) mixes an optional local
royalty-free track from ``assets/music/`` underneath the voiceover.
The interface exists so a provider can be added without changing
the video assembly code; ``mix_with_voiceover`` is the uniform
hook ``scripts/run_job.py`` uses — the no-music implementation
returns the voiceover unchanged.
"""
from abc import ABC, abstractmethod
from pathlib import Path


class MusicProvider(ABC):
    """Supply a background music track, or None when music is disabled."""

    @abstractmethod
    def get_track(self, mood: str | None = None) -> Path | None:
        """Return a local audio file for `mood`, or None if no music is used."""

    def mix_with_voiceover(self, voiceover: str | Path,
                           out: str | Path | None = None,
                           level_db: float | None = None,
                           fade_out_s: float | None = None) -> Path:
        """Mix the track underneath `voiceover` and return the mixed
        path. The default (no music) returns the voiceover unchanged."""
        return Path(voiceover)


class NoMusic(MusicProvider):
    """Explicit no-music provider — the default."""

    def get_track(self, mood: str | None = None) -> Path | None:
        return None
