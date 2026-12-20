# Prompt2Reel

*Turn a text prompt into a 1080x1920 animated Reel on your own machine, in English, Hindi, or Hinglish.*

Prompt2Reel is an Antigravity skill. You give it a topic, it writes the
script in the language you ask for (English, Hindi, or Hinglish),
animates the scenes, records the voiceover, burns in the subtitles, and hands you a finished `video.mp4`, a cover image, and a
caption with hashtags. Every Reel passes 6 automated quality checks
before it is called done. It runs locally and works with zero API keys.
It is not an Instagram auto-posting bot; you review and upload the Reel
yourself.

[Demo](#demo) · [Quick start](#quick-start) · [Choose your setup](#choose-your-setup) · [Styles & output](#styles--output) · [Troubleshooting](#troubleshooting) · [FAQ](#faq)

## Demo

[![Prompt2Reel demo](assets/demo.gif)](assets/demo.mp4)

> "Create an animated Reel about: Chatbot vs AI Agent - 2026 mein asli difference kya hai?"

One prompt in Antigravity produced the whiteboard Reel above: script,
animation, voiceover, subtitles, cover, and caption, checked 6/6.
The opening seconds are a short visual hook; click the preview to
watch the full demo video.

![Python 3.12](https://img.shields.io/badge/Python-3.12-blue)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)
![License](https://img.shields.io/badge/License-MIT-green)

## Quick start

Five steps, about 10 minutes the first time. Python, FFmpeg, and the
voice model install automatically. You do not need an API key.

**Step 1. Download the repo.**

If you have git, run this in a terminal:

```
git clone https://github.com/KPriyanshuCodes/prompt-to-reel.git
```

No git? On this GitHub page, click the green **Code** button, then
**Download ZIP**, and unzip it somewhere simple, for example
`C:\Users\<your-name>\prompt-to-reel` on Windows.

**Success:** you have a `prompt-to-reel` folder with `README.md`,
`scripts`, and `skills` inside.

**Step 2. Open the folder in Antigravity and run setup.**

Open the `prompt-to-reel` folder in Antigravity, open its built-in
terminal, and run the command for your system:

Windows:

```
powershell -ExecutionPolicy Bypass -File scripts/bootstrap.ps1
```

macOS / Linux:

```
bash scripts/bootstrap.sh
```

The first run downloads a few hundred MB, so give it a few minutes.

**Success:** the last line says
`Ready - open a new Antigravity chat to start`.

**Step 3. Check that everything installed.**

In the same terminal, run:

Windows: `.venv\Scripts\python.exe scripts\doctor.py`

macOS / Linux: `.venv/bin/python scripts/doctor.py`

**Success:** the summary ends with `0 failed`. Warnings are normal and can be ignored.

**Step 4. Start a new Antigravity chat.**

Skills load when a chat starts, so open a brand-new chat and ask:
"Which skills are loaded?"

**Success:** `instagram_reel_automation` is in the list.

**Step 5. Make your first Reel.**

Paste this prompt into the chat:

> Create an animated Reel about 5 AI tools for writing better essays.

Ask in English, Hindi, or Hinglish and the script, voiceover, and
subtitles follow your language. Generation takes a few minutes.

**Success:** the chat reports `6/6 PASS`, and your finished files are
in `output/jobs/<topic>/`: `video.mp4`, `cover.png`, and
`caption.txt`, ready to upload.

## Choose your setup

| Option | What it means |
| --- | --- |
| Offline & free (default) | Free offline voice (Kokoro) and the `whiteboard` / `sunset` 2D styles. Zero keys, zero cost, works offline after setup. |
| Sarvam AI voice (optional) | Higher-quality Hindi/Hinglish voiceover (Sunny and Simran personas) using your own Sarvam API key. For English voiceover, ElevenLabs is also supported with your own key. |

## Styles & output

Two visual styles ship in the box. `whiteboard` is the default: clean
hand-drawn scenes on a light background, good for teaching. `sunset`
uses warm gradient backgrounds for a softer look. Ask for either by
name in your prompt, or set `visual_style` in `config/providers.yaml`.

<!-- Side-by-side cover.png thumbnails: whiteboard | sunset -->

Every Reel lands in `output/jobs/<topic>/`:

- `video.mp4` — the finished 1080x1920 Reel, subtitles burned in
- `cover.png` — cover image
- `caption.txt` — caption with hashtags, ready to paste
- `subtitles.srt` — subtitle file
- `voiceover-full.mp3` — the voiceover audio
- `script.md` and `storyboard.json` — the script and scene plan

## Troubleshooting

<details>
<summary>Windows: PowerShell blocks the bootstrap script</summary>

Use the exact command from Step 2, including
`-ExecutionPolicy Bypass`. That flag applies only to that one run and
changes nothing permanently on your system.

</details>

<details>
<summary>Windows: my folder path has spaces</summary>

Paths with spaces usually work. If anything misbehaves, move the repo
to a short path with no spaces, such as `C:\prompt-to-reel`, and run
the bootstrap command again there.

</details>

<details>
<summary>Antigravity does not list the skill</summary>

Start a brand-new chat; skills load at chat start. If it is still
missing, check that
`%USERPROFILE%\.gemini\config\skills\instagram_reel_automation` exists
on Windows (or `~/.gemini/config/skills/instagram_reel_automation` on
macOS/Linux). If not, re-run the bootstrap command, then fully close
and reopen Antigravity.

</details>

<details>
<summary>Optional: add a Sarvam API key for better voice</summary>

Create a file named `.env` in the repo folder with one line:

```
SARVAM_API_KEY=<your-sarvam-api-key>
```

Future Reels will use the Sarvam Sunny/Simran voices. If the key is
missing or credit runs out, Prompt2Reel falls back to the free offline
voice automatically.

</details>

<details>
<summary>Optional: background music</summary>

Drop a royalty-free MP3 into `assets/music/` and set
`music: local_bgm` in `config/providers.yaml`. It is mixed quietly
under the voiceover.

</details>

## FAQ

<details>
<summary>Do I need an API key or an Instagram account to generate Reels?</summary>

No. Generation works offline and free out of the box. An Instagram
account is only needed when you upload the finished Reel yourself.

</details>

<details>
<summary>What language are the Reels in?</summary>

Whichever language you ask for: English, Hindi, or natural
conversational Hinglish (Hindi and English mixed, the way students
actually talk). Script, voiceover, and subtitles all follow that
choice. The default offline voice is Hindi; the optional Sarvam
voice covers Hindi, Hinglish, and English.

</details>

<details>
<summary>Does it post to Instagram for me?</summary>

No. Prompt2Reel generates the finished files on your machine, and
you upload the Reel yourself.

</details>
