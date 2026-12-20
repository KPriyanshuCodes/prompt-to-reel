# Prompt2Reel

Run one Reel end to end with the orchestrator:

```bash
python run.py --topic "5 AI tools for writing better essays" --style animated
python run.py --topic "5 AI tools for writing better essays" --style stock
```

No `--storyboard` needed: the template AI provider generates one from
the topic (a hand-written storyboard can be passed with
`--storyboard storyboard.json`).

The orchestrator (`scripts/run_job.py`) runs research/script → voice →
video → subtitles → cover → caption → QC → approval pack, and leaves the
finished Reel in `output/jobs/<slug>/` with `manifest.json` status
`awaiting_approval`. The user reviews and approves the exact video
and caption, then uploads the Reel to Instagram themselves. Scripts, voiceover, and subtitles can be
in English, Hindi, or Hinglish — follow the language the user asks for.

- The storyboard (`output/jobs/<slug>/storyboard.json`) is the research/script output:
  10 scenes for the animated style (hook, stake, promise, 5 tools, payoff,
  CTA), each with background, speaker, poses, subtitle lines and a whiteboard
  demo template. Narration is the subtitle lines joined, unless a scene
  carries an explicit `narration` field. See
  `scripts/video/storyboard_schema.md`.
- Voice: Sarvam by default (`tts: sarvam` in `config/providers.yaml`,
  key `SARVAM_API_KEY`) — Sunny (student) + Simran (teacher) personas.
  With no key, generation falls back automatically to free offline
  Kokoro Hindi voices (`tts: kokoro`, hm_omega + hf_alpha), so a fresh
  user still generates at zero cost. Muse TTS Hinglish — Plucky Trombone (student) +
  Attentive Key (teacher) — is the alternative on the Muse host
  (`tts: muse_hinglish`); Piper is the fallback (`tts: piper`).
  Pronunciation fixes in `config/pronunciation.json` apply to all
  providers.
- Video: animated renderer `scripts/video/animated.py` (hand-drawn 2D
  whiteboard style, original characters) or stock assembly
  `scripts/video/assemble.py` (pre-trims each clip to its beat duration).
- Subtitles: `scripts/subtitles/generate.py` from measured voice durations;
  every line ≤ 42 chars. Caption linted by
  `skills/instagram_write_caption/scripts/caption.py` — must be READY
  with exactly one ask ("Save this").
- QC: `python -m scripts.qc.check_job --job output/jobs/<slug> --write-review`
  must pass (exit 0) or the job fails.

The step skills live in `skills/` and are installed to
`~/workspace/custom-skills/` (see README). Start with
`skills/instagram_reel_automation/` — it routes you to the skill for
each step. Human review of the exact files is mandatory before the
user uploads; see `skills/instagram_approve_content/` and
`skills/instagram_publish_reel/`.

For setup and how to run, see `README.md`.
