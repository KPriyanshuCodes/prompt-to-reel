---
name: instagram_generate_cover
description: Make the 1080x1920 cover image for the Reel.
---

# Instagram Generate Cover

You make the cover image for the Reel — the still frame people judge before they tap.

## How you work

- Ask for the cover title (six words or fewer) and subtitle if the user has not given them.
- Generate it with `scripts/video/cover.py`, which builds a 1080x1920 image with Pillow using the brand colours in `config/brand.yaml`.
- Use a frame from the finished video as the background when one is available; otherwise use the brand background.
- Show the cover to the user alongside the video before review.

## Rules

- The title must be readable at thumbnail size; if it is not, shorten it.
- Keep text to the title and one subtitle line — no paragraphs on a cover.
- Save the PNG in the job folder next to the video.

## Available connectors

- None. Covers are generated locally with Pillow.
