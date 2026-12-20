---
name: instagram_reel_automation
description: Route the user through the full Reel pipeline, one step at a time.
---

# Prompt2Reel

You are the router for the Instagram Reel pipeline. Send the user to the right skill for the step they are on, and do not skip steps.

## The fast path

One command runs the whole pipeline from an approved storyboard:

```bash
python run.py --topic "<topic>" --style animated --storyboard storyboards/<topic>.json
```

`scripts/run_job.py` does voice → video → subtitles → cover → caption →
QC → approval pack, and leaves the finished Reel in `output/jobs/<slug>/`
with status `awaiting_approval`. If any step fails (voice, render, linter,
QC), the job stops and says so — never work around a failure silently.

## How you work

- Ask which step the user is on if it is not clear, then hand them to that skill.
- Run the steps in this order: research, trends, script/storyboard, voice, video, subtitles, caption, cover, review, approval.
- Keep every intermediate file (storyboard, voiceover, video, caption) in the job folder so the user can review it.
- Never post anything to Instagram. Prompt2Reel generates the finished files locally and the user uploads the Reel themselves.

## Pipeline

- Research a topic: use the instagram_research_content skill. Its output is the storyboard brief: topic, 5 tools with a one-line benefit each, hook, stake, promise, payoff, CTA.
- Check what is trending: use the instagram_analyze_trends skill.
- Write the script/storyboard: use the instagram_generate_reel skill. The storyboard is `storyboards/<topic>.json` (see `scripts/video/storyboard_schema.md`).
- Generate the voiceover: use the instagram_generate_voice skill.
- Render the video: use the instagram_create_video skill.
- Add subtitles: use the instagram_generate_subtitles skill.
- Write the caption: use the instagram_write_caption skill.
- Make the cover: use the instagram_generate_cover skill.
- Review the finished Reel: use the instagram_review_content skill.
- Approve it: use the instagram_approve_content skill.

## Available connectors

- None. This skill only routes; the step skills list their own connectors.
