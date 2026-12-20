---
name: instagram_publish_reel
description: Hand a finished, QC-passed Reel to the user for review and manual upload to Instagram.
---

# Instagram Publish Reel

Prompt2Reel generates the finished Reel on the user's machine. It
does not post to Instagram: the user reviews the exact files and
uploads the Reel themselves.

## How you work

1. Confirm the job passed QC 6/6 for the exact video being handed
   over (`scripts/qc/check_job.py`). A failed mandatory QC check
   means the Reel is not finished: fix it and re-run QC instead of
   handing it over.
2. Present the exact final video, caption, cover, and file paths
   (in `output/jobs/<slug>/`) for the user's review, including the
   video's SHA-256 so the review is tied to that exact version.
3. Wait for the user's explicit approval of that exact version.
   Any change to the video, caption, or cover after approval means
   the new version needs a fresh review.
4. Once approved, tell the user the files are ready to upload:
   `video.mp4`, `cover.png`, and `caption.txt` (paste the caption
   when posting). The user uploads the Reel to Instagram themselves.

## Rules

- Never claim a Reel was posted, and never fabricate a media ID,
  permalink, or posting result. Posting happens in the user's own
  Instagram app, outside this skill.
- Never ask for the user's Instagram password or any secret.
- Do not work around a failed QC check.
