<!-- Adapted from instagram-agent-skill by Jake Schincariol (https://github.com/Jakeschincariol/instagram-agent-skill), MIT licensed. Copyright (c) 2026 Jake Schincariol. -->

# Voice profile — narration in English, Hindi, or Hinglish

- provider: muse_hinglish (`providers/tts/muse_tts.py`, wraps the host
  `/opt/hatch/bin/tts` CLI — see `spoken-audio` skill reference for CLI usage)
- speed: 100 (never change without re-checking pronunciation — the ASR
  checks in the pronunciation guide were done at speed 100)
- language: en (the narration is Roman Hinglish, read in Indian English)

## Voices

| Role | Voice | Muse TTS voice id |
|---|---|---|
| student | Plucky Trombone — male, young adult, Indian, dramatic | `avocado_v2:vd2_r82_rep5k_0710_v068_28k_g5k` |
| teacher | Attentive Key — male, Indian, calm/friendly | `avocado_v2:vd2_r82_rep5k_0736_v068_28k_g5k` |

Scenes are assigned by role (student: hook/recap scenes, teacher: tool
explanations). The provider never silently substitutes a voice: if the
requested voice id is unavailable the CLI call fails and synthesis raises
instead of rendering with a default voice.

## Pronunciation — `config/pronunciation.json`

Three respellings are applied to the **TTS input text only** — script,
subtitles and whiteboard text are never changed:

- standalone `5` → `paanch` (natural Hinglish; subtitle stays `5`)
- `Perplexity` → `Per-plex-i-tee` (ASR heard plain `Perplexity` as
  `Publicity` in 3 of 3 runs; subtitle stays `Perplexity`)
- `bhatko` → `bhat-ko` (clearest ASR rendering; subtitle stays `mat bhatko`)

Source and evidence: `output/jobs/m2-animated-ai-tools/pilot/pronunciation/PRONUNCIATION_GUIDE.md`.
Only these three survived ASR testing — every other candidate respelling was
rejected because it did not improve the transcript or broke synthesis. Do not
add entries on a hunch; test with ASR first and record the evidence in the
guide. the user's listen is the final check for any pronunciation change.

## Portable providers (no host CLI needed)

- Sarvam AI Bulbul v4 Flash (`providers/tts/sarvam_tts.py`,
  `tts: sarvam`, key `SARVAM_API_KEY`): Hinglish personas — student
  Sunny (male, `sunny_enhi_customer`), teacher Simran (female,
  `simran_enhi_customer`); override with `SARVAM_VOICE_STUDENT` /
  `SARVAM_VOICE_TEACHER`, language `SARVAM_LANGUAGE` (default `hi-IN`),
  model `SARVAM_MODEL` (default `bulbul:v4-flash`). Persona ids are
  lowercased before sending. Bulbul v3 is the API default when the
  model is omitted, but v3 speakers are bare names (e.g. `mani`,
  `priya`), NOT `_enhi_` personas — a v4 persona on v3 (or vice
  versa) is rejected, so switch the voices too when switching
  models. ₹100 free credit on signup, then V4 Flash ₹20 / V3 ₹30 per
  10,000 chars.
- Kokoro (`providers/tts/kokoro_tts.py`, `tts: kokoro`): free,
  offline, commercial-safe Hindi, the unlimited free fallback when
  Sarvam credit runs out — student male (`hm_omega`), teacher
  female (`hf_alpha`); override with
  `KOKORO_VOICE_STUDENT` / `KOKORO_VOICE_TEACHER`, language
  `KOKORO_LANG` (default `hi`). No key, no account. Needs the
  `kokoro-onnx` package (`pip install kokoro-onnx`, MIT; Kokoro-82M
  model Apache 2.0) and the model files `kokoro-v1.0.onnx` +
  `voices-v1.0.bin` in `assets/voices/` (one-time download from
  https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/
  — paths overridable with `KOKORO_MODEL_PATH` /
  `KOKORO_VOICES_PATH`). `doctor.py` checks the package + both files
  when `tts: kokoro` is active.
- ElevenLabs (`providers/tts/elevenlabs_tts.py`, `tts: elevenlabs`,
  key `ELEVENLABS_API_KEY`): British English presets — student George
  (male), teacher Charlotte (female); override with
  `ELEVENLABS_VOICE_STUDENT` / `ELEVENLABS_VOICE_TEACHER`, model
  `ELEVENLABS_MODEL_ID` (default `eleven_multilingual_v2`). Paid
  fallback only: the Free plan is non-commercial (no commercial
  licence, attribution required, and audio made on Free stays
  non-commercial even after upgrading) — never use Free audio in a
  published Reel. Starter ($6/mo) is the cheapest plan with a
  commercial licence.
- All providers apply the `config/pronunciation.json` respellings to
  the spoken text (subtitles/scripts never change), and all fail
  loudly instead of silently substituting a different voice.

## Per-scene `tts_text` — mixed-script Hinglish (Sarvam)

A scene may carry an optional `tts_text` field: the exact text the
TTS provider speaks for that scene. It exists for Sarvam, which can
read mixed-script Hinglish in one utterance — Devanagari Hindi +
Latin English words, e.g. `tts_text: "आपका order confirm हो गया है"`.
When a scene has `tts_text`, the voiceover uses it; subtitles
(`sub`/`sub3`), whiteboard text, caption, hook score and `script.md`
still use the Roman Hinglish `sub` lines, so Devanagari never
appears on screen. Without `tts_text`, the spoken text is the
`narration` field if present, else the `sub` lines joined (plus
`sub3`). The `config/pronunciation.json` respellings still apply to
`tts_text`. Use `tts_text` only where the mixed script genuinely
reads better — the default Roman Hinglish is the locked quality bar.

## Fallback + portability

- Fallback provider: Piper (`providers/tts/piper_tts.py`, local, free, no
  key). Switch back with `tts: piper` in `config/providers.yaml`.
- The Muse TTS CLI is a **host tool, not a pip package** — it exists on the
  Muse host (`/opt/hatch/bin/tts`, overridable with env `MUSE_TTS_CLI`) but
  not on a plain Windows/Python install. On machines without it the provider
  raises `FileNotFoundError` and synthesis stops; it never falls back
  silently. That is deliberate: a reel narrated in the wrong voice is worse
  than a loud failure.
- Piper cannot pronounce Roman Hinglish naturally (flat en_US accent, verified
  in the m2 pilot) — it is a fallback for when Muse TTS is unavailable, not
  an equal substitute for Hinglish narration.
