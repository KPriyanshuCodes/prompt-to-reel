"""QC correction wrapper (M7, WS-A, §2.6, R4).

A WRAPPER around scripts/qc/check_job.py — this module never edits
the checker and never weakens a check. When QC fails it diagnoses
which check failed and applies a safe auto-fix from an allow-list
only, then re-runs QC:

- ``subtitles`` -> regenerate subtitles from the storyboard + the
  measured voice durations (scripts/subtitles/generate.py), then
  re-render the video so burned-in subtitles are refreshed (the SRT
  alone is not what the viewer sees: stock jobs burn it in at
  assembly, animated jobs draw it per-frame from the storyboard).
- ``audio`` loudness (WARN-level, never a FAIL by itself) ->
  normalize the voiceover toward -16 dB with ffmpeg's volume
  filter, then re-mux the video with the normalised voiceover as
  its audio source (video stream copied untouched) — normalising
  the sidecar alone never reached the shipped video's audio track.
  A duration-mismatch audio FAIL is NOT auto-fixable.
- ``video`` / ``frames`` -> re-render the video (the renderer
  renders whole videos; a "failed scene" is fixed by a fresh render
  of the job with the same storyboard + voice files).
- ``pronunciation`` (explicit failure kind, not a QC check) ->
  re-synthesize that scene's voice line and re-render.

NOT auto-fixable (escalated, never guessed at): ``caption``
(the ask is human content), ``manifest`` problems other than a
stale video SHA/size/duration (which a re-render refreshes), and
any fix that has already failed twice.

Bounded: max 3 correction attempts per job. A QC-failed Reel is
never offered for approval — this module never touches the
manifest's status/approval fields except refreshing the video
SHA/size/duration after a re-render. Every fix is logged to
run.log and to qc-corrections.json in the job directory.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.audio.loudness import volumedetect  # noqa: E402
from scripts.qc.check_job import check_job  # noqa: E402
from scripts.subtitles.generate import generate_from_scenes, write_srt  # noqa: E402
from scripts.video.animated import probe_duration  # noqa: E402
from scripts import media_bins

MAX_ATTEMPTS = 3
MAX_FAILURES_BEFORE_ESCALATION = 2
LOUDNESS_TARGET_DB = -16.0

ALLOWED_FIXES = {
    "subtitles": "regenerate_subtitles",
    "audio": "normalize_loudness",
    "video": "rerender_video",
    "frames": "rerender_video",
    "pronunciation": "resynthesize_line",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _atomic_write(path: Path, text: str) -> None:
    """Crash-safe write: temp file + rename (M5 rule, extended here)."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _log(job_dir: Path, message: str) -> None:
    with open(job_dir / "run.log", "a", encoding="utf-8") as fh:
        fh.write(f"[qc-correct] {message}\n")


def _corrections_path(job_dir: Path) -> Path:
    return job_dir / "qc-corrections.json"


def _load_corrections(job_dir: Path) -> dict:
    path = _corrections_path(job_dir)
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {"fixes": []}
    return {"fixes": []}


def _save_corrections(job_dir: Path, data: dict) -> None:
    _atomic_write(_corrections_path(job_dir), json.dumps(data, indent=2))


def refresh_manifest(job_dir: Path) -> dict:
    """Recompute video/voiceover duration, size and SHA in manifest.json
    after a re-render / re-synthesis. Status/approval are untouched.

    A QC pass no longer applies to new bytes, so the manifest's QC
    record is invalidated (manifest["qc"] = None) whenever the video
    fields are recomputed here. The approval field is NOT touched
    here — approval invalidation is the publish gate's job (SHA
    comparison)."""
    job_dir = Path(job_dir)
    manifest_path = job_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    video = job_dir / manifest["video"]["file"]
    voiceover = job_dir / manifest["voiceover"]["file"]
    manifest["video"]["duration_s"] = round(probe_duration(video), 3)
    manifest["video"]["size_bytes"] = video.stat().st_size
    manifest["video"]["sha256"] = sha256_file(video)
    if voiceover.exists():
        manifest["voiceover"]["duration_s"] = round(probe_duration(voiceover), 3)
    manifest["qc"] = None
    _atomic_write(manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False))
    return manifest


