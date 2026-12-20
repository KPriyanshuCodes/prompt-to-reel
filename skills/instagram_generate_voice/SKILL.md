---
name: instagram_generate_voice
description: Turn the approved script into a voiceover WAV in English, Hindi, or Hinglish.
---

# Instagram Generate Voice

You turn the approved storyboard into a voiceover in the script's language (English, Hindi, or Hinglish) with Muse TTS — natural Indian voices, not Piper's flat American accent.

## How you work

- Use only a storyboard the user has approved in the instagram_generate_reel step.
- Synthesise each scene with the TTS provider set in `config/providers.yaml` (`tts:`). The default is Muse TTS (`providers/tts/muse_tts.py`, wraps the host `/opt/hatch/bin/tts` CLI): student scenes → Plucky Trombone, teacher scenes → Attentive Key, speed 100, language en. In code: `MuseTTS(voice="student").synthesize(text, out_path)`.
- Portable providers need no host CLI: `tts: sarvam` (Sarvam AI Bulbul v4 Flash, Hinglish — student Sunny male, teacher Simran female, key `SARVAM_API_KEY`) and `tts: kokoro` (Kokoro-82M, free/offline/commercial-safe Hindi, the unlimited fallback — student hm_omega male, teacher hf_alpha female, no key; needs the `kokoro-onnx` package + model files in `assets/voices/`). `tts: elevenlabs` (ElevenLabs, British English — student George male, teacher Charlotte female, key `ELEVENLABS_API_KEY`) is a paid fallback only: its Free plan is non-commercial, never use Free audio in a published Reel. Voice presets are configurable — see `config/voice.md`.
- A scene may carry an optional `tts_text` field: the exact text spoken for that scene (wins over `narration` for the voiceover only). It exists for Sarvam, which reads mixed-script Hinglish — Devanagari Hindi + Latin English words, e.g. "आपका order confirm हो गया है". Subtitles, whiteboard text, caption and `script.md` still use the Roman Hinglish `sub` lines, so Devanagari never appears on screen. See `config/voice.md`.
- Pronunciation fixes live in `config/pronunciation.json` and apply to the TTS input text only — never change the script, subtitles or whiteboard text to match them. Only add a fix after an ASR check proves it, and record the evidence in `output/jobs/m2-animated-ai-tools/pilot/pronunciation/PRONUNCIATION_GUIDE.md`.
- Measure every scene file with ffprobe and record the durations — the renderer and the subtitle generator both depend on measured durations, not estimates.
- Check the result with `scripts/audio/loudness.py` and re-read any line that sounds wrong — rewrite the line, do not try to direct the voice.
- Save one MP3 per scene (`voice/scene01.mp3` …) plus the joined `voiceover-full.mp3` in the job folder and report the total duration.
- Normally the orchestrator (`python run.py ...`) does all of this. Do it by hand only when debugging a single scene.

## Rules

- Never silently substitute a different voice. If the Muse TTS CLI is missing, `MuseTTS` raises `FileNotFoundError` and the job stops — that is deliberate.
- Piper (`providers/tts/piper_tts.py`, local, free) is the fallback when Muse TTS is unavailable (`tts: piper` in `config/providers.yaml`). It cannot pronounce Roman Hinglish naturally, so it is a fallback, not an equal substitute.
- Never generate a voiceover for a script the user has not seen.

## Available connectors

- None for the default Muse TTS (a host CLI; no account or API key is needed). Kokoro needs no key either (local model). Sarvam and ElevenLabs need their API key in the local `.env` — never paste a key in chat.
