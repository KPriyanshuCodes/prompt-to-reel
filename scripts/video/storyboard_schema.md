# Storyboard JSON schema (animated renderer)

A storyboard is a JSON file with `topic`, `title`, and a `scenes` list.
Each scene:

```json
{"n": 1, "bg": "yellow", "dur": 3.408, "speaker": "student",
 "spose": "raise", "tpose": "nod",
 "sub": ["line 1", "line 2"], "sub2_at": 1.6,
 "demo": {"template": "hook", "params": {...}}}
```

- `bg`: `yellow` (hook/payoff) or `blue` (teaching). Any other value is an error.
- `dur`: voice duration in seconds for that scene (measured with ffprobe).
- `speaker`: who is speaking (`student` / `teacher`) — drives mouth movement.
- `spose` (student): `raise` | `head` | `lean` | `nod` | `tall` | `celebrate`.
- `tpose` (teacher): `nod` | `point` | `open` | `celebrate`.
- `sub`: 1–2 subtitle lines (original Roman Hinglish, NOT TTS respellings).
  `sub2_at`: seconds into the scene when line 2 appears.
  Optional `sub3` + `sub3_at` for a third line (replaces line 2 when shown).
- `narration` (optional): explicit spoken text for the scene; wins over
  the joined `sub` lines for the voiceover. The caption, hook score and
  `script.md` also use it — so it must stay Roman Hinglish.
- `tts_text` (optional): the exact text the TTS provider speaks for the
  scene; wins over `narration` for the voiceover ONLY. It exists for
  Sarvam Bulbul, which reads mixed-script Hinglish in one utterance
  (Devanagari Hindi + Latin English words, e.g.
  `"आपका order confirm हो गया है"`). Subtitles, whiteboard text,
  caption, hook score and `script.md` still use the Roman `sub` lines,
  so Devanagari never appears on screen. `config/pronunciation.json`
  respellings still apply to `tts_text`.
- `demo.template` + `params` — one of:

| Template | Params | Used for |
|---|---|---|
| `hook` | strike_a, strike_b, big_a, big_b, on, tag | Scene 1 hook |
| `stake` | heading, alert, clock_label, fried_label | Scene 2 problem |
| `promise` | title, items (["1 Name", ...]) | Scene 3 tool list |
| `chat_steps` | title, question (2 lines), steps (3), plant (bool) | Explain-a-concept tool |
| `messy_clean` | title, messy_label, clean_label, checklist (3), ready | Organise-notes tool |
| `corrections` | title, wrong (2 lines), correct, note, ready | Grammar/polish tool |
| `search_sources` | title, search_hint, answer (2 lines), note | Research tool |
| `waves_search` | title, listen_label, notes_label, note_lines (3), search, highlight | Lecture/audio tool |
| `payoff` | heading, better_label, tools (5 short labels) | Scene 9 payoff |
| `cta` | stamp, line1, line2, tools_line (2), closing | Scene 10 CTA |

All text in `params` is board text (handwritten font). Board text is
independent of narration/subtitles — a scene may show different words on
the board than are spoken, as in the m2 Reel.

The renderer verifies every `voice/sceneNN.mp3` exists and its duration
matches `dur` within 0.6 s, then renders at 30 fps, 1080x1920, with a
0.25 s lead, 0.45 s pause between scenes and a 1.0 s end hold.
