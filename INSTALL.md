# Install — Prompt2Reel (Product A)

One repo, one link. Install on Windows, macOS, or Linux, for Claude Code,
Codex, Muse, or Google Antigravity. No paid service, no platform account, no telemetry.

> Licensed under the MIT License — see `LICENSE`.

## One-Prompt Antigravity Self-Install

Zero manual install: no Python, FFmpeg, or voice-model download by
hand. Paste the repo URL below into Antigravity along with this one
prompt — the agent clones the repo and runs the bootstrap script for
your OS, which installs everything itself:

> Install Prompt2Reel from
> `https://github.com/KPriyanshuCodes/prompt-to-reel.git`
> into Antigravity: clone the repo, then run the zero-touch bootstrap
> — `scripts/bootstrap.ps1` on Windows, `scripts/bootstrap.sh` on
> macOS/Linux. It installs `uv` if needed, creates `.venv` with
> Python 3.12, installs the requirements, the free offline Kokoro
> voices, and ffmpeg, then runs `install.py` and `doctor.py`.
> Install the 13 skills into `~/.gemini/config/skills/` (or
> `.agents/skills/` for a workspace install). Report any check that
> is not PASS. Do not publish anything, do not create any Meta app
> or B2 bucket, and never paste a secret or API key anywhere — keys
> go in the local `.env` only.

The commands the agent runs, for reference:

```bash
git clone https://github.com/KPriyanshuCodes/prompt-to-reel.git
cd prompt-to-reel
# Windows (PowerShell):
powershell -ExecutionPolicy Bypass -File scripts/bootstrap.ps1
# macOS / Linux:
bash scripts/bootstrap.sh
# Skip the Kokoro voices: bootstrap.ps1 -NoKokoro / bootstrap.sh --no-kokoro
```

No `git` on the machine? Download the repo as a ZIP instead
(`https://github.com/KPriyanshuCodes/prompt-to-reel/archive/refs/heads/main.zip`,
sign in to GitHub first — the repo is private), extract it, then run
the bootstrap from inside the extracted folder:
`powershell -ExecutionPolicy Bypass -File scripts/bootstrap.ps1`
(Windows) or `bash scripts/bootstrap.sh` (macOS/Linux).

What the bootstrap does: installs `uv` from Astral's official
installer if it is not on PATH (`uv` then fetches Python 3.12
itself, so no Python install and no `winget`/`brew`/`apt` step);
creates `.venv` with Python 3.12; installs `requirements.txt` with
`uv pip install`; installs the Kokoro voices by default
(`kokoro-onnx` + model files into `assets/voices/` — free, offline,
no key, so the out-of-the-box voice works with zero accounts);
fetches ffmpeg/ffprobe into `.tools/ffmpeg/` (no package manager,
no terminal restart); then runs `install.py`, which detects the OS,
installs the free dependencies, copies the 13 skills into
`~/.gemini/config/skills/` (Antigravity's global skills dir;
`.agents/skills/` is the workspace-scope alternative), downloads the
two handwritten fonts, runs the setup wizard with safe defaults, and
re-runs `doctor`. `doctor.py` must show all PASS — warnings are OK
for hosts you do not use. A full
Reel render is NOT part of install verification — your first real job
is the real test (`python run.py --topic "5 AI tools for writing
better essays" --style animated`).

Voice is Sarvam by default (`tts: sarvam` in `config/providers.yaml`;
key `SARVAM_API_KEY`) — Hinglish student/teacher personas. Kokoro
(`tts: kokoro`, free/offline, installed by the bootstrap) stays
the free unlimited fallback, and it engages automatically with a
warning when no Sarvam key is present, so a fresh install with zero
keys still generates.
Other options are `tts: elevenlabs` (key `ELEVENLABS_API_KEY`;
paid fallback only — its Free plan is non-commercial), the local Piper
fallback (`tts: piper`), or `tts: muse_hinglish` — Hinglish via the
Muse host CLI, which only exists on the Muse host
(`/opt/hatch/bin/tts`), so it fails on any other machine.
See `config/voice.md` for the voice presets.

## Quick install (agent-driven — primary)

1. Paste the repo link to your supported agent and ask it to install
   Prompt2Reel.
2. The agent runs the bootstrap for your OS (see the One-Prompt
   section above):
   ```bash
   # Windows: powershell -ExecutionPolicy Bypass -File scripts/bootstrap.ps1
   # macOS/Linux: bash scripts/bootstrap.sh
   ```
   That installs `uv` if needed, creates `.venv` with Python 3.12,
   installs the requirements, Kokoro voices and ffmpeg, detects your
   hosts, installs the 13 skills into each, runs the first-run wizard
   with safe defaults, and verifies with `doctor`.