def regenerate_subtitles(job_dir: Path, rerender: bool = True) -> str:
    """Rebuild subtitles.srt from storyboard timing markers + measured
    voice durations (manifest scenes). Raises on missing inputs.

    The final cue is extended to the end of the video: the animated
    renderer holds the last scene's frame (with its subtitle line) for
    a 1.0 s end tail, so a last cue that ends at the last scene's end
    sits ~1.0 s before the video end — a rounding artifact that trips
    QC's 1.0 s tolerance. Extending the last cue to the video end
    matches what is actually on screen; the cue text is unchanged.
    The extension lives in generate_from_scenes (video_duration=...),
    so first-pass generation and this correction share one
    implementation.

    Rewriting the .srt alone does not change what the viewer sees:
    stock jobs burn the SRT into the video at assembly and animated
    jobs draw subtitles per-frame from the storyboard. So, unless
    rerender=False, the video is re-rendered after the SRT is
    rewritten (which also refreshes the manifest) so the burned-in /
    drawn subtitles are refreshed. Pass rerender=False only when the
    caller has just re-rendered from the same subtitle source — e.g.
    resynthesize_line() on an animated job, where the burned-in text
    comes from the storyboard it already re-rendered with. For stock
    jobs the SRT *is* the burn-in source, so the re-render after the
    SRT rewrite must happen."""
    job_dir = Path(job_dir)
    storyboard = json.loads((job_dir / "storyboard.json").read_text(encoding="utf-8"))
    manifest = json.loads((job_dir / "manifest.json").read_text(encoding="utf-8"))
    by_n = {sc["n"]: sc for sc in storyboard["scenes"]}
    gen_scenes = []
    for msc in manifest["scenes"]:
        sc = by_n.get(msc["scene"], {})
        gen_scenes.append({
            "start_s": msc["start_s"],
            "voice_duration_s": msc["voice_duration_s"],
            "subtitle": msc["subtitle"],
            **({"sub2_at": sc["sub2_at"]} if sc.get("sub2_at") is not None else {}),
            **({"sub3_at": sc["sub3_at"]} if sc.get("sub3_at") is not None else {}),
        })
    video = job_dir / manifest["video"]["file"]
    video_duration = None
    if video.exists():
        try:
            video_duration = probe_duration(video)
        except (RuntimeError, ValueError):
            video_duration = None
    segments = generate_from_scenes(gen_scenes, video_duration=video_duration)
    write_srt(segments, job_dir / "subtitles.srt")
    if rerender:
        rerender_video(job_dir)
        refresh_manifest(job_dir)
        return (f"regenerated subtitles.srt ({len(segments)} cues) "
                "and re-rendered video.mp4 so the burned-in subtitles "
                "are refreshed")
    return f"regenerated subtitles.srt ({len(segments)} cues)"


