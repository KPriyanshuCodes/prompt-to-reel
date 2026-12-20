"""Sarvam AI Bulbul TTS provider — Hinglish narration via REST.

Calls the Sarvam AI text-to-speech API (Bulbul v4 Flash) with
``requests``. No Sarvam SDK is required, and no key is ever logged or
printed: the key comes from the ``SARVAM_API_KEY`` environment
variable (set it in the local ``.env``, never in chat) or from the
constructor.

Voice presets are Bulbul v4 personas (``<name>_enhi_<style>`` —
Hinglish, code-mixed English + Hindi), one male and one female,
mapped to the student/teacher roles the pipeline already uses
(``config/voice.md``):

- student — Sunny, male (``sunny_enhi_customer``; ``SARVAM_VOICE_STUDENT``
  overrides it).
- teacher — Simran, female (``simran_enhi_customer``;
  ``SARVAM_VOICE_TEACHER`` overrides it).

Speaker ids are normalised to lowercase before sending: Sarvam
persona ids are lowercase, and a mixed-case override would be
rejected. Passing a raw speaker id as ``voice`` uses it as-is
(also lowercased).

The target language defaults to ``hi-IN`` (the Hinglish code-mix the
scripts are written in) and is overridable with ``SARVAM_LANGUAGE``.
The model defaults to ``bulbul:v4-flash`` (overridable with
``SARVAM_MODEL``). Bulbul v3 is the API default when the model is
omitted, but its speakers are bare v3 names (e.g. ``mani``,
``priya``), NOT ``_enhi_`` personas — a v4 persona on v3 (or vice
versa) is rejected, so switch the voices too when switching models.

The ``config/pronunciation.json`` respellings are applied to the
text before the API call, exactly as for the other providers
(``providers/tts/pronunciation.py``) — subtitles and scripts are
never changed.

Sarvam returns base64-encoded audio (``audios[0]``); a raw-audio
response is also accepted. The requested codec follows the output
target (``wav`` for ``.wav``, ``mp3`` for ``.mp3``); for a ``.mp3``
target the WAV is converted with FFmpeg, mirroring
``providers/tts/muse_tts.py``.
"""
from __future__ import annotations

import base64
import os
from pathlib import Path

import requests

from .base import TTSProvider
from .pronunciation import apply_pronunciation, load_pronunciation

API_URL = "https://api.sarvam.ai/text-to-speech"
DEFAULT_MODEL = "bulbul:v4-flash"
DEFAULT_LANGUAGE = "hi-IN"
DEFAULT_SAMPLE_RATE = 24000
# The API returns audio. Anything this small is a truncated/failed render.
MIN_OUTPUT_BYTES = 1024

VOICES: dict[str, tuple[str, str]] = {
    # role -> (display name, Bulbul v4 persona id, lowercase)
    "student": ("Sunny (male)", "sunny_enhi_customer"),
    "teacher": ("Simran (female)", "simran_enhi_customer"),
}

_ROLE_ENV = {"student": "SARVAM_VOICE_STUDENT", "teacher": "SARVAM_VOICE_TEACHER"}


def _resolve_speaker(role_or_speaker: str) -> tuple[str, str]:
    """Return (display name, speaker id) for a role or a raw speaker id.

    Speaker ids are lowercased: Sarvam persona ids are lowercase and
    a mixed-case id is rejected by the API.
    """
    if role_or_speaker in VOICES:
        env_key = _ROLE_ENV[role_or_speaker]
        override = os.environ.get(env_key)
        if override:
            override = override.strip().lower()
            return (f"{VOICES[role_or_speaker][0]} (override: {override})",
                    override)
        return VOICES[role_or_speaker]
    speaker = role_or_speaker.strip().lower()
    return (role_or_speaker, speaker)


