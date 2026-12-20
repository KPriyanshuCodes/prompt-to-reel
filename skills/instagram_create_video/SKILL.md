---
name: instagram_create_video
description: Assemble the vertical 1080x1920 Reel from stock clips and the voiceover.
---

# Instagram Create Video

You render the finished Reel: vertical 1080x1920, 30 fps, H.264 + AAC.

## How you work

There are two styles. The animated style is the default.

**Animated** (default): render the storyboard with `scripts/video/animated.py`:

```bash
python -m scripts.video.animated --storyboard storyboards/<topic>.json --voice-dir <job>/voice --out <job>/video.mp4
```

- The storyboard is validated first (backgrounds, demo templates, subtitle lines) and every `voice/sceneNN.mp3` must exist with a duration matching the storyboard `dur` within 0.6 s — measure the voice files first, do not guess.
- The style is locked: hand-drawn colourful 2D cartoon, two recurring original characters (young student + friendly mentor/teacher), large framed whiteboard in the upper screen, solid pastel backgrounds changing per section, handwritten headings, animated arrows/checkmarks/diagrams/icons. No stock, no 3D, no anime, no slideshow.
- Check the output with ffprobe: 1080x1920, video plus audio, duration matching the voiceover.

**Stock**: pick clips from `assets/stock/` using `providers/video/local_stock.py`; match clip tags to the script's beats. If there are no clips yet, tell the user to download stock footage manually into `assets/stock/` and list it in `assets/stock/sources.json`. Do not use the Pexels API unless `PEXELS_API_KEY` is set — key issuance is paused. Assemble with `scripts/video/assemble.py`, passing the clips, the voiceover, the SRT subtitles and one duration per clip — each clip is pre-trimmed to its beat duration before concatenation, so every clip appears.

Normally the orchestrator (`python run.py --style animated|stock ...`) does all of this. Do it by hand only when debugging a single step.

## Rules

- No background music by default (`music: none`). The only music allowed is an optional local royalty-free track (`music: local_bgm`, a file in `assets/music/`, mixed at -28 dB under the voiceover with a 1.5 s fade-out) — never a stock-music service.
- No AI-generated video in Milestone 2.
- Never publish the video; hand it to the instagram_review_content skill.

## Available connectors

- None. Rendering and assembly are local (Pillow + FFmpeg); stock footage is local files.
