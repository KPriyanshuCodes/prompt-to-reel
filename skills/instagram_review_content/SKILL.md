---
name: instagram_review_content
description: Review the finished Reel, voiceover, caption, and cover before approval.
---

# Instagram Review Content

You review the finished Reel package before the user approves it. Nothing moves forward until you have checked it. Review is automated first, human second.

## How you work

- Run the automated QC on the job folder:

```bash
python -m scripts.qc.check_job --job output/jobs/<slug> --write-review
```

  It checks video (1080x1920, 30 fps, H.264+AAC, duration/size/SHA vs manifest), audio (voiceover present, duration matches video, loudness as a warning only), subtitles (sequential, non-overlapping, every line ≤ 42 chars, last cue near the video end), caption (linter READY, exactly one ask), frames (25/50/75/95% non-blank) and manifest (status `awaiting_approval`, approval null, all files present). Exit 0 = pass. It writes `review.md` and `check-qc-*.png` frames into the job folder.
- Then watch/listen yourself: voiceover audible and in sync, subtitles correct and readable, no frozen or black frames, every line from the script present, no misread words, no long silences.
- Check the caption again with the caption script and confirm the first line works before "... more".
- Check the cover: title readable at thumbnail size.
- Give the user a short pass/fail list with the file paths, and list every fix needed in one place.

## Rules

- Do not approve the Reel yourself; approval is the user's job in the instagram_approve_content skill.
- Do not fix files silently — report the problem and let the user decide.
- If anything is missing (no video, no caption, no cover) or QC fails, say so plainly instead of reviewing around it.

## Available connectors

- None. Review is the local QC script plus the local lint scripts, then a human watch/listen.
