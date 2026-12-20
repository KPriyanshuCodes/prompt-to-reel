"""ElevenLabs TTS provider — British English narration via REST.

Calls the ElevenLabs text-to-speech API with ``requests`` (no SDK
required). The key comes from the ``ELEVENLABS_API_KEY`` environment
variable (set it in the local ``.env``, never in chat) or from the
constructor; it is never logged or printed.

Voice presets are configurable British English voices, one male and
one female, mapped to the student/teacher roles the pipeline already
uses:

- student — George, British male (``ELEVENLABS_VOICE_STUDENT`` overrides it).
- teacher — Charlotte, British female (``ELEVENLABS_VOICE_TEACHER`` overrides it).

Passing a raw ElevenLabs voice id as ``voice`` uses it as-is. The
model defaults to ``eleven_multilingual_v2`` (handles the Roman
Hinglish script; overridable with ``ELEVENLABS_MODEL_ID``).

The ``config/pronunciation.json`` respellings are applied to the
text before the API call, exactly as for the other providers
(``providers/tts/pronunciation.py``) — subtitles and scripts are
never changed.

ElevenLabs returns raw MP3 audio. For a ``.wav`` target it is
converted with FFmpeg, mirroring ``providers/tts/muse_tts.py``.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

import requests

from .base import TTSProvider
from .pronunciation import apply_pronunciation, load_pronunciation
from scripts import media_bins

API_BASE_URL = "https://api.elevenlabs.io/v1/text-to-speech"
DEFAULT_MODEL = "eleven_multilingual_v2"
# The API returns MP3. Anything this small is a truncated/failed render.
MIN_OUTPUT_BYTES = 1024

VOICES: dict[str, tuple[str, str]] = {
    # role -> (display name, ElevenLabs voice id)
    "student": ("George (British male)", "JBFqnCBsd6RMkjVDRZzb"),
    "teacher": ("Charlotte (British female)", "XB0fDUnXU5powFX5wT2x"),
}

_ROLE_ENV = {"student": "ELEVENLABS_VOICE_STUDENT",
             "teacher": "ELEVENLABS_VOICE_TEACHER"}


def _resolve_voice(role_or_id: str) -> tuple[str, str]:
    """Return (display name, voice id) for a role or a raw voice id."""
    if role_or_id in VOICES:
        env_key = _ROLE_ENV[role_or_id]
        override = os.environ.get(env_key)
        if override:
            return (f"{VOICES[role_or_id][0]} (override: {override})", override)
        return VOICES[role_or_id]
    return (role_or_id, role_or_id)


class ElevenLabsTTS(TTSProvider):
    """Synthesise British English narration with ElevenLabs."""

    def __init__(self, voice: str = "student",
                 api_key: str | None = None,
                 model_id: str | None = None,
                 pronunciation_path: str | Path | None = None):
        self.voice_name, self.voice_id = _resolve_voice(voice)
        self.role = voice if voice in VOICES else None
        self.api_key = api_key or os.environ.get("ELEVENLABS_API_KEY", "")
        self.model_id = model_id or os.environ.get(
            "ELEVENLABS_MODEL_ID", DEFAULT_MODEL)
        self._pronunciation = load_pronunciation(pronunciation_path)

    def _url(self) -> str:
        return f"{API_BASE_URL}/{self.voice_id}"

    def _headers(self) -> dict[str, str]:
        return {"xi-api-key": self.api_key,
                "Content-Type": "application/json",
                "Accept": "audio/mpeg"}

    def synthesize(self, text: str, output_path: str | Path) -> Path:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.api_key:
            raise RuntimeError(
                "ELEVENLABS_API_KEY is not set. Put your ElevenLabs API "
                "key in the local .env (ELEVENLABS_API_KEY=... — never "
                "paste a key in chat), or switch back to another TTS "
                "provider (`tts:` in config/providers.yaml).")
        spoken = apply_pronunciation(text, self._pronunciation)
        if not spoken.strip():
            raise ValueError("Cannot synthesise empty text.")

        payload = {
            "text": spoken,
            "model_id": self.model_id,
            "voice_settings": {
                "stability": 0.5,
                "similarity_boost": 0.75,
                "style": 0.0,
                "use_speaker_boost": True,
            },
        }
        try:
            response = requests.post(self._url(), json=payload,
                                     headers=self._headers(), timeout=120)
        except requests.RequestException as exc:
            raise RuntimeError(f"ElevenLabs TTS request failed: {exc}") from exc
        if response.status_code != 200:
            raise RuntimeError(
                "ElevenLabs TTS failed (HTTP %d): %s"
                % (response.status_code,
                   response.text[:500].strip()))
        audio = response.content
        if len(audio) < MIN_OUTPUT_BYTES:
            raise RuntimeError(
                "ElevenLabs TTS produced no usable audio for %r (%d bytes): "
                "the render was empty or truncated. Not falling back to "
                "another voice — fix the TTS call and retry."
                % (text[:60], len(audio)))

        # The API returns MP3. For a .mp3 target write it straight out;
        # for .wav convert with ffmpeg (same shape as MuseTTS).
        if output_path.suffix.lower() == ".mp3":
            output_path.write_bytes(audio)
            return output_path
        with tempfile.NamedTemporaryFile(
                suffix=".mp3", dir=str(output_path.parent), delete=False) as tmp:
            mp3_path = Path(tmp.name)
        try:
            mp3_path.write_bytes(audio)
            conv = subprocess.run(
                [media_bins.ffmpeg(), "-y", "-v", "error", "-i", str(mp3_path),
                 str(output_path)],
                capture_output=True, timeout=120)
        finally:
            mp3_path.unlink(missing_ok=True)
        if conv.returncode != 0:
            raise RuntimeError(
                "ffmpeg MP3->WAV conversion failed (exit %d): %s"
                % (conv.returncode, conv.stderr.decode("utf-8", "replace").strip()))
        if not output_path.is_file() or output_path.stat().st_size < MIN_OUTPUT_BYTES:
            raise RuntimeError(
                "ffmpeg conversion produced no usable WAV at %s." % output_path)
        return output_path

    def list_voices(self) -> list[str]:
        return [name for name, _ in VOICES.values()]
