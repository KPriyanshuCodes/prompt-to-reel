"""Automated subtitle (SRT) generation for Instagram Reels (Milestone 2, workstream 4).

Takes per-scene voice timings (measured from the real voice files) plus the
subtitle text (original Roman Hinglish, NOT the TTS respellings) and produces
a `subtitles.srt`. One cue is emitted per subtitle line (a line longer
than 42 chars is re-split on word boundaries first, so the 10 m2 manifest
scenes produce 28 cues instead of the shipped SRT's 21), matching the
wording and timing of the hand-timed m2 SRT
(`output/jobs/m2-animated-ai-tools/full/subtitles.srt`).

Scene input shapes (both occur in this project):

* Manifest shape — ``{"start_s": float, "voice_duration_s": float,
  "subtitle": "line 1 / line 2 [/ line 3]"}``. The ``/`` separates the
  subtitle lines exactly as they appear in the manifest. One cue is emitted
  per line (over-long lines re-split to <= 42 chars), so the 10 m2 manifest
  scenes produce 28 cues.
* Storyboard / renderer shape (``scripts/video/animated.py``, the m2
  ``render_full.py``) — the third line is a separate timed beat:
  ``{"sub": ["line 1", "line 2"], "sub3": "line 3", "sub3_at": 5.6}``
  (or a ``subtitle`` string with three ``/`` lines plus ``sub3_at``).
  On screen lines 1-2 are shown together and line 3 replaces line 2, so
  this shape emits 2 cues: lines 1-2, then line 3. The split is at
  ``sub3_at`` (seconds into the scene) when present, else at 70% of the
  scene duration.

Timing: a scene's first cue starts at the scene start and its last cue ends
at ``start + voice_duration``. Within a scene, cue boundaries come from
``sub2_at`` / ``sub3_at`` when supplied, otherwise they are split
proportionally to line length (speech rate is roughly constant per
character). Cue ends are clamped so a cue never overlaps the next cue or
the next scene. When a scene has no ``start_s``, starts are computed from
``lead`` (offset of the first scene) plus the previous scene's duration and
``pause`` between scenes — the 0.25 s lead and 0.45 s pauses of the m2 build.
Pass ``video_duration`` to ``generate_from_scenes`` and the last cue is
extended to the video end instead (the renderer holds the last scene for
a 1.0 s end tail, so the last subtitle stays on screen past the last
voice line).

Usage:
  python -m scripts.subtitles.generate --scenes storyboard.json --out subtitles.srt
  python -m scripts.subtitles.generate --segments segments.json --out subtitles.srt
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

MAX_CHARS_PER_LINE = 42
MAX_LINES_PER_CUE = 2
DEFAULT_LEAD = 0.25
DEFAULT_PAUSE = 0.45
# Where a 3-line scene without an explicit sub3_at splits (lines 1-2 | line 3).
THREE_LINE_SPLIT_FRACTION = 0.70


def format_timestamp(seconds: float) -> str:
    """SRT timestamp ``HH:MM:SS,mmm`` for a time in seconds."""
    ms = int(round(max(0.0, float(seconds)) * 1000))
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    secs, ms = divmod(ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def split_lines(text: str, max_chars: int = MAX_CHARS_PER_LINE) -> list[str]:
    """Split text into at most 2 lines of at most ``max_chars`` each.

    Splits only on word boundaries, never mid-word. The split point is the
    word boundary closest to the middle of the text that keeps both lines
    within ``max_chars``. A single word longer than ``max_chars`` is kept
    whole on its own line. Text that cannot fit in 2 lines at ``max_chars``
    (longer than about ``2 * max_chars``) is wrapped greedily instead —
    both constraints cannot hold at once there, so the line cap wins and
    the caller should split the text across cues.
    """
    text = " ".join(str(text).split())
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    words = text.split()
    # Word-boundary split points: (end index of line 1, line 1, line 2).
    candidates = []
    pos = 0
    for i, word in enumerate(words[:-1]):
        pos += len(word) + (1 if i else 0)  # end of this word, 0-based index
        first, rest = text[:pos], text[pos + 1:]
        if len(first) <= max_chars and len(rest) <= max_chars:
            candidates.append((first, rest))
    if candidates:
        half = len(text) / 2
        first, rest = min(candidates, key=lambda p: abs(len(p[0]) - half))
        return [first, rest]
    # Cannot fit in 2 lines: greedy word wrap (line cap respected).
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _segment_lines(segment) -> list[str]:
    """Normalise a segment's text to a list of lines."""
    if isinstance(segment, (list, tuple)):
        segment = {"start": segment[0], "end": segment[1], "lines": segment[2]}
    lines = segment.get("lines", segment.get("text", ""))
    if isinstance(lines, str):
        lines = [lines]
    return [str(line) for line in lines]


