#!/usr/bin/env python3
"""Check the loudness of a WAV with FFmpeg (loudnorm + volumedetect).

Usage:
  python -m scripts.audio.loudness voiceover.wav
Prints mean volume, max volume, and the loudnorm measured values.
Exits non-zero if FFmpeg cannot read the file.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from scripts import media_bins


def run_ffmpeg(args: list[str]) -> str:
    proc = subprocess.run([media_bins.ffmpeg(), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.stderr + proc.stdout


def volumedetect(path: str) -> dict:
    out = run_ffmpeg(["-i", path, "-af", "volumedetect", "-vn", "-sn", "-dn", "-f", "null", "-"])
    mean = re.search(r"mean_volume:\s*([-\d.]+) dB", out)
    maximum = re.search(r"max_volume:\s*([-\d.]+) dB", out)
    if not mean:
        raise RuntimeError(f"volumedetect failed for {path}:\n{out[-1000:]}")
    return {"mean_volume_db": float(mean.group(1)),
            "max_volume_db": float(maximum.group(1)) if maximum else None}


def loudnorm(path: str) -> dict:
    out = run_ffmpeg(["-i", path, "-af", "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json",
                      "-vn", "-sn", "-dn", "-f", "null", "-"])
    import json
    m = re.search(r"\{[^}]*\"input_i\"[^}]*\}", out, re.DOTALL)
    if not m:
        raise RuntimeError(f"loudnorm failed for {path}:\n{out[-1000:]}")
    return json.loads(m.group(0))


def main() -> int:
    ap = argparse.ArgumentParser(description="Check WAV loudness with FFmpeg.")
    ap.add_argument("audio", help="WAV file to check")
    args = ap.parse_args()
    try:
        vd = volumedetect(args.audio)
        ln = loudnorm(args.audio)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"mean volume: {vd['mean_volume_db']} dB, max volume: {vd['max_volume_db']} dB")
    print("loudnorm measured: " + ", ".join(
        f"{k}={v}" for k, v in ln.items() if k.startswith("input_") or k.startswith("target_")))
    if vd["mean_volume_db"] < -30:
        print("WARNING: very quiet — check the voiceover level before assembling.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