def normalize_loudness(job_dir: Path) -> str:
    """Normalize the voiceover toward -16 dB mean volume (ffmpeg volume
    filter; duration is preserved), then re-mux the video so its audio
    track carries the normalised loudness. Raises if the voiceover is
    unreadable.

    Normalising the sidecar alone never reached the shipped video:
    the video's audio track is a separate mux of the sidecar made at
    render time. So after the sidecar is normalised it is muxed back
    into video.mp4 (video stream copied untouched, audio re-encoded
    to AAC), replacing the video, and the manifest is refreshed. Even
    when the sidecar is already at target (gain < 0.5 dB, no sidecar
    change), the video is still re-muxed from it, so the video's
    audio is guaranteed to be exactly the sidecar's audio."""
    job_dir = Path(job_dir)
    manifest = json.loads((job_dir / "manifest.json").read_text(encoding="utf-8"))
    voiceover = job_dir / manifest["voiceover"]["file"]
    video = job_dir / manifest["video"].get("file", "video.mp4")
    vd = volumedetect(str(voiceover))
    mean_db = vd["mean_volume_db"]
    gain = LOUDNESS_TARGET_DB - mean_db
    if abs(gain) >= 0.5:
        tmp = job_dir / "_voiceover-normalized.mp3"
        subprocess.run([media_bins.ffmpeg(), "-y", "-v", "error", "-i", str(voiceover),
                        "-af", f"volume={gain:.1f}dB", "-c:a", "libmp3lame",
                        str(tmp)], check=True)
        tmp.replace(voiceover)
        detail = (f"normalized voiceover {mean_db:.1f} dB -> target "
                  f"{LOUDNESS_TARGET_DB:.0f} dB (gain {gain:+.1f} dB)")
    else:
        detail = (f"voiceover already at {mean_db:.1f} dB "
                  f"(target {LOUDNESS_TARGET_DB:.0f} dB); no change")
    if not video.exists():
        raise RuntimeError(f"video file missing: {video.name}")
    tmp_video = job_dir / "_video-normalized.mp4"
    try:
        subprocess.run([media_bins.ffmpeg(), "-y", "-v", "error", "-i", str(video),
                        "-i", str(voiceover),
                        "-c:v", "copy", "-map", "0:v", "-map", "1:a",
                        "-c:a", "aac", str(tmp_video)], check=True)
    except BaseException:
        tmp_video.unlink(missing_ok=True)
        raise
    tmp_video.replace(video)
    refresh_manifest(job_dir)
    return detail + "; re-muxed video audio from the voiceover"


def rerender_video(job_dir: Path) -> str:
    """Re-render the video from the same storyboard + voice files, then
    refresh the manifest video fields. Style comes from the storyboard
    (visual_style) or defaults to whiteboard."""
    job_dir = Path(job_dir)
    manifest = json.loads((job_dir / "manifest.json").read_text(encoding="utf-8"))
    storyboard = json.loads((job_dir / "storyboard.json").read_text(encoding="utf-8"))
    style = storyboard.get("visual_style") or "whiteboard"
    if manifest.get("style") == "animated":
        from providers.registry import get_provider

        import providers.video  # noqa: F401 - registers renderers

        get_provider("video_renderer", "animated", style=style).render(
            job_dir / "storyboard.json", job_dir / "voice",
            job_dir / "video.mp4")
    elif manifest.get("style") == "stock":
        from providers.registry import get_provider

        import providers.video  # noqa: F401 - registers renderers

        get_provider("video_renderer", "stock").render(
            job_dir / "storyboard.json", job_dir / "voice",
            job_dir / "video.mp4")
    else:
        raise RuntimeError(f"unknown job style {manifest.get('style')!r}: cannot re-render")
    refresh_manifest(job_dir)
    return "re-rendered video.mp4 from the same storyboard + voice files"