def build_srt(segments) -> str:
    """Build an SRT document from segments.

    Each segment is a dict ``{"start": seconds, "end": seconds,
    "lines": [str, ...]}`` (``lines`` may also be a single string, or the
    segment may be a ``(start, end, text)`` tuple). Cues are numbered
    sequentially from 1; a cue end before its start is clamped to the start.
    """
    blocks = []
    for i, segment in enumerate(segments, 1):
        if isinstance(segment, (list, tuple)):
            start, end, _text = segment
            lines = _segment_lines(segment)
        else:
            start = float(segment["start"])
            end = float(segment["end"])
            lines = _segment_lines(segment)
        start = float(start)
        end = max(float(end), start)
        text = "\n".join(lines)
        blocks.append(f"{i}\n{format_timestamp(start)} --> {format_timestamp(end)}\n{text}\n")
    return "\n".join(blocks)


def write_srt(segments, path) -> Path:
    """Write ``build_srt(segments)`` to ``path`` (creating parents); return the path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_srt(segments), encoding="utf-8")
    return path


def _scene_lines(scene: dict) -> tuple[list[str], bool]:
    """Subtitle lines for a scene, and whether line 3 is a separate beat.

    Lines come from ``subtitle`` (a ``/``-separated string or a list) or
    from ``sub`` (the storyboard shape). A ``sub3`` key adds the third line
    as a separate beat; a ``sub3_at`` key on a 3-line subtitle does the same.
    """
    sub = scene.get("subtitle", scene.get("sub"))
    if isinstance(sub, (list, tuple)):
        lines = [str(line).strip() for line in sub if str(line).strip()]
    elif isinstance(sub, str):
        lines = [part.strip() for part in sub.split("/") if part.strip()]
    else:
        lines = []
    has_sub3 = False
    if scene.get("sub3"):
        third = str(scene["sub3"]).strip()
        if third and third not in lines:
            lines.append(third)
        has_sub3 = True
    if len(lines) == 3 and scene.get("sub3_at") is not None:
        has_sub3 = True
    return lines, has_sub3


def _scene_duration(scene: dict) -> float:
    if scene.get("voice_duration_s") is not None:
        return float(scene["voice_duration_s"])
    if scene.get("dur") is not None:
        return float(scene["dur"])
    raise ValueError(f"scene has no voice_duration_s or dur: {scene!r}")


def _scene_starts(scenes, lead: float, pause: float) -> list[float]:
    """Start time per scene: ``start_s`` when given, else lead + cumulative durations + pauses."""
    starts: list[float] = []
    cursor = float(lead)
    for scene in scenes:
        if scene.get("start_s") is not None:
            start = float(scene["start_s"])
        else:
            start = cursor
        starts.append(start)
        cursor = start + _scene_duration(scene) + float(pause)
    return starts


def _cue_boundaries(lines: list[str], duration: float, scene: dict) -> list[float]:
    """Offsets (seconds into the scene) where each line's cue starts.

    Explicit ``sub2_at`` / ``sub3_at`` win; any remaining boundary is split
    proportionally to line length. Always strictly increasing within
    ``[0, duration]``.
    """
    n = len(lines)
    if n <= 1:
        return [0.0]
    explicit = {1: scene.get("sub2_at"), 2: scene.get("sub3_at")}
    total_chars = sum(len(line) for line in lines) or 1
    boundaries = [0.0]
    chars_so_far = 0
    for k in range(1, n):
        chars_so_far += len(lines[k - 1])
        if explicit.get(k) is not None:
            boundary = float(explicit[k])
        else:
            boundary = duration * chars_so_far / total_chars
        # Keep boundaries strictly increasing and inside the scene.
        boundary = min(max(boundary, boundaries[-1] + 1e-6), duration - 1e-6 * (n - k))
        boundaries.append(boundary)
    return boundaries


def generate_from_scenes(scenes, lead: float = DEFAULT_LEAD,
                         pause: float = DEFAULT_PAUSE,
                         video_duration: float | None = None) -> list[dict]:
    """Generate SRT segments from scenes.

    Each scene is a dict with ``start_s`` (optional), ``voice_duration_s``
    (or ``dur``), and ``subtitle`` (a ``/``-separated string or a list of
    lines). Returns a list of ``{"start", "end", "lines"}`` segments with
    sequential, non-overlapping timings. A scene with 3 subtitle lines
    where line 3 is a separate beat (``sub3`` / ``sub3_at`` present) emits
    2 cues — lines 1-2, then line 3 — split at ``sub3_at`` if present,
    else at 70% of the scene duration.

    ``video_duration`` (the probed duration of the rendered video, when
    known) extends the LAST cue to the video end. The animated renderer
    holds the last scene's frame — subtitle line still on screen — for
    a 1.0 s end tail after the last voice line, so without this the last
    cue ends ~1.0 s before the video end (plus a few ms of container
    rounding, which is exactly how the dynamic audit's first-pass QC
    failed by 15 ms over the 1.0 s tolerance). Extending the last cue
    matches what is actually displayed; the cue text is unchanged and
    no other cue is touched. When ``video_duration`` is None (or not
    later than the last cue end) nothing is extended.
    """
    scenes = list(scenes)
    starts = _scene_starts(scenes, lead, pause)
    segments: list[dict] = []
    for index, scene in enumerate(scenes):
        start = starts[index]
        duration = _scene_duration(scene)
        end = start + duration
        if index + 1 < len(starts):
            end = min(end, starts[index + 1])
        lines, has_sub3 = _scene_lines(scene)
        if not lines or duration <= 0:
            continue
        # Enforce the 42-char line rule: re-split any over-long line on word
        # boundaries (split_lines), keeping track of which expanded lines
        # belong to each original line (needed for the sub3 beat below).
        groups = [split_lines(line) for line in lines]
        if len(lines) == 3 and has_sub3:
            first_lines = [ln for grp in groups[:2] for ln in grp]
            third_lines = groups[2]
            if scene.get("sub3_at") is not None:
                split = start + float(scene["sub3_at"])
            else:
                split = start + THREE_LINE_SPLIT_FRACTION * duration
            split = min(max(split, start), end)
            segments.append({"start": start, "end": split, "lines": first_lines})
            # A long third line becomes one cue per split piece, timed
            # proportionally within the remaining time.
            remaining = end - split
            total = sum(len(ln) for ln in third_lines) or 1
            cursor = split
            for j, ln in enumerate(third_lines):
                cue_end = end if j == len(third_lines) - 1 else cursor + remaining * len(ln) / total
                segments.append({"start": cursor, "end": cue_end, "lines": [ln]})
                cursor = cue_end
            continue
        lines = [ln for grp in groups for ln in grp]
        boundaries = _cue_boundaries(lines, duration, scene)
        for k, line in enumerate(lines):
            cue_start = start + boundaries[k]
            cue_end = start + boundaries[k + 1] if k + 1 < len(boundaries) else end
            cue_end = min(cue_end, end)
            segments.append({"start": cue_start, "end": cue_end, "lines": [line]})
    if (video_duration is not None and segments
            and segments[-1]["end"] < video_duration):
        # Last cue runs to the video end (see docstring: the renderer's
        # end tail keeps the last subtitle on screen past the last voice
        # line). Only ever extends; never shortens or moves a cue.
        segments[-1]["end"] = round(float(video_duration), 3)
    return segments


def _load_json(path: str):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate an SRT file from scene timings or raw segments.")
    parser.add_argument("--scenes", help="JSON file with a 'scenes' list "
                        "(or a bare list) of {start_s, voice_duration_s, subtitle}")
    parser.add_argument("--segments", help="JSON file with a raw list of "
                        "{start, end, lines} segments")
    parser.add_argument("--out", required=True, help="output .srt path")
    parser.add_argument("--lead", type=float, default=DEFAULT_LEAD,
                        help="offset of the first scene when start_s is absent "
                             f"(default {DEFAULT_LEAD})")
    parser.add_argument("--pause", type=float, default=DEFAULT_PAUSE,
                        help="pause between scenes when start_s is absent "
                             f"(default {DEFAULT_PAUSE})")
    args = parser.parse_args(argv)
    if args.scenes:
        data = _load_json(args.scenes)
        scenes = data["scenes"] if isinstance(data, dict) else data
        segments = generate_from_scenes(scenes, lead=args.lead, pause=args.pause)
    elif args.segments:
        data = _load_json(args.segments)
        segments = data["segments"] if isinstance(data, dict) else data
    else:
        parser.error("one of --scenes or --segments is required")
    path = write_srt(segments, args.out)
    print(f"wrote {path} ({len(segments)} cues)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
