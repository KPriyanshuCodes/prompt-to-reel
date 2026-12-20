"""Stock video renderer as a VideoRenderer provider (M7, WS-A).

Adapter only: reuses the existing stock assembly (scripts/video/
assemble.py + a VideoSource from the video registry). Voice files
in `voice_dir` are joined (no pauses — the stock video's total
length is the sum of the scene durations, matching run_job's stock
path) into the job's voiceover, clips come from the configured
video source, and subtitles are burned in by assemble.py.
The `style` argument is accepted for interface compatibility and
ignored — stock footage has no animated style.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from providers.registry import get_provider

from .base import VideoRenderer
from scripts import media_bins


class StockRenderer(VideoRenderer):
    def __init__(self, video_source: str = "local_stock"):
        self.video_source = video_source

    def name(self) -> str:
        return "stock"

    def render(self, storyboard_path: str | Path, voice_dir: str | Path,
               out_path: str | Path, style: str | None = None,
               frames_dir: str | Path | None = None) -> Path:
        # Stock renderer assembles clips with FFmpeg; it stages no
        # per-frame images, so frames_dir is accepted and ignored.
        from scripts.video import assemble as assemble_mod
        from scripts.video.animated import probe_duration

        storyboard_path, voice_dir, out_path = (Path(storyboard_path),
                                                Path(voice_dir), Path(out_path))
        storyboard = json.loads(storyboard_path.read_text(encoding="utf-8"))
        scenes = storyboard["scenes"]
        durations = []
        voice_files = []
        for sc in scenes:
            vf = voice_dir / f"scene{sc['n']:02d}.mp3"
            if not vf.exists():
                raise FileNotFoundError(f"missing voice file: {vf}")
            durations.append(probe_duration(vf))
            voice_files.append(vf)
        job_dir = out_path.parent
        voiceover = job_dir / "voiceover-full.mp3"
        lst = job_dir / "_audio_list.txt"
        with open(lst, "w", encoding="utf-8") as fh:
            for vf in voice_files:
                fh.write(f"file '{vf.as_posix()}'\n")
        try:
            subprocess.run([media_bins.ffmpeg(), "-y", "-v", "error", "-f", "concat",
                            "-safe", "0", "-i", str(lst), "-c:a", "libmp3lame",
                            str(voiceover)], check=True)
        finally:
            lst.unlink(missing_ok=True)
        source = get_provider("video", self.video_source)
        clips = source.get_clips(storyboard.get("topic", ""), len(scenes))
        if not clips:
            raise RuntimeError("no stock clips available in assets/stock/")
        while len(clips) < len(scenes):
            clips.extend(clips)
        clips = clips[:len(scenes)]
        subs = job_dir / "subtitles.srt"
        assemble_mod.assemble([str(c) for c in clips], str(voiceover),
                              str(subs) if subs.exists() else None,
                              str(out_path), durations=durations)
        return out_path
