"""Music provider registry: ``none`` (voice only, the default) and
``local_bgm`` (optional local royalty-free track from ``assets/music/``).
Factories are lazy so importing this package never imports a music
implementation — the registry is the only place that does.
"""
from providers.registry import register_provider


def _none(**kwargs):
    from .base import NoMusic

    return NoMusic()


def _local_bgm(track=None, **kwargs):
    from .local_bgm import LocalBGM

    return LocalBGM(track=track)


register_provider("music", "none", _none)
register_provider("music", "local_bgm", _local_bgm)
