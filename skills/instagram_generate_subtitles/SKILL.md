---
name: instagram_generate_subtitles
description: Build a timed SRT file from the script and voiceover for burn-in.
---

# Instagram Generate Subtitles

You build the subtitle file for the Reel — generated from measured voice durations, never hand-timed.

## How you work

- Generate with `scripts/subtitles/generate.py` from the scene timings:

```bash
python -m scripts.subtitles.generate --scenes <job>/storyboard.json --out <job>/subtitles.srt
```

- The input is the storyboard scenes with `start_s` and `voice_duration_s` (measured from the real voice files) plus the original subtitle text in the script's language (English, Hindi, or Roman Hinglish) — never the TTS respellings from `config/pronunciation.json`.
- One cue per subtitle line; a line longer than 42 characters is re-split on word boundaries. Every line in the finished SRT is ≤ 42 chars — the QC check enforces this.
- The same SRT is burned into the video (animated: the renderer draws the subtitle lines from the storyboard; stock: `scripts/video/assemble.py` burns the SRT with the subtitles filter), so the SRT and the on-screen text must agree.
- Normally the orchestrator (`python run.py ...`) does this. Do it by hand only when debugging a single job.

## Rules

- Subtitles must match the spoken words exactly; do not paraphrase.
- Keep on-screen text short: viewers read it while listening, so every extra word costs attention.
- If a line does not fit its time slot, shorten the line, not the timing.

## Available connectors

- None. Subtitles are built locally from the storyboard and voiceover.
