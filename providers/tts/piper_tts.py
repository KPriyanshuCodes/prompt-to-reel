"""Piper TTS provider (local, free, no API key).

Uses piper-tts. The voice model lives in assets/voices/ (downloaded once with
`python -m piper.download_voices en_US-lessac-medium --data-dir assets/voices`).
Synthesis is sentence by sentence so a long script does not fail as one
giant utterance, and so pauses land on sentence boundaries.
"""
from __future__ import annotations

import re
import wave
from pathlib import Path


from .base import TTSProvider
from .pronunciation import apply_pronunciation, load_pronunciation

DEFAULT_VOICE = "en_US-lessac-medium"
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")


def split_sentences(text: str) -> list[str]:
    parts = [p.strip() for p in SENTENCE_RE.split(text.strip()) if p.strip()]
    return parts or ([text.strip()] if text.strip() else [])


class PiperTTS(TTSProvider):
    def __init__(self, model_path: str | Path | None = None,
                 voices_dir: str | Path | None = None,
                 pronunciation_path: str | Path | None = None):
        self.voices_dir = Path(voices_dir) if voices_dir else Path(__file__).resolve().parents[2] / "assets" / "voices"
        # Pronunciation respellings apply to Piper too, so the spoken
        # text is the same whichever provider is active.
        self._pronunciation = load_pronunciation(pronunciation_path)
        if model_path:
            self.model_path = Path(model_path)
        else:
            candidates = sorted(self.voices_dir.glob("*.onnx"))
            if not candidates:
                raise FileNotFoundError(
                    "No Piper voice model found in %s. Download one with: "
                    "python -m piper.download_voices en_US-lessac-medium "
                    "--data-dir assets/voices" % self.voices_dir)
            self.model_path = candidates[0]
        try:
            from piper import PiperVoice
        except ImportError as exc:
            raise RuntimeError(
                "piper-tts is not installed (optional fallback only). "
                "Install it with: pip install piper-tts, or use the "
                "default Sarvam / free Kokoro voices instead.") from exc
        self.voice = PiperVoice.load(str(self.model_path))

    def synthesize(self, text: str, output_path: str | Path) -> Path:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        # Pronunciation respellings are TTS-input only (subtitles and
        # scripts are never changed) — applied before sentence splitting.
        text = apply_pronunciation(text, self._pronunciation)
        chunks: list[bytes] = []
        sample_rate = None
        sample_width = None
        channels = None
        for sentence in split_sentences(text):
            for chunk in self.voice.synthesize(sentence):
                sample_rate = chunk.sample_rate
                sample_width = chunk.sample_width
                channels = chunk.sample_channels
                chunks.append(chunk.audio_int16_bytes)
        with wave.open(str(output_path), "wb") as wav:
            wav.setnchannels(channels or 1)
            wav.setsampwidth(sample_width or 2)
            wav.setframerate(sample_rate or 22050)
            wav.writeframes(b"".join(chunks))
        return output_path

    def list_voices(self) -> list[str]:
        return [p.stem for p in sorted(self.voices_dir.glob("*.onnx"))] or [DEFAULT_VOICE]
