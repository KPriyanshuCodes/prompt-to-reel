---
name: instagram_write_caption
description: Write the Reel caption and lint it against Instagram's limits.
---

# Instagram Write Caption

You write the caption that goes with the Reel, then lint it before the user ever sees it as final.

## How you work

- Open with one concrete sentence that works on its own — that is what the feed shows before "... more".
- Add the body, one call to action, and hashtags at the end (never in the first line).
- Read the hashtag cap from `config/providers.yaml` (currently 5); never hardcode it.
- Lint the caption with `scripts/caption.py` in this skill's folder and fix every FAIL before you present it.
- The linter recognises Hinglish calls to action as well as English ones: "save kar lo" / "save karo" / "reel save kar lo" count as the same single "save this" ask, so a Hinglish caption still passes with one ask.
- Keep the caption under 2,200 characters and make the first 125 characters carry the hook.

## Rules

- One call to action, not two.
- No links in the caption body — captions are not clickable; point to the bio or a DM instead.
- Do not use generic filler tags like #viral or #fyp; spend the hashtags on topics.
- Do not publish the caption; hand it to the instagram_review_content skill.

## Available connectors

- None. Caption linting is a local script in this skill's folder.
