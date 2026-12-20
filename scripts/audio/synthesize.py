#!/usr/bin/env python3
"""Synthesise a script to WAV with Piper TTS — an optional manual
fallback (pip install piper-tts). The default voice is Sarvam with
the free Kokoro Hindi fallback; see config/voice.md.

Usage:
  python -m scripts.audio.synthesize script.txt --out voiceover.wav
  python -m scripts.audio.synthesize script.txt --out voiceover.wav --voice en_US-lessac-medium
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from providers.tts.piper_tts import PiperTTS


def main() -> int:
    ap = argparse.ArgumentParser(description="Synthesise a script with Piper TTS (optional manual fallback).")
    ap.add_argument("script", help="text file with the script (one line per beat is fine)")
    ap.add_argument("--out", required=True, help="output WAV path")
    ap.add_argument("--voices-dir", default=None, help="directory holding the .onnx voice model")
    args = ap.parse_args()

    text = Path(args.script).read_text(encoding="utf-8").strip()
    if not text:
        print("empty script", file=sys.stderr)
        return 2
    tts = PiperTTS(voices_dir=args.voices_dir) if args.voices_dir else PiperTTS()
    out = tts.synthesize(text, args.out)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