class SarvamTTS(TTSProvider):
    """Synthesise Hinglish narration with Sarvam AI Bulbul v4 Flash."""

    def __init__(self, voice: str = "student",
                 api_key: str | None = None,
                 language: str | None = None,
                 model: str | None = None,
                 pronunciation_path: str | Path | None = None):
        self.voice_name, self.speaker = _resolve_speaker(voice)
        self.role = voice if voice in VOICES else None
        self.api_key = api_key or os.environ.get("SARVAM_API_KEY", "")
        self.language = language or os.environ.get("SARVAM_LANGUAGE", DEFAULT_LANGUAGE)
        self.model = model or os.environ.get("SARVAM_MODEL", DEFAULT_MODEL)
        self._pronunciation = load_pronunciation(pronunciation_path)

    def _headers(self) -> dict[str, str]:
        return {"api-subscription-key": self.api_key,
                "Content-Type": "application/json"}

    def synthesize(self, text: str, output_path: str | Path) -> Path:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.api_key:
            raise RuntimeError(
                "SARVAM_API_KEY is not set. Put your Sarvam API key in the "
                "local .env (SARVAM_API_KEY=... — never paste a key in "
                "chat), or switch back to another TTS provider "
                "(`tts:` in config/providers.yaml).")
        spoken = apply_pronunciation(text, self._pronunciation)
        if not spoken.strip():
            raise ValueError("Cannot synthesise empty text.")

        # The requested codec follows the output target: a .wav target
        # asks for wav and is written straight out; a .mp3 target asks
        # for mp3 and is written straight out too.
        codec = "mp3" if output_path.suffix.lower() == ".mp3" else "wav"
        payload = {
            # Current Sarvam REST contract (docs.sarvam.ai, checked
            # 2026-12-18): required field is `text` (string, up to
            # 2,500 chars). The legacy `inputs` array is undocumented
            # now, capped at 500 chars/item, and unknown fields are
            # ignored, so `inputs` alone risks a missing-text 400.
            "text": spoken,
            "language_code": self.language,
            "speaker": self.speaker,
            "pitch": 0.0,
            "loudness": 1.0,
            "enable_preprocessing": True,
            "speech_sample_rate": DEFAULT_SAMPLE_RATE,
            "output_audio_codec": codec,
            "model": self.model,
        }
        try:
            response = requests.post(API_URL, json=payload,
                                     headers=self._headers(), timeout=120)
        except requests.RequestException as exc:
            raise RuntimeError(f"Sarvam TTS request failed: {exc}") from exc
        if response.status_code != 200:
            raise RuntimeError(
                "Sarvam TTS failed (HTTP %d): %s"
                % (response.status_code,
                   response.text[:500].strip()))
        audio = self._extract_audio(response)
        if len(audio) < MIN_OUTPUT_BYTES:
            raise RuntimeError(
                "Sarvam TTS produced no usable audio for %r (%d bytes): "
                "the render was empty or truncated. Not falling back to "
                "another voice — fix the TTS call and retry."
                % (text[:60], len(audio)))

        # The returned audio is already in the requested codec, so it
        # is written straight out for both .wav and .mp3 targets.
        output_path.write_bytes(audio)
        return output_path

    @staticmethod
    def _extract_audio(response: requests.Response) -> bytes:
        """Decode the audio from a Sarvam response.

        Bulbul returns JSON ``{"audios": ["<base64 audio>", ...]}``; a
        raw-audio response (``audio/*`` content type) is accepted too.
        """
        content_type = (response.headers.get("Content-Type") or "").lower()
        if content_type.startswith("audio/"):
            return response.content
        try:
            data = response.json()
        except ValueError:
            return response.content
        audios = data.get("audios") or ([data["audio"]] if data.get("audio") else [])
        if not audios:
            raise RuntimeError(
                "Sarvam TTS response contained no audio "
                f"(keys: {sorted(data)})")
        return base64.b64decode(audios[0])

    def list_voices(self) -> list[str]:
        return [name for name, _ in VOICES.values()]
