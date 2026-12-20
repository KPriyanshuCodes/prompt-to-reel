"""Muse TTS provider — Hinglish narration via the host TTS CLI.

Wraps ``/opt/hatch/bin/tts`` as a subprocess (see
``/opt/muse/skills/spoken-audio/references/speech.md``). The two voices were
chosen and verified by ASR + Priyanshu's listen in the m2 pilot
(``output/jobs/m2-animated-ai-tools/pilot/pronunciation/PRONUNCIATION_GUIDE.md``):

- student — "Plucky Trombone", male, young adult, Indian.
- teacher — "Attentive Key", male, Indian, calm/friendly.

Speed is always 100, language ``en`` (the narration is Roman Hinglish, which
the voices read in Indian English).

Portability note: the CLI is a host tool, not a pip package. On a machine
without it this provider fails loudly (``FileNotFoundError``) — it never
silently falls back to a different voice. Piper (``providers/tts/piper_tts.py``)
remains the fallback provider; switch back with ``tts: piper`` in
``config/providers.yaml``.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .base import TTSProvider
# The pronunciation implementation lives in providers/tts/pronunciation.py
# (shared by every TTS provider); these names are re-exported here so
# existing imports (``from providers.tts.muse_tts import
# apply_pronunciation``) keep working.
from .pronunciation import apply_pronunciation, load_pronunciation
from scripts import media_bins

__all__ = ["MuseTTS", "VOICES", "apply_pronunciation", "load_pronunciation"]

DEFAULT_CLI = "/opt/hatch/bin/tts"
DEFAULT_SPEED = 100
DEFAULT_LANGUAGE = "en"
# The CLI writes MP3. Anything this small is a truncated/failed render, not audio.
MIN_OUTPUT_BYTES = 1024

VOICES: dict[str, tuple[str, str]] = {
    # role -> (display name, CLI voice id)
    "student": ("Plucky Trombone", "avocado_v2:vd2_r82_rep5k_0710_v068_28k_g5k"),
    "teacher": ("Attentive Key", "avocado_v2:vd2_r82_rep5k_0736_v068_28k_g5k"),
}


class MuseTTS(TTSProvider):
    """Synthesise Hinglish narration with the host Muse TTS CLI."""

    def __init__(self, voice: str = "student",
                 cli: str | Path | None = None,
                 pronunciation_path: str | Path | None = None):
        if voice in VOICES:
            self.voice_name, self.voice_id = VOICES[voice]
            self.role = voice
        else:
            # A raw voice id (e.g. a saved designed voice). Used as-is.
            self.voice_name = voice
            self.voice_id = voice
            self.role = None
        self.cli = str(cli) if cli else os.environ.get("MUSE_TTS_CLI", DEFAULT_CLI)
        self._pronunciation = load_pronunciation(pronunciation_path)

    def _resolve_cli(self) -> str:
        """Return the CLI path, or raise loudly if it is not usable."""
        if os.path.sep in self.cli or (os.path.altsep and os.path.altsep in self.cli):
            if not Path(self.cli).is_file():
                raise FileNotFoundError(
                    "Muse TTS CLI not found at %s. Set MUSE_TTS_CLI to the "
                    "path of the `tts` binary, or switch back to Piper "
                    "(`tts: piper` in config/providers.yaml)." % self.cli)
            return self.cli
        resolved = shutil.which(self.cli)
        if resolved is None:
            raise FileNotFoundError(
                "Muse TTS CLI %r not found on PATH. Set MUSE_TTS_CLI to the "
                "path of the `tts` binary, or switch back to Piper "
                "(`tts: piper` in config/providers.yaml)." % self.cli)
        return resolved

    def synthesize(self, text: str, output_path: str | Path) -> Path:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        cli = self._resolve_cli()

        spoken = apply_pronunciation(text, self._pronunciation)
        if not spoken.strip():
            raise ValueError("Cannot synthesise empty text.")

        # The CLI always writes MP3. For a .wav target, render to a temp MP3
        # first and convert with ffmpeg; for .mp3 write straight to the target.
        want_wav = output_path.suffix.lower() == ".wav"
        if want_wav:
            tmp = tempfile.NamedTemporaryFile(
                suffix=".mp3", dir=str(output_path.parent), delete=False)
            mp3_path = Path(tmp.name)
            tmp.close()
        else:
            mp3_path = output_path

        try:
            result = subprocess.run(
                [cli, "speak",
                 "--voice", self.voice_id,
                 "--language", DEFAULT_LANGUAGE,
                 "--speed", str(DEFAULT_SPEED),
                 "--output", str(mp3_path),
                 "--text-stdin"],
                input=spoken.encode("utf-8"),
                capture_output=True,
                timeout=300,
            )
        except FileNotFoundError:
            raise FileNotFoundError(
                "Muse TTS CLI not found at %s. Set MUSE_TTS_CLI to the "
                "path of the `tts` binary, or switch back to Piper "
                "(`tts: piper` in config/providers.yaml)." % self.cli)

        if result.returncode != 0:
            raise RuntimeError(
                "Muse TTS failed (exit %d): %s"
                % (result.returncode, result.stderr.decode("utf-8", "replace").strip()))
        if not mp3_path.is_file() or mp3_path.stat().st_size < MIN_OUTPUT_BYTES:
            raise RuntimeError(
                "Muse TTS produced no usable audio for %r (output %s, %d bytes): "
                "the render was empty or truncated. Not falling back to another "
                "voice — fix the TTS call and retry."
                % (text[:60], mp3_path,
                   mp3_path.stat().st_size if mp3_path.is_file() else 0))

        if want_wav:
            try:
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
