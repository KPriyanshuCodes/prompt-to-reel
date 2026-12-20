"""TTS provider registry (M7, WS-A). Factories are lazy so importing
this package never imports a TTS implementation — the registry is
the only place that does.

Providers (set ``tts:`` in ``config/providers.yaml``):
- ``sarvam`` — Sarvam AI Bulbul v4 Flash via REST (default,
  ``SARVAM_API_KEY``); without a key runs fall back to Kokoro.
- ``muse_hinglish`` — host Muse TTS CLI, Hinglish voices.
- ``piper`` — local Piper fallback, no key.
- ``elevenlabs`` — ElevenLabs via REST (``ELEVENLABS_API_KEY``),
  configurable British English male/female presets.
- ``kokoro`` — Kokoro-82M via kokoro-onnx, local, free, offline,
  commercial-safe Hindi male/female presets (model files
  in assets/voices/, no key).
"""
from providers.registry import register_provider


def _muse_hinglish(role: str = "student", **kwargs):
    from .muse_tts import MuseTTS

    return MuseTTS(voice=role)


def _piper(role: str | None = None, **kwargs):
    from .piper_tts import PiperTTS

    return PiperTTS()


def _sarvam(role: str = "student", **kwargs):
    from .sarvam_tts import SarvamTTS

    return SarvamTTS(voice=role)


def _elevenlabs(role: str = "student", **kwargs):
    from .elevenlabs_tts import ElevenLabsTTS

    return ElevenLabsTTS(voice=role)


def _kokoro(role: str = "student", **kwargs):
    from .kokoro_tts import KokoroTTS

    # kwargs are forwarded (e.g. voices_dir for doctor.py's check, so
    # it can verify the model files under a given root).
    return KokoroTTS(voice=role, **kwargs)


register_provider("tts", "muse_hinglish", _muse_hinglish)
register_provider("tts", "piper", _piper)
register_provider("tts", "sarvam", _sarvam)
register_provider("tts", "elevenlabs", _elevenlabs)
register_provider("tts", "kokoro", _kokoro)
