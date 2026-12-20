"""Kokoro TTS provider — free, offline, commercial-safe Hindi — the unlimited fallback.

Uses ``kokoro-onnx`` (MIT package; Kokoro-82M model Apache 2.0):
ONNX Runtime, CPU-friendly on Windows, no PyTorch, no API key and
no network at synthesis time — the ₹0-forever provider, so a Reel
never has to spend money on ElevenLabs.

The model files are NOT shipped in the repo (they are ~300 MB):
download them once into ``assets/voices/`` —

- ``kokoro-v1.0.onnx`` (~310 MB) and ``voices-v1.0.bin`` (~27 MB)
  from https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/

``kokoro-onnx`` itself is also user-installed (``pip install
kokoro-onnx``) and is imported lazily, so a minimal install without
it still imports this module and the provider registry — synthesis
then fails loudly with the install instructions instead of breaking
the import. The model/voices paths are overridable with
``KOKORO_MODEL_PATH`` / ``KOKORO_VOICES_PATH``.

Voice presets are Hindi, one male and one female, mapped
to the student/teacher roles the pipeline already uses
(``config/voice.md``):

- student — Hindi male (``hm_omega``;
  ``KOKORO_VOICE_STUDENT`` overrides it).
- teacher — Hindi female (``hf_alpha``;
  ``KOKORO_VOICE_TEACHER`` overrides it).

Language defaults to ``hi`` (overridable with ``KOKORO_LANG``).

The ``config/pronunciation.json`` respellings are applied to the
text before synthesis, exactly as for the other providers
(``providers/tts/pronunciation.py``) — subtitles and scripts are
never changed.

Audio is written as WAV (24 kHz, mono, 16-bit PCM); for a ``.mp3``
target it is converted with FFmpeg, mirroring the other providers.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import wave
from pathlib import Path

from .base import TTSProvider
from .pronunciation import apply_pronunciation, load_pronunciation
from scripts import media_bins

MODEL_FILE = "kokoro-v1.0.onnx"
VOICES_FILE = "voices-v1.0.bin"
MODEL_URL = ("https://github.com/thewh1teagle/kokoro-onnx/releases"
             "/download/model-files-v1.0/kokoro-v1.0.onnx")
VOICES_URL = ("https://github.com/thewh1teagle/kokoro-onnx/releases"
              "/download/model-files-v1.0/voices-v1.0.bin")
DEFAULT_LANGUAGE = "hi"
DEFAULT_SPEED = 1.0
# Anything this small is a truncated/failed render.
MIN_OUTPUT_BYTES = 1024

VOICES: dict[str, tuple[str, str]] = {
    # role -> (display name, Kokoro voice id)
    "student": ("Hindi male", "hm_omega"),
    "teacher": ("Hindi female", "hf_alpha"),
}

_ROLE_ENV = {"student": "KOKORO_VOICE_STUDENT",
             "teacher": "KOKORO_VOICE_TEACHER"}


def _resolve_voice(role_or_voice: str) -> tuple[str, str]:
    """Return (display name, voice id) for a role or a raw voice id."""
    if role_or_voice in VOICES:
        env_key = _ROLE_ENV[role_or_voice]
        override = os.environ.get(env_key)
        if override:
            override = override.strip().lower()
            return (f"{VOICES[role_or_voice][0]} (override: {override})",
                    override)
        return VOICES[role_or_voice]
    voice = role_or_voice.strip().lower()
    return (role_or_voice, voice)


def _default_voices_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "assets" / "voices"


class KokoroTTS(TTSProvider):
    """Synthesise Hindi narration locally with Kokoro-82M.

    The ``kokoro_onnx`` package and the model files are loaded lazily
    on the first synthesis, so constructing this provider never
    fails on a machine without them — synthesis does, loudly, with
    the exact install/download fix.
    """

    # Download URLs, also readable from the provider instance so
    # doctor.py can report them without importing this implementation
    # directly (M7, R3 — core code never imports a provider module).
    model_url = MODEL_URL
    voices_url = VOICES_URL

    def __init__(self, voice: str = "student",
                 model_path: str | Path | None = None,
                 voices_path: str | Path | None = None,
                 voices_dir: str | Path | None = None,
                 language: str | None = None,
                 pronunciation_path: str | Path | None = None):
        self.voice_name, self.voice = _resolve_voice(voice)
        self.role = voice if voice in VOICES else None
        self.language = language or os.environ.get("KOKORO_LANG", DEFAULT_LANGUAGE)
        self._pronunciation = load_pronunciation(pronunciation_path)
        voices_dir = Path(voices_dir) if voices_dir else _default_voices_dir()
        self.model_path = Path(
            model_path or os.environ.get("KOKORO_MODEL_PATH")
            or voices_dir / MODEL_FILE)
        self.voices_path = Path(
            voices_path or os.environ.get("KOKORO_VOICES_PATH")
            or voices_dir / VOICES_FILE)
        self._kokoro = None

    def _load(self):
        """Import kokoro_onnx and load the model (once)."""
        if self._kokoro is not None:
            return self._kokoro
        try:
            from kokoro_onnx import Kokoro
        except ImportError as exc:
            raise RuntimeError(
                "kokoro_onnx is not installed. Install it with: "
                "pip install kokoro-onnx "
                "(MIT package; no key, no account — the model runs "
                "offline), or switch back to another TTS provider "
                "(`tts:` in config/providers.yaml).") from exc
        missing = [p for p in (self.model_path, self.voices_path)
                   if not p.is_file()]
        if missing:
            raise FileNotFoundError(
                "Kokoro model file(s) missing: "
                + ", ".join(str(p) for p in missing)
                + ". Download them once into assets/voices/:\n"
                f"  {MODEL_URL}\n  {VOICES_URL}")
        self._kokoro = Kokoro(str(self.model_path), str(self.voices_path))
        return self._kokoro

    def synthesize(self, text: str, output_path: str | Path) -> Path:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        spoken = apply_pronunciation(text, self._pronunciation)
        if not spoken.strip():
            raise ValueError("Cannot synthesise empty text.")
        kokoro = self._load()
        samples, sample_rate = kokoro.create(
            spoken, voice=self.voice, speed=DEFAULT_SPEED,
            lang=self.language)
        pcm = _to_pcm16(samples)
        if len(pcm) < MIN_OUTPUT_BYTES:
            raise RuntimeError(
                "Kokoro TTS produced no usable audio for %r (%d bytes): "
                "the render was empty or truncated. Not falling back to "
                "another voice — fix the TTS call and retry."
                % (text[:60], len(pcm)))
        if output_path.suffix.lower() == ".wav":
            _write_wav(output_path, pcm, sample_rate)
            return output_path
        with tempfile.NamedTemporaryFile(
                suffix=".wav", dir=str(output_path.parent),
                delete=False) as tmp:
            wav_path = Path(tmp.name)
        try:
            _write_wav(wav_path, pcm, sample_rate)
            conv = subprocess.run(
                [media_bins.ffmpeg(), "-y", "-v", "error", "-i", str(wav_path),
                 str(output_path)],
                capture_output=True, timeout=120)
        finally:
            wav_path.unlink(missing_ok=True)
        if conv.returncode != 0:
            raise RuntimeError(
                "ffmpeg WAV->MP3 conversion failed (exit %d): %s"
                % (conv.returncode, conv.stderr.decode("utf-8", "replace").strip()))
        if not output_path.is_file() or output_path.stat().st_size < MIN_OUTPUT_BYTES:
            raise RuntimeError(
                "ffmpeg conversion produced no usable MP3 at %s." % output_path)
        return output_path

    def list_voices(self) -> list[str]:
        return [name for name, _ in VOICES.values()]


def _to_pcm16(samples) -> bytes:
    """Convert Kokoro's float32 samples in [-1, 1] to 16-bit PCM bytes."""
    import numpy as np

    arr = np.asarray(samples, dtype=np.float32)
    clipped = np.clip(arr, -1.0, 1.0)
    return (clipped * 32767).astype("<i2").tobytes()


def _write_wav(path: Path, pcm: bytes, sample_rate: int) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(int(sample_rate))
        wav.writeframes(pcm)
