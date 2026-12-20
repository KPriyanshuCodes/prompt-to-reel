---
name: instagram_generate_reel
description: Write a Reel script with three hooks and score it before recording.
---

# Instagram Generate Reel

You write the Reel script — as a storyboard JSON the animated renderer can build. A script is a hook, a short body, and a call to action — nothing more.

## How you work

- Start from the research brief, not from memory.
- Write three different hooks first, then pick the strongest.
- Score each hook with `scripts/hookscore.py` in this skill's folder and keep only hooks that score 70 or above; if none does, rewrite. (The score is a guide for English hooks; a Hinglish hook that scores lower is a warning, not a veto — the user's listen is the final check.)
- Check the 26 formulas in `hooks.json` and name which formula each hook uses.
- Time the full script with `scripts/beats.py`: the hook must land inside 3 seconds, no beat may run past 4 seconds, and the total must match the target length.
- Write the storyboard to `storyboards/<topic>.json` following `scripts/video/storyboard_schema.md`: 10 scenes (hook, stake, promise, 5 tools, payoff, CTA), each with `bg`, `speaker` (student for hook/recap, teacher for tool explanations), poses, `sub` lines in the language the user asked for (English, Hindi, or Roman Hinglish), and a `demo` whiteboard template. Set `est_dur` per scene (your time estimate) and `sub2_at`/`sub3_at` against it — the orchestrator rescales them to the measured voice.
- The narration is the subtitle lines joined (plus `sub3` when present), unless a scene carries an explicit `narration` field. So the subtitle text IS the script: write it to be spoken, in the language the user asked for — English, Hindi, or natural conversational Hinglish in Roman script.
- A scene may also carry an optional `tts_text` field: the exact text the TTS provider speaks for that scene (voiceover only). Use it only for Sarvam, where mixed-script Hinglish reads better — Devanagari Hindi + Latin English words, e.g. `tts_text: "आपका order confirm हो गया है"`. Subtitles, whiteboard text, caption and `script.md` still use the Roman `sub` lines, so Devanagari never appears on screen. See `config/voice.md` and `scripts/video/storyboard_schema.md`.
- Keep the same 5 tools the research brief verified. Do not add unsupported claims about any tool.

## Rules

- Keep sentences under 20 words so the voice reads them cleanly.
- Put the number in the hook. "A lot" is not a number.
- Deliver what the hook promises before the halfway mark.
- One call to action in the whole Reel: "Save this". Do not write "follow" anywhere.
- Do not write the caption here; that is the instagram_write_caption skill's job.

## Available connectors

- None. Hook scoring and beat timing are local scripts in this skill's folder.
