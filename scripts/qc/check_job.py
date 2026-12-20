#!/usr/bin/env python3
"""Automated quality checks for a finished Reel job directory.

Milestone 2, workstream 5 of the Instagram Automation Agent Skill.

Usage:
  python -m scripts.qc.check_job --job output/jobs/m2-animated-ai-tools/full
  python -m scripts.qc.check_job --job <dir> --write-review

Exit code 0 when every check passes (WARNs allowed), 1 otherwise.
With --write-review, writes review.md and the extracted check frames
(check-qc-25.png etc.) into the job dir. Without it, frames are extracted
to a temporary directory and discarded; the job dir is never modified.

Checks:
  1. video    — ffprobe: 1080x1920, 30 fps, H.264 + AAC, audio stream
                present, duration within 1.0 s of manifest, file size
                within 5 % of manifest, SHA-256 matches manifest.
                When the manifest has no duration / size / SHA to
                compare against, that comparison is SKIPPED and the
                PASS detail says so explicitly — it never claims a
                match that was not checked.
  2. audio    — voiceover file exists, duration within 1.0 s of the video,
                volumedetect mean volume present (WARN if < -30 dB or
                > -8 dB; loudness never fails the job).
  3. subtitles — subtitles.srt parses (numbered cues, HH:MM:SS,mmm
                timestamps), cues sequential and non-overlapping, last
                cue ends within 1.0 s of the video end, every line
                <= 42 chars, at least 1 cue.
  4. caption  — the caption linter (skills/instagram_write_caption/
                scripts/caption.py, imported by file path, not copied)
                must return verdict READY with exactly one ask.
  5. frames   — frames at 25 % / 50 % / 75 % / 95 % of the video must
                have non-zero pixel variance (not blank/black).
  6. manifest — status == "awaiting_approval", approval is None, every
                file listed in manifest["files"] exists.

QC-pass record (publishing-policy H1): after the final QC pass,
``record_qc_pass(job_dir, result)`` writes
``manifest["qc"] = {"passed": True, "video_sha256": <sha256 of the
video file at QC time>, "checked_at": <ISO-8601 UTC timestamp>,
"checks": [{"name": ..., "status": ..., "detail": ...}, ...]}``
into manifest.json atomically. It raises ValueError for a failed QC
result and never records a pass for one. ``qc_pass_valid(manifest,
video_path)`` is True only when that record exists, says passed, and
its SHA equals the SHA-256 of the actual video file on disk.
``check_content(job_dir)`` runs the five content checks (video,
audio, subtitles, caption, frames) WITHOUT the manifest check and
returns the same result shape as ``check_job()`` — it exists for
publish-time re-verification, when the job status is "approved" and
the manifest check (which requires "awaiting_approval") would fail
spuriously.

The checker accepts both manifest shapes in the repo: the m2 shape
("job", video.codec / video.sha256, files as a list) and the m1 shape
("job_id", video.video_codec / video.audio_codec, video SHA-256 and
size under files["video.mp4"], files as a dict).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PIL import Image, ImageStat  # noqa: E402

from scripts.audio.loudness import volumedetect  # noqa: E402
from scripts import media_bins

ROOT = Path(__file__).resolve().parents[2]

EXPECTED_WIDTH = 1080
EXPECTED_HEIGHT = 1920
EXPECTED_FPS = 30
MAX_LINE_CHARS = 42
DURATION_TOL_S = 1.0
SIZE_TOL = 0.05
FRAME_FRACTIONS = (0.25, 0.50, 0.75, 0.95)
LOUD_WARN_LOW_DB = -30.0
LOUD_WARN_HIGH_DB = -8.0

_SRT_TS_RE = re.compile(
    r"(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2}),(\d{3})"
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ffprobe(path: Path) -> dict:
    proc = subprocess.run(
        [media_bins.ffprobe(), "-v", "error", "-show_streams", "-show_format",
         "-of", "json", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def _parse_fps(raw) -> float | None:
    if raw is None:
        return None
    try:
        num, den = str(raw).split("/")
        return float(num) / float(den) if float(den) else None
    except (ValueError, ZeroDivisionError):
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None


def _srt_seconds(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def parse_srt(text: str) -> list[dict]:
    """Parse SRT text into cues; raise ValueError on malformed input."""
    blocks = [b.strip("\n") for b in re.split(r"\n\s*\n", text.strip()) if b.strip()]
    cues = []
    for block in blocks:
        lines = block.splitlines()
        if len(lines) < 2:
            raise ValueError(f"malformed SRT block (too few lines): {block!r}")
        try:
            index = int(lines[0].strip())
        except ValueError:
            raise ValueError(f"malformed SRT cue number: {lines[0]!r}") from None
        m = _SRT_TS_RE.fullmatch(lines[1].strip())
        if not m:
            raise ValueError(f"malformed SRT timestamp line: {lines[1]!r}")
        start = _srt_seconds(*m.groups()[:4])
        end = _srt_seconds(*m.groups()[4:])
        cue_text = [ln for ln in lines[2:]]
        if not cue_text:
            raise ValueError(f"SRT cue {index} has no text")
        cues.append({"index": index, "start": start, "end": end, "lines": cue_text})
    return cues


def load_caption_linter():
    """Import the caption linter by file path (do not copy it)."""
    path = (ROOT / "skills" / "instagram_write_caption"
            / "scripts" / "caption.py")
    if not path.exists():
        raise RuntimeError(f"caption linter not found at {path}")
    spec = importlib.util.spec_from_file_location("caption_linter", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_manifest(job_dir: Path) -> dict:
    """Load and normalise a job manifest (m1 and m2 shapes)."""
    manifest_path = job_dir / "manifest.json"
    if not manifest_path.exists():
        raise RuntimeError(f"manifest.json not found in {job_dir}")
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))

    video = raw.get("video") or {}
    voiceover = raw.get("voiceover") or {}
    files_raw = raw.get("files") or []
    files = list(files_raw.keys()) if isinstance(files_raw, dict) else list(files_raw)

    # Video SHA-256: m2 keeps it in video.sha256; m1 keeps it in
    # files["video.mp4"].sha256.
    video_sha = video.get("sha256")
    video_size = video.get("size_bytes")
    if (video_sha is None or video_size is None) and isinstance(files_raw, dict):
        entry = files_raw.get(video.get("file", "video.mp4")) or {}
        video_sha = video_sha or entry.get("sha256")
        video_size = video_size if video_size is not None else entry.get("size_bytes")

    resolution = video.get("resolution") or ""
    width = height = None
    if isinstance(resolution, str) and "x" in resolution:
        try:
            width, height = (int(p) for p in resolution.split("x", 1))
        except ValueError:
            pass
    width = width if width is not None else video.get("width")
    height = height if height is not None else video.get("height")

    return {
        "job": raw.get("job") or raw.get("job_id") or job_dir.name,
        "status": raw.get("status"),
        "approval": raw.get("approval"),
        "files": files,
        "video": {
            "file": video.get("file", "video.mp4"),
            "duration_s": video.get("duration_s"),
            "width": width,
            "height": height,
            "fps": video.get("fps"),
            "size_bytes": video_size,
            "sha256": video_sha,
        },
        "voiceover": {
            "file": voiceover.get("file", "voiceover.wav"),
            "duration_s": voiceover.get("duration_s"),
        },
        "raw": raw,
    }


def _check(name: str, status: str, detail: str) -> dict:
    return {"name": name, "status": status, "detail": detail}


def check_video(job_dir: Path, manifest: dict) -> tuple[dict, dict]:
    """Return (check dict, probed video info)."""
    info: dict = {}
    video_file = job_dir / manifest["video"]["file"]
    if not video_file.exists():
        return _check("video", "FAIL", f"video file missing: {video_file.name}"), info
    try:
        probe = ffprobe(video_file)
    except RuntimeError as exc:
        return _check("video", "FAIL", str(exc)), info

    streams = probe.get("streams", [])
    vstreams = [s for s in streams if s.get("codec_type") == "video"]
    astreams = [s for s in streams if s.get("codec_type") == "audio"]
    problems: list[str] = []

    if not vstreams:
        problems.append("no video stream")
    else:
        vs = vstreams[0]
        info["width"] = vs.get("width")
        info["height"] = vs.get("height")
        info["codec"] = vs.get("codec_name")
        info["fps"] = _parse_fps(vs.get("r_frame_rate") or vs.get("avg_frame_rate"))
        if (info["width"], info["height"]) != (EXPECTED_WIDTH, EXPECTED_HEIGHT):
            problems.append(
                f"resolution {info['width']}x{info['height']}, "
                f"expected {EXPECTED_WIDTH}x{EXPECTED_HEIGHT}")
        if info["codec"] != "h264":
            problems.append(f"video codec {info['codec']!r}, expected H.264")
        if info["fps"] is None or abs(info["fps"] - EXPECTED_FPS) > 0.5:
            problems.append(f"fps {info['fps']}, expected {EXPECTED_FPS}")

    if not astreams:
        problems.append("no audio stream in video")
    elif astreams[0].get("codec_name") != "aac":
        problems.append(f"audio codec {astreams[0].get('codec_name')!r}, expected AAC")

    try:
        info["duration_s"] = float(probe["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        info["duration_s"] = None
    expected_dur = manifest["video"]["duration_s"]
    if info["duration_s"] is None:
        problems.append("could not read video duration")
    elif expected_dur is not None and abs(info["duration_s"] - expected_dur) > DURATION_TOL_S:
        problems.append(
            f"duration {info['duration_s']:.3f}s vs manifest {expected_dur}s "
            f"(tolerance {DURATION_TOL_S}s)")

    actual_size = video_file.stat().st_size
    info["size_bytes"] = actual_size
    expected_size = manifest["video"]["size_bytes"]
    if expected_size is not None and abs(actual_size - expected_size) > SIZE_TOL * expected_size:
        problems.append(
            f"size {actual_size} bytes vs manifest {expected_size} bytes "
            f"(tolerance {SIZE_TOL:.0%})")

    expected_sha = manifest["video"]["sha256"]
    if expected_sha is not None:
        actual_sha = sha256_file(video_file)
        info["sha256"] = actual_sha
        if actual_sha != expected_sha:
            problems.append("SHA-256 mismatch with manifest")
    else:
        info["sha256"] = sha256_file(video_file)

    if problems:
        return _check("video", "FAIL", "; ".join(problems)), info
    # A comparison that was skipped (manifest field absent) must never
    # be reported as a match: say so explicitly for each of duration,
    # size and SHA-256. A skip is not a failure — legacy manifests may
    # lack these fields — but the wording must not claim work that was
    # never done.
    if expected_dur is None:
        dur_part = (f"{info['duration_s']:.3f}s (no manifest duration "
                    "to compare — comparison skipped)")
    else:
        dur_part = f"{info['duration_s']:.3f}s"
    if expected_size is None:
        size_part = (f"{actual_size} bytes (no manifest size "
                     "to compare — comparison skipped)")
    else:
        size_part = f"{actual_size} bytes"
    if expected_sha is None:
        sha_part = (f"SHA-256 {info['sha256']} (no manifest SHA "
                    "to compare — comparison skipped)")
    else:
        sha_part = "SHA-256 matches manifest"
    return _check(
        "video", "PASS",
        f"{info['width']}x{info['height']} {info['fps']:.0f} fps H.264+AAC, "
        f"{dur_part}, {size_part}, {sha_part}"), info


def check_audio(job_dir: Path, manifest: dict, video_info: dict) -> dict:
    vo_file = job_dir / manifest["voiceover"]["file"]
    if not vo_file.exists():
        return _check("audio", "FAIL", f"voiceover file missing: {vo_file.name}")
    try:
        probe = ffprobe(vo_file)
        vo_duration = float(probe["format"]["duration"])
    except (RuntimeError, KeyError, TypeError, ValueError) as exc:
        return _check("audio", "FAIL", f"could not probe voiceover: {exc}")

    video_duration = video_info.get("duration_s")
    if video_duration is not None and abs(vo_duration - video_duration) > DURATION_TOL_S:
        return _check(
            "audio", "FAIL",
            f"voiceover {vo_duration:.3f}s vs video {video_duration:.3f}s "
            f"(tolerance {DURATION_TOL_S}s)")

    try:
        vd = volumedetect(str(vo_file))
    except RuntimeError as exc:
        return _check("audio", "FAIL", f"volumedetect failed: {exc}")
    mean_db = vd["mean_volume_db"]
    detail = f"voiceover {vo_duration:.3f}s, mean volume {mean_db:.1f} dB"
    if mean_db < LOUD_WARN_LOW_DB or mean_db > LOUD_WARN_HIGH_DB:
        return _check(
            "audio", "WARN",
            detail + f" (outside {LOUD_WARN_LOW_DB:.0f}..{LOUD_WARN_HIGH_DB:.0f} dB "
                     "— loudness is a warning only, not a failure)")
    return _check("audio", "PASS", detail)


def check_subtitles(job_dir: Path, video_info: dict) -> dict:
    srt_path = job_dir / "subtitles.srt"
    if not srt_path.exists():
        return _check("subtitles", "FAIL", "subtitles.srt missing")
    try:
        cues = parse_srt(srt_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        return _check("subtitles", "FAIL", f"unparseable subtitles.srt: {exc}")

    problems: list[str] = []
    if not cues:
        problems.append("no cues found")
    for i, cue in enumerate(cues):
        if cue["index"] != i + 1:
            problems.append(f"cue {cue['index']} out of sequence (expected {i + 1})")
        if cue["end"] <= cue["start"]:
            problems.append(f"cue {cue['index']} ends before it starts")
        if i and cue["start"] < cues[i - 1]["end"]:
            problems.append(
                f"cue {cue['index']} overlaps cue {cues[i - 1]['index']} "
                f"(starts {cue['start']:.3f}s, previous ends {cues[i - 1]['end']:.3f}s)")
        for line in cue["lines"]:
            if len(line) > MAX_LINE_CHARS:
                problems.append(
                    f"cue {cue['index']} line {len(line)} chars "
                    f"(max {MAX_LINE_CHARS}): {line[:50]!r}")

    video_duration = video_info.get("duration_s")
    if cues and video_duration is not None:
        gap = video_duration - cues[-1]["end"]
        if abs(gap) > DURATION_TOL_S:
            problems.append(
                f"last cue ends at {cues[-1]['end']:.3f}s, video ends at "
                f"{video_duration:.3f}s (gap {gap:.3f}s, tolerance {DURATION_TOL_S}s)")

    if problems:
        return _check("subtitles", "FAIL", "; ".join(problems))
    return _check(
        "subtitles", "PASS",
        f"{len(cues)} cues, sequential, non-overlapping, "
        f"last ends {cues[-1]['end']:.3f}s, all lines <= {MAX_LINE_CHARS} chars")


def check_caption(job_dir: Path) -> dict:
    caption_path = job_dir / "caption.txt"
    if not caption_path.exists():
        return _check("caption", "FAIL", "caption.txt missing")
    try:
        linter = load_caption_linter()
    except RuntimeError as exc:
        return _check("caption", "FAIL", str(exc))
    result = linter.analyse(caption_path.read_text(encoding="utf-8"))
    asks = result.get("asks", [])
    verdict = result.get("verdict")
    if verdict != "READY" or len(asks) != 1:
        failing = [c for c in result.get("checks", []) if c["status"] == "FAIL"]
        detail = (f"caption linter verdict {verdict}, {len(asks)} ask(s) "
                  f"({', '.join(asks) if asks else 'none'}); "
                  "need READY with exactly one ask")
        if failing:
            detail += "; failing checks: " + "; ".join(
                f"{c['check']}: {c['detail']}" for c in failing)
        return _check("caption", "FAIL", detail)
    return _check("caption", "PASS",
                  f"linter verdict READY, one ask: {asks[0]}")


def _frame_variance(png_path: Path) -> float:
    with Image.open(png_path) as img:
        gray = img.convert("L")
        return ImageStat.Stat(gray).var[0]


def check_frames(job_dir: Path, video_info: dict, out_dir: Path,
                 video_file: Path) -> dict:
    video_duration = video_info.get("duration_s")
    if video_duration is None:
        return _check("frames", "FAIL", "cannot extract frames: video duration unknown")
    out_dir.mkdir(parents=True, exist_ok=True)
    problems: list[str] = []
    details: list[str] = []
    for frac in FRAME_FRACTIONS:
        t = video_duration * frac
        out_path = out_dir / f"check-qc-{int(frac * 100)}.png"
        proc = subprocess.run(
            [media_bins.ffmpeg(), "-v", "error", "-ss", f"{t:.3f}", "-i", str(video_file),
             "-frames:v", "1", "-y", str(out_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0 or not out_path.exists():
            problems.append(f"frame at {int(frac * 100)}% ({t:.2f}s) extraction failed")
            continue
        try:
            var = _frame_variance(out_path)
        except Exception as exc:  # noqa: BLE001 - report, don't crash the QC run
            problems.append(f"frame at {int(frac * 100)}% unreadable: {exc}")
            continue
        if var == 0:
            problems.append(f"frame at {int(frac * 100)}% is blank (zero pixel variance)")
        else:
            details.append(f"{int(frac * 100)}%: variance {var:.1f}")
    if problems:
        return _check("frames", "FAIL", "; ".join(problems))
    return _check("frames", "PASS", "frames at 25/50/75/95% all non-blank (" +
                  ", ".join(details) + ")")


def check_manifest(job_dir: Path, manifest: dict) -> dict:
    problems: list[str] = []
    if manifest["status"] != "awaiting_approval":
        problems.append(f"status is {manifest['status']!r}, expected 'awaiting_approval'")
    if manifest["approval"] is not None:
        problems.append(f"approval is {manifest['approval']!r}, expected null")
    missing = []
    for f in manifest["files"]:
        # m1 manifests list project-root-relative paths (e.g. assets/stock/...)
        # as well as job-local files; accept either location.
        if not (job_dir / f).exists() and not (ROOT / f).exists():
            missing.append(f)
    if missing:
        problems.append(f"files listed in manifest but missing: {', '.join(missing)}")
    if problems:
        return _check("manifest", "FAIL", "; ".join(problems))
    return _check(
        "manifest", "PASS",
        f"status awaiting_approval, approval null, "
        f"all {len(manifest['files'])} listed files present")


def _run_content_checks(job_dir: Path, manifest: dict, frames_dir: Path) -> tuple[list[dict], dict]:
    """Run the five content checks (video, audio, subtitles, caption,
    frames) — everything except the manifest check."""
    checks: list[dict] = []
    video_check, video_info = check_video(job_dir, manifest)
    checks.append(video_check)
    checks.append(check_audio(job_dir, manifest, video_info))
    checks.append(check_subtitles(job_dir, video_info))
    checks.append(check_caption(job_dir))
    checks.append(check_frames(job_dir, video_info, frames_dir,
                               job_dir / manifest["video"]["file"]))
    return checks, video_info


def check_content(job_dir) -> dict:
    """Run the content checks WITHOUT the manifest check.

    Returns the same result shape as check_job():
    {"job": slug, "passed": bool, "checks": [{name, status, detail}]}.
    The manifest check requires status "awaiting_approval", so it
    would fail spuriously at publish time, when the job status is
    "approved" — publish-time re-verification uses this instead.
    Frames are extracted to a temporary directory; the job dir is
    left untouched. If the manifest cannot be loaded at all, the
    result is a single FAIL (the only case where a manifest-named
    check appears here, because no content check can run without it).
    """
    job_dir = Path(job_dir)
    try:
        manifest = load_manifest(job_dir)
    except (RuntimeError, json.JSONDecodeError, KeyError) as exc:
        return {"job": job_dir.name, "passed": False,
                "checks": [_check("manifest", "FAIL", f"cannot load manifest: {exc}")]}
    frames_dir = Path(tempfile.mkdtemp(prefix="qc-frames-"))
    checks, _video_info = _run_content_checks(job_dir, manifest, frames_dir)
    passed = all(c["status"] != "FAIL" for c in checks)
    return {"job": manifest["job"], "passed": passed, "checks": checks}


def record_qc_pass(job_dir, result: dict) -> dict:
    """Write a QC-pass record into the job manifest, atomically.

    Builds manifest["qc"] =
    {"passed": True, "video_sha256": <sha256 of the video file on disk
    at QC time>, "checked_at": <ISO-8601 UTC timestamp>,
    "checks": [{"name", "status", "detail"}, ...]} from a check_job()
    (or check_content()) result and returns the record. Raises
    ValueError if result["passed"] is False — a QC pass is never
    recorded for a failed QC. The video SHA is hashed from the actual
    file on disk, never copied from the manifest.
    """
    if not result.get("passed"):
        raise ValueError("refusing to record a QC pass for a failed QC result")
    job_dir = Path(job_dir)
    manifest_path = job_dir / "manifest.json"
    if not manifest_path.exists():
        raise RuntimeError(f"manifest.json not found in {job_dir}")
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest = load_manifest(job_dir)
    video_path = job_dir / manifest["video"]["file"]
    if not video_path.exists():
        raise RuntimeError(f"video file missing: {video_path.name}")
    record = {
        "passed": True,
        "video_sha256": sha256_file(video_path),
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "checks": [{"name": c.get("name"), "status": c.get("status"),
                    "detail": c.get("detail")}
                   for c in result.get("checks", [])],
    }
    raw["qc"] = record
    fd, tmp_name = tempfile.mkstemp(dir=str(job_dir), prefix="manifest.",
                                    suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(raw, indent=2, ensure_ascii=False))
        os.replace(tmp_name, manifest_path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return record


def qc_pass_valid(manifest: dict, video_path) -> bool:
    """True only if manifest["qc"] exists, says passed, and its
    video_sha256 equals the SHA-256 of the actual video file.

    False for a missing record, a failed record, a SHA mismatch, a
    missing video file, or a malformed manifest. Also accepts the
    normalised manifest shape from load_manifest(), where the raw
    manifest (and its "qc") lives under manifest["raw"].
    """
    if not isinstance(manifest, dict):
        return False
    qc = manifest.get("qc")
    if qc is None and isinstance(manifest.get("raw"), dict):
        qc = manifest["raw"].get("qc")
    if not isinstance(qc, dict) or qc.get("passed") is not True:
        return False
    expected_sha = qc.get("video_sha256")
    if not expected_sha:
        return False
    try:
        video_path = Path(video_path)
        if not video_path.exists():
            return False
        return sha256_file(video_path) == expected_sha
    except (OSError, ValueError):
        return False


def check_job(job_dir, write_review: bool = False) -> dict:
    """Run all QC checks on a job directory.

    Returns {"job": slug, "passed": bool, "checks": [{name, status, detail}]}.
    With write_review=True, writes review.md and the extracted frames
    (check-qc-*.png) into the job dir; otherwise frames go to a temp
    directory and the job dir is left untouched.
    """
    job_dir = Path(job_dir)
    try:
        manifest = load_manifest(job_dir)
    except (RuntimeError, json.JSONDecodeError, KeyError) as exc:
        return {"job": job_dir.name, "passed": False,
                "checks": [_check("manifest", "FAIL", f"cannot load manifest: {exc}")]}

    if write_review:
        frames_dir = job_dir
    else:
        frames_dir = Path(tempfile.mkdtemp(prefix="qc-frames-"))
    checks, _video_info = _run_content_checks(job_dir, manifest, frames_dir)
    checks.append(check_manifest(job_dir, manifest))

    passed = all(c["status"] != "FAIL" for c in checks)
    result = {"job": manifest["job"], "passed": passed, "checks": checks}
    if write_review:
        (job_dir / "review.md").write_text(render_review(result), encoding="utf-8")
    return result


def render_review(result: dict) -> str:
    lines = [f"# QC Review — {result['job']}", "",
             f"**Verdict: {'PASS' if result['passed'] else 'FAIL'}**", "",
             "| Check | Status | Detail |",
             "|-------|--------|--------|"]
    for c in result["checks"]:
        lines.append(f"| {c['name']} | {c['status']} | {c['detail']} |")
    lines += ["",
              "Frames extracted at 25% / 50% / 75% / 95% of the video are saved "
              "as check-qc-25.png, check-qc-50.png, check-qc-75.png and "
              "check-qc-95.png in this directory.",
              "",
              "_Generated by `python -m scripts.qc.check_job --write-review`._"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run automated QC checks on a Reel job.")
    ap.add_argument("--job", required=True, help="job directory to check")
    ap.add_argument("--write-review", action="store_true",
                    help="write review.md and check-qc-*.png into the job dir")
    args = ap.parse_args(argv)
    result = check_job(args.job, write_review=args.write_review)
    print(f"QC {result['job']}: {'PASS' if result['passed'] else 'FAIL'}")
    for c in result["checks"]:
        print(f"  {c['status']:<4} {c['name']:<10} {c['detail']}")
    if args.write_review:
        print(f"  review written to {Path(args.job) / 'review.md'}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