def resynthesize_line(job_dir: Path, scene_n: int, config: dict | None = None) -> str:
    """Re-synthesize one scene's voice line (pronunciation fix path)
    with the configured TTS provider, then re-render + regenerate
    subtitles. The storyboard text is unchanged — only the TTS input
    changes, via config/pronunciation.json (MuseTTS applies it)."""
    from scripts.run_job import get_tts_provider, load_providers_config, scene_voice_text

    job_dir = Path(job_dir)
    storyboard = json.loads((job_dir / "storyboard.json").read_text(encoding="utf-8"))
    scene = next((sc for sc in storyboard["scenes"] if sc["n"] == scene_n), None)
    if scene is None:
        raise ValueError(f"no scene {scene_n} in storyboard")
    config = config or load_providers_config()
    provider = get_tts_provider(scene.get("speaker", "student"), config)
    out = job_dir / "voice" / f"scene{scene_n:02d}.mp3"
    provider.synthesize(scene_voice_text(scene), out)
    scene["dur"] = round(probe_duration(out), 3)
    (job_dir / "storyboard.json").write_text(
        json.dumps(storyboard, indent=2, ensure_ascii=False), encoding="utf-8")
    rerender_video(job_dir)
    # The re-render above already used the updated storyboard, so for
    # animated jobs — whose burned-in subtitles are drawn from the
    # storyboard — a second re-render inside regenerate_subtitles()
    # would reproduce the same video; skip it there. For stock jobs
    # the SRT *is* the burn-in source, and the re-render above burned
    # the OLD SRT, so the re-render after the SRT rewrite must happen.
    # Any other/unknown style defaults to re-rendering (safe).
    style = None
    try:
        style = json.loads((job_dir / "manifest.json").read_text(
            encoding="utf-8")).get("style")
    except (OSError, json.JSONDecodeError):
        style = None
    regenerate_subtitles(job_dir, rerender=(style != "animated"))
    refresh_manifest(job_dir)
    return f"re-synthesized scene {scene_n} voice line and re-rendered"


_FIX_FUNCTIONS = {
    "regenerate_subtitles": lambda job_dir, **kw: regenerate_subtitles(job_dir),
    "normalize_loudness": lambda job_dir, **kw: normalize_loudness(job_dir),
    "rerender_video": lambda job_dir, **kw: rerender_video(job_dir),
    "resynthesize_line": lambda job_dir, scene=None, **kw: resynthesize_line(
        job_dir, int(scene) if scene is not None else 1),
}


def _diagnose(failed_checks: list[dict]) -> list[dict]:
    """Map failed QC checks to allow-listed fixes (or escalation)."""
    plan = []
    for check in failed_checks:
        name = check["name"]
        if name in ALLOWED_FIXES:
            plan.append({"check": name, "fix": ALLOWED_FIXES[name],
                         "detail": check["detail"]})
        else:
            plan.append({"check": name, "fix": None,
                         "detail": check["detail"],
                         "escalate": f"no auto-fix exists for failed check {name!r}: {check['detail']}"})
    return plan


