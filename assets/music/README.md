# assets/music/ — optional background music

Put **one** royalty-free MP3 or WAV track here to use it as background
music for your Reels (set `music: local_bgm` in `config/providers.yaml`).

- The track is looped and trimmed to the voiceover length, faded out
  over the last 1.5 s, and mixed at -28 dB underneath the voiceover
  (`providers/music/local_bgm.py`).
- Name a specific file with `music_track: your-track.mp3` in
  `config/providers.yaml`; otherwise the first `.mp3`/`.wav` found
  here (alphabetical) is used.
- No track is shipped with the repo: only use a track you have the
  rights to (royalty-free / licensed / your own). Leave this folder
  empty and `music: none` (the default) keeps the Reel voice-only.
