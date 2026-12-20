"""Local background-music provider — optional royalty-free BGM.

Mixes one local audio track from ``assets/music/`` underneath the
voiceover with FFmpeg:

- the track is looped (``-stream_loop -1``) and trimmed to the exact
  voiceover length, so a short loop never cuts the voiceover short
  and a long track never extends it;
- it is mixed at ``-28 dB`` (``volume=-28dB``), well underneath the
  voice, via ``amix``;
- it fades out cleanly over the last ``1.5 s`` (``afade=t=out``).

The provider is opt-in: ``music: none`` in ``config/providers.yaml``
(the default) selects ``NoMusic`` and the voiceover is untouched.
Set ``music: local_bgm`` and put a royalty-free MP3/WAV in
``assets/music/`` (or name it with ``music_track:`` in
``config/providers.yaml``) to enable it. No track is shipped with
the repo — the user supplies their own licensed track, so there is
no rights question in the release itself.

``mix_with_voiceover`` writes the mixed audio in place by default
(through a temp file + ``os.replace``, so a failed mix never leaves
a partial voiceover); pass ``out`` to write elsewhere instead.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from .base import MusicProvider
from scripts import media_bins

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MUSIC_DIR = ROOT / "assets" / "music"
DEFAULT_LEVEL_DB = -28.0
DEFAULT_FADE_OUT_S = 1.5
TRACK_EXTENSIONS = (".mp3", ".wav")


def probe_duration(path: str | Path) -> float:
    """Duration in seconds, via ffprobe (same shape as assemble.py)."""
    proc = subprocess.run(
        [media_bins.ffprobe(), "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {proc.stderr}")
    return float(proc.stdout.strip())


def mix_bgm(voiceover: str | Path, track: str | Path,
            out: str | Path | None = None,
            level_db: float = DEFAULT_LEVEL_DB,
            fade_out_s: float = DEFAULT_FADE_OUT_S) -> Path:
    """Mix `track` underneath `voiceover` at `level_db`, fading out
    over the last `fade_out_s` seconds. Returns the mixed file's path.

    The track is looped and trimmed to the voiceover's exact duration,
    so the mixed file has the same length as the voiceover. When
    `out` is None the voiceover is replaced atomically.
    """
    voiceover, track = Path(voiceover), Path(track)
    if not voiceover.is_file():
        raise FileNotFoundError(f"voiceover not found: {voiceover}")
    if not track.is_file():
        raise FileNotFoundError(f"background music track not found: {track}")
    duration = probe_duration(voiceover)
    if duration <= 0:
        raise ValueError(f"voiceover has no duration: {voiceover}")
    fade_start = max(0.0, duration - fade_out_s)
    filter_complex = (
        f"[1:a]volume={level_db}dB,"
        f"afade=t=out:st={fade_start:.3f}:d={fade_out_s:.3f}[bgm];"
        "[0:a][bgm]amix=inputs=2:duration=first:dropout_transition=0[aout]"
    )
    replace_in_place = out is None
    if replace_in_place:
        tmp = tempfile.NamedTemporaryFile(
            suffix=".mp3", dir=str(voiceover.parent), delete=False)
        out_path = Path(tmp.name)
        tmp.close()
    else:
        out_path = Path(out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            [media_bins.ffmpeg(), "-y", "-v", "error",
             "-i", str(voiceover),
             "-stream_loop", "-1", "-i", str(track),
             "-filter_complex", filter_complex,
             "-map", "[aout]",
             "-t", f"{duration:.3f}",
             "-c:a", "libmp3lame", str(out_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
    except BaseException:
        if replace_in_place:
            out_path.unlink(missing_ok=True)
        raise
    if proc.returncode != 0:
        if replace_in_place:
            out_path.unlink(missing_ok=True)
        raise RuntimeError(
            f"ffmpeg BGM mix failed (exit {proc.returncode}): "
            f"{proc.stderr[-2000:]}")
    if not out_path.is_file() or out_path.stat().st_size == 0:
        if replace_in_place:
            out_path.unlink(missing_ok=True)
        raise RuntimeError(f"BGM mix produced no audio at {out_path}")
    if replace_in_place:
        os.replace(out_path, voiceover)
        return voiceover
    return out_path


class LocalBGM(MusicProvider):
    """Background music from a local track in ``assets/music/``."""

    def __init__(self, track: str | Path | None = None,
                 music_dir: str | Path | None = None,
                 level_db: float = DEFAULT_LEVEL_DB,
                 fade_out_s: float = DEFAULT_FADE_OUT_S):
        self.music_dir = (Path(music_dir) if music_dir
                          else Path(os.environ.get("MUSIC_DIR", "")
                                    or DEFAULT_MUSIC_DIR))
        env_track = os.environ.get("MUSIC_TRACK")
        self._track = track or env_track
        self.level_db = float(level_db)
        self.fade_out_s = float(fade_out_s)

    def get_track(self, mood: str | None = None) -> Path | None:
        """The configured track, else the first .mp3/.wav in
        ``assets/music/``, else None (no track = no music)."""
        if self._track:
            candidate = Path(self._track)
            if not candidate.is_absolute():
                candidate = self.music_dir / candidate
            if candidate.is_file():
                return candidate
            raise FileNotFoundError(
                f"music_track not found: {self._track} "
                f"(looked in {self.music_dir})")
        if self.music_dir.is_dir():
            found = sorted(
                p for p in self.music_dir.iterdir()
                if p.is_file() and p.suffix.lower() in TRACK_EXTENSIONS)
            if found:
                return found[0]
        return None

    def mix_with_voiceover(self, voiceover: str | Path,
                           out: str | Path | None = None,
                           level_db: float | None = None,
                           fade_out_s: float | None = None) -> Path:
        """Mix the track underneath `voiceover`; returns the mixed
        path. No track configured means the voiceover is returned
        unchanged (same behaviour as ``music: none``)."""
        track = self.get_track()
        if track is None:
            return Path(voiceover)
        return mix_bgm(voiceover, track, out=out,
                       level_db=self.level_db if level_db is None else level_db,
                       fade_out_s=self.fade_out_s if fade_out_s is None else fade_out_s)
