#!/usr/bin/env python3
"""Assemble a vertical 1080x1920 Reel from stock clips + voiceover + subtitles.

Usage:
  python -m scripts.video.assemble --clips clip1.mp4 clip2.mp4 \\
      --audio voiceover.wav --subs subtitles.srt --out reel.mp4 \\
      --durations 8.5 12.0 6.5

Each clip is pre-trimmed to its beat duration BEFORE concatenation, so every
clip appears in the finished video (previously the full clips were
concatenated and the whole video trimmed to the voiceover length, which
dropped every clip after the first few). If --durations is omitted, the
voiceover duration is distributed evenly across the clips. Clips are
scaled/cropped to fill 1080x1920 at 30 fps, and the voiceover is mixed in.
Subtitles are burned in with the subtitles filter (libass). No music in
Milestone 1.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path
from scripts import media_bins


def probe_duration(path: str) -> float:
    proc = subprocess.run(
        [media_bins.ffprobe(), "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {proc.stderr}")
    return float(proc.stdout.strip())


def probe_dimensions(path: str) -> tuple[int, int]:
    proc = subprocess.run(
        [media_bins.ffprobe(), "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height",
         "-of", "csv=p=0", path],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {proc.stderr}")
    width, height = proc.stdout.strip().split(",")
    return int(width), int(height)


def _run(cmd: list[str], what: str) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({what}):\n{proc.stderr[-2000:]}")


def _trim_clip(clip: str, duration: float, out: str) -> None:
    """Trim one clip to its beat duration, scaled/cropped to 1080x1920."""
    _run([
        media_bins.ffmpeg(), "-y", "-ss", "0", "-t", str(duration),
        "-i", clip,
        "-vf", ("scale=1080:1920:force_original_aspect_ratio=increase,"
                "crop=1080:1920,setsar=1,fps=30"),
        "-c:v", "libx264", "-preset", "medium", "-crf", "23",
        "-pix_fmt", "yuv420p", "-an", out,
    ], f"trimming {clip} to {duration}s")


def _subtitle_filter(subs: str | None) -> str:
    if not subs:
        return ""
    # Burn subtitles in; escape path for the filter argument.
    safe = str(Path(subs).resolve()).replace("\\", "/").replace(":", "\\:")
    # FontSize is in libass points, scaled by video height / PlayResY
    # (1920/384 = 5x for a 1080x1920 video), so FontSize 9 renders at
    # ~45 px — the size the M1 Reel used. FontSize 28 rendered ~140 px
    # and wrapped every line across half the screen (verified 2026-11-17).
    # MarginV is in the same scaled units: 10 puts a one-line cue at
    # rows ~1800-1850, like the M1 Reel; 90 put it mid-frame (row 1270).
    return (f"[0:v]subtitles='{safe}':force_style="
            "'FontSize=9,PrimaryColour=&HFFFFFF&,OutlineColour=&H000000&,"
            "BorderStyle=1,Outline=2,Alignment=2,MarginV=10'[vout]")


def assemble(clips: list[str], audio: str, subs: str | None, out: str,
             durations: list[float] | None = None) -> Path:
    """Assemble clips + voiceover (+ optional burned-in subtitles) into out.

    Each clip is pre-trimmed to its beat duration before concatenation.
    If durations is None, the voiceover duration is split evenly across
    the clips. durations, when given, must have one positive entry per clip.
    """
    if not clips:
        raise ValueError("at least one clip is required")
    for c in clips:
        if not Path(c).exists():
            raise FileNotFoundError(c)
    if not Path(audio).exists():
        raise FileNotFoundError(audio)
    if durations is not None:
        if len(durations) != len(clips):
            raise ValueError(
                f"expected {len(clips)} durations, got {len(durations)}")
        if any(d <= 0 for d in durations):
            raise ValueError("durations must be positive")
    else:
        audio_duration = probe_duration(audio)
        durations = [audio_duration / len(clips)] * len(clips)

    with tempfile.TemporaryDirectory(prefix="assemble-") as tmpdir:
        tmp = Path(tmpdir)
        # Pre-trim every clip to its beat duration.
        trimmed: list[Path] = []
        for i, (clip, dur) in enumerate(zip(clips, durations)):
            seg = tmp / f"seg{i:02d}.mp4"
            _trim_clip(clip, dur, str(seg))
            trimmed.append(seg)
        # Concat the trimmed segments (identical codec/params throughout).
        concat_list = tmp / "concat.txt"
        concat_list.write_text(
            "".join(f"file '{Path(p).as_posix()}'\n" for p in trimmed), encoding="utf-8")

        sub_filter = _subtitle_filter(subs)
        cmd = [media_bins.ffmpeg(), "-y",
               "-f", "concat", "-safe", "0", "-i", str(concat_list),
               "-i", audio]
        if sub_filter:
            cmd += ["-filter_complex", sub_filter,
                    "-map", "[vout]", "-map", "1:a"]
        else:
            cmd += ["-map", "0:v", "-map", "1:a"]
        cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "23",
                "-c:a", "aac", "-b:a", "128k",
                "-shortest",
                "-movflags", "+faststart", out]
        _run(cmd, "assembling final video")
    return Path(out)


def main() -> int:
    ap = argparse.ArgumentParser(description="Assemble a 1080x1920 Reel.")
    ap.add_argument("--clips", nargs="+", required=True)
    ap.add_argument("--audio", required=True)
    ap.add_argument("--subs", default=None, help="SRT file to burn in")
    ap.add_argument("--out", required=True)
    ap.add_argument("--durations", nargs="*", type=float, default=None,
                    help="Beat duration in seconds, one per clip; "
                         "defaults to the audio duration split evenly")
    args = ap.parse_args()
    try:
        out = assemble(args.clips, args.audio, args.subs, args.out,
                       args.durations)
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