3. Verify yourself:
   ```bash
   python scripts/doctor.py
   ```
   All PASS (warnings are OK for hosts you do not use) means the
   install works. `doctor` checks Python, FFmpeg, TTS, config, styles, skills,
   fonts, and each host's installed skills. A full Reel
   render is NOT part of install verification — your first real job
   is the real test.

   The installer downloads the two handwritten fonts the renderer needs
   (Caveat Bold and Patrick Hand, SIL OFL 1.1, from google/fonts) into
   `assets/characters/` on first install. If the download fails, the
   installer stops and tells you where to get them by hand — see
   README.md for the links.

## Manual install

Only if the bootstrap cannot run on your machine (no network for the
`uv` installer, for example). You need Python 3.11+ and ffmpeg on
PATH yourself in this path — the bootstrap is the preferred route.

```bash
git clone https://github.com/KPriyanshuCodes/prompt-to-reel.git
cd prompt-to-reel
python -m venv .venv
# Windows: .venv\Scripts\activate | macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python scripts/install.py --skip-deps
python scripts/doctor.py
```

Prerequisites: Python 3.11+, FFmpeg on PATH
(Windows: `winget install Gyan.FFmpeg`, then reopen the terminal;
macOS: `brew install ffmpeg`; Linux: `sudo apt install ffmpeg`).

## Per-host install

Every host installs the same way — the bootstrap (or
`python scripts/install.py` by hand) copies the 13 skills from
`skills/` into that host's skills directory:

| Host | Skills dir | Verify |
|---|---|---|
| Antigravity | `~/.gemini/config/skills/` (global; `.agents/skills/` is the workspace-scope alternative) | `python scripts/doctor.py` — `antigravity` check PASS |
| Muse | `~/workspace/custom-skills/` | `instagram_reel_automation` skill invocable |
| Claude Code | `~/.claude/skills/` | `python scripts/doctor.py` — `claude_code` check PASS |
| Codex | `~/.codex/skills/` | `python scripts/doctor.py` — `codex` check PASS |

`skills/` is the canonical skill source — edit it directly; there is
no generated copy and no separate per-host layout.

Claude Code is an optional host: installing its skills needs no
Anthropic access, but invoking Claude Code needs your own eligible
Anthropic access (a Claude subscription). No subscription, API key, or
billing setup is required by this project, and Claude Code is never
required to use Prompt2Reel.

Antigravity plugin route: the plugin manifest lives in
`.antigravity-plugin/plugin.json`. Do NOT run `agy plugin install`
from the repo root — it copies the whole plugin root verbatim
(no `.gitignore` support), which would snapshot `.venv/`, `.git/`,
and `.env` (your secrets). The skills copy above is the supported
Antigravity install path. The URL route
(`agy plugin install KPriyanshuCodes/reel-automation`) has not been
verified from a clean machine yet.


## First run — the setup wizard

```bash
python scripts/setup.py
```

Safe defaults are applied with no questions: whiteboard style, Kokoro
Hindi voices (hm_omega + hf_alpha) by default, subtitles in the
script's language (English, Hindi, or Roman Hinglish), one
caption ask ("Save this").

**Never in chat:** no passwords or secrets are ever requested or
pasted in chat or into the installer. Optional API keys go in the
local `.env` only.

## First Reel

```bash
python run.py --topic "5 AI tools for writing better essays" --style animated
```

No `--storyboard` needed: the template AI provider generates one from
the topic. The finished Reel lands in `output/jobs/<slug>/` with status
`awaiting_approval`. Review the video, cover, and caption, then
upload the Reel to Instagram yourself.

## Upgrade / pin a version

```bash
git pull
python scripts/install.py
python scripts/doctor.py
```

There is no silent auto-update; you update only when you pull.
`doctor` re-checks prerequisites after every upgrade.

## Uninstall

Delete the 13 `instagram_*` skill folders from each host's skills
dir (Antigravity `~/.gemini/config/skills/`, Muse
`~/workspace/custom-skills/`, Claude Code `~/.claude/skills/`, Codex
`~/.codex/skills/`), or `agy plugin uninstall reel-automation` for
the plugin route, then delete the repo folder. Your videos
(`output/jobs/`) and `.env` are yours and are never deleted by the
uninstall — remove them yourself if you want them gone.

## Troubleshooting

Run `python scripts/doctor.py` — every failure names its fix. Common
ones: FFmpeg not on PATH (reopen the terminal after installing it),
Muse TTS CLI missing (expected off the Muse host — the default voice
is `tts: sarvam`, which needs no host CLI).