def correct_job(job_dir, max_attempts: int = MAX_ATTEMPTS,
                failures: list[dict] | None = None) -> dict:
    """Try to auto-fix a QC-failing job. Returns a report dict:
    {job, passed, attempts, fixes, escalated, diagnostic}.
    `failures` injects explicit non-QC failures, e.g.
    [{"kind": "pronunciation", "scene": 7}]."""
    job_dir = Path(job_dir)
    report: dict = {"job": job_dir.name, "passed": False, "attempts": 0,
                    "fixes": [], "escalated": False, "diagnostic": ""}
    history = _load_corrections(job_dir)
    fail_counts: dict[str, int] = {}
    for entry in history.get("fixes", []):
        if entry.get("outcome") == "failed":
            fail_counts[entry["fix"]] = fail_counts.get(entry["fix"], 0) + 1

    explicit = [{"check": "pronunciation", "fix": "resynthesize_line",
                 "detail": f"scene {f.get('scene')}", "scene": f.get("scene")}
                for f in (failures or []) if f.get("kind") == "pronunciation"]

    for attempt in range(1, max_attempts + 1):
        result = check_job(job_dir, write_review=False)
        if result["passed"] and not explicit:
            report["passed"] = True
            report["attempts"] = attempt - 1
            _save_corrections(job_dir, history)
            return report
        failed = [c for c in result["checks"] if c["status"] == "FAIL"]
        plan = _diagnose(failed) + list(explicit)
        fixable = [p for p in plan if p.get("fix")]
        escalations = [p for p in plan if not p.get("fix")]
        if escalations:
            report["escalated"] = True
            report["attempts"] = attempt - 1
            report["diagnostic"] = "; ".join(p["escalate"] for p in escalations)
            _log(job_dir, f"ESCALATED (no auto-fix): {report['diagnostic']}")
            _save_corrections(job_dir, history)
            return report
        if not fixable:
            report["escalated"] = True
            report["attempts"] = attempt - 1
            report["diagnostic"] = "QC failed but no fixable check was identified"
            _save_corrections(job_dir, history)
            return report
        report["attempts"] = attempt
        for step in fixable:
            fix = step["fix"]
            if fail_counts.get(fix, 0) >= MAX_FAILURES_BEFORE_ESCALATION:
                report["escalated"] = True
                report["diagnostic"] = (
                    f"fix {fix!r} for check {step['check']!r} has already failed "
                    f"{fail_counts[fix]} times — escalating with diagnostic: "
                    f"{step['detail']}")
                _log(job_dir, f"ESCALATED: {report['diagnostic']}")
                _save_corrections(job_dir, history)
                return report
            try:
                detail = _FIX_FUNCTIONS[fix](
                    job_dir, scene=step.get("scene"))
                entry = {"attempt": attempt, "check": step["check"], "fix": fix,
                         "outcome": "applied", "detail": detail}
                _log(job_dir, f"attempt {attempt}: {fix} for {step['check']} — {detail}")
                if step["check"] == "pronunciation":
                    explicit = [e for e in explicit
                                if e.get("scene") != step.get("scene")]
            except Exception as exc:  # noqa: BLE001 - a failed fix is data, not a crash
                fail_counts[fix] = fail_counts.get(fix, 0) + 1
                entry = {"attempt": attempt, "check": step["check"], "fix": fix,
                         "outcome": "failed", "detail": str(exc)}
                _log(job_dir, f"attempt {attempt}: {fix} for {step['check']} FAILED: {exc}")
                if fail_counts[fix] >= MAX_FAILURES_BEFORE_ESCALATION:
                    report["escalated"] = True
                    report["diagnostic"] = (
                        f"fix {fix!r} failed twice ({exc}) — escalating; "
                        f"QC detail: {step['detail']}")
                    history["fixes"].append(entry)
                    _save_corrections(job_dir, history)
                    return report
            history["fixes"].append(entry)
            report["fixes"].append(entry)
    result = check_job(job_dir, write_review=False)
    report["passed"] = bool(result["passed"])
    if explicit:
        # An explicit (non-QC) failure that was never fixed within the
        # attempt budget is an incomplete correction, even if QC itself
        # passes — the requested fix did not happen, so escalate rather
        # than report success.
        report["passed"] = False
        report["escalated"] = True
        report["diagnostic"] = (
            f"correction incomplete after {max_attempts} attempt(s): "
            + "; ".join(
                f"pronunciation fix for scene {e.get('scene')} did not succeed"
                for e in explicit))
        _log(job_dir, f"ESCALATED: {report['diagnostic']}")
    if not report["passed"] and not report["escalated"]:
        report["escalated"] = True
        report["diagnostic"] = (
            f"QC still failing after {max_attempts} correction attempts: "
            + "; ".join(f"{c['name']}: {c['detail']}"
                        for c in result["checks"] if c["status"] == "FAIL"))
        _log(job_dir, f"ESCALATED: {report['diagnostic']}")
    _save_corrections(job_dir, history)
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Auto-fix a QC-failing Reel job (allow-list only).")
    ap.add_argument("--job", required=True, help="job directory to correct")
    ap.add_argument("--max-attempts", type=int, default=MAX_ATTEMPTS)
    args = ap.parse_args(argv)
    report = correct_job(args.job, max_attempts=args.max_attempts)
    print(f"QC correction {report['job']}: "
          f"{'PASS' if report['passed'] else 'FAIL'} "
          f"after {report['attempts']} attempt(s)")
    for fix in report["fixes"]:
        print(f"  attempt {fix['attempt']}: {fix['fix']} ({fix['check']}) — {fix['outcome']}")
    if report["escalated"]:
        print(f"  ESCALATED: {report['diagnostic']}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
