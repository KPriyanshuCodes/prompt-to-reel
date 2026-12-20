# Third-party licences

Prompt2Reel reuses the following third-party software. Their
licences apply regardless of which licence Product A itself ships
under (Product A ships under MIT — see `LICENSE`).

| Component | Licence | Notes |
|---|---|---|
| FFmpeg | LGPL/GPL depending on build | Not redistributed by this repo; the user installs it (or the bootstrap fetches it into `.tools/ffmpeg/`). |
| `static-ffmpeg` (3.0) | MIT | Zero-touch ffmpeg/ffprobe fallback: `scripts/media_bins.py` resolves system ffmpeg first, then `.tools/ffmpeg/`, then this package (which downloads the platform binaries on first use). Listed in `requirements.txt`; the binaries themselves are fetched at runtime, not shipped. |
| Piper TTS (`piper-tts` 1.8.0) | GPL-3.0-or-later | Optional fallback TTS; user-installed via `pip install -r requirements.txt`, **not bundled** in this repo. The project's own code is MIT. `piper-tts` is GPL-3.0-or-later but is not distributed by this repo — users install it themselves via pip, so the MIT code and the GPL dependency are combined only on the user's machine at install time. |
| Kokoro TTS (`kokoro-onnx`, MIT) | MIT (package) | Optional free/offline Hindi TTS, the unlimited fallback (`tts: kokoro`); user-installed via `pip install kokoro-onnx`, **not bundled** in this repo and not in `requirements.txt` (lazy import, stays optional). |
| Kokoro-82M model (`kokoro-v1.0.onnx` + `voices-v1.0.bin`) | Apache-2.0 | Model files are downloaded by the user at runtime into `assets/voices/`, not shipped. Commercial-safe (Apache 2.0) — the ₹0-forever provider, so no API spend is ever needed. |
| Piper voice models | Per-voice licences (not GPL) | Models are downloaded by the user at runtime, not shipped. Default `en_US-lessac-medium` is described by the Piper project as research-only, not commercial-use — check each voice's licence before commercial use. |
| Handwritten fonts (Caveat Bold, Patrick Hand) | SIL Open Font License 1.1 | Downloaded by the installer from Google Fonts into `assets/characters/` on first install; not shipped in the repo. |
| Muse TTS CLI (host tool) | Host tool, not redistributed | The user's machine's own tool; not shipped in this repo. |
| Pillow | MIT-CMU | Image rendering. |
| `requests` | Apache-2.0 | HTTP client. |
| `pytest` | MIT | Test runner (dev only). |
| Reference project `instagram-agent-skill` by Jake Schincariol | MIT | Parts adapted (hook scoring, beat timing, hook formulas, caption linting) — see the attribution header in each adapted file and the `LICENSE` attribution note. |
| Ponytail (`github.com/DietrichGebert/ponytail`) | MIT | Studied only. No Ponytail code, hooks, or text is reused in this project. |

The animated characters (student in a red hoodie, teacher in a lab
coat) are original creations for this project, drawn programmatically
by the renderer — not copies of any reference video's characters.
