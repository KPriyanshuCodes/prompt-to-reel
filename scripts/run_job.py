#!/usr/bin/env python3
"""Orchestrator for the Instagram Automation Agent Skill (Milestone 2).

Runs one Reel job end to end from a storyboard JSON:

  research/script (agent, produces storyboard.json)
    -> voice (Muse TTS, Hinglish, per scene)
    -> video (animated renderer, or stock assemble)
    -> subtitles (generated from measured voice durations)
    -> cover -> caption (linter must say READY, exactly one ask)
    -> QC (must pass) -> approval pack (manifest, status awaiting_approval)

Usage:
  python run.py --topic "5 AI tools for writing better essays" --style animated
                --storyboard storyboard.json
  python run.py --topic "5 AI tools for writing better essays" --style stock
                --storyboard storyboard.json

The storyboard is the research/script output: 10 scenes for the animated
style (same locked structure as the m2 Reel — hook, stake, promise, 5 tools,
payoff, CTA), each with bg, speaker, poses, sub lines and a demo template.
Narration is the subtitle lines joined (plus sub3 when present), unless a
scene carries an explicit "narration" field. The orchestrator never
hand-edits the renderer and never hand-generates voice files: every step
runs through the real provider / renderer / generator / linter / QC code.

No publishing happens here — M2 has no publisher. The finished job is left
in status "awaiting_approval" with approval null, for a human to review.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # project root (this file lives in scripts/)
sys.path.insert(0, str(ROOT))

from providers.registry import get_provider  # noqa: E402
from scripts.qc.check_job import check_job, record_qc_pass  # noqa: E402
from scripts.qc.correct import correct_job  # noqa: E402
from scripts.subtitles.generate import generate_from_scenes, write_srt  # noqa: E402
from scripts.video import animated  # noqa: E402
from scripts.video.cover import make_cover  # noqa: E402
from scripts import media_bins

# Importing the provider packages registers their implementations
# with the registry (providers/registry.py). Core code never imports
# a provider implementation directly — the registry is the only
# place that does (M7, §2.5, R3).
import providers.ai  # noqa: E402,F401
import providers.music  # noqa: E402,F401
import providers.storage  # noqa: E402,F401
import providers.tts  # noqa: E402,F401
import providers.video  # noqa: E402,F401

LEAD = animated.LEAD
PAUSE = animated.PAUSE


def slugify(topic: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", topic.lower()).strip("-")
    slug = re.sub(r"-+", "-", slug)
    return slug[:60].strip("-") or "reel"


def load_providers_config() -> dict:
    """Minimal flat YAML reader for config/providers.yaml (no PyYAML needed)."""
    path = ROOT / "config" / "providers.yaml"
    config: dict = {}
    if not path.exists():
        return config
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, _, value = line.partition(":")
        config[key.strip()] = value.strip().strip("\"'")
    return config


def load_dotenv(root: Path = ROOT) -> None:
    """Load ROOT/.env into os.environ (existing env vars win).

    The Sarvam/ElevenLabs providers read their key from the
    environment, and the docs tell users to put it in the local .env —
    without this, a key in .env was never seen by a run."""
    env_path = root / ".env"
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip().strip("\"'")
            if key and value:
                os.environ.setdefault(key, value)


_TTS_KEY_ENV = {"sarvam": "SARVAM_API_KEY",
                "elevenlabs": "ELEVENLABS_API_KEY"}
_fallback_warned: set[str] = set()


def get_tts_provider(role: str, config: dict):
    """TTS provider for a role, per config (default: sarvam).

    A fresh user has no API key, so when the configured provider
    needs one and none is set (environment or .env), fall back to
    the free offline Kokoro Hindi voices with a clear warning —
    generating a Reel must work with zero accounts and zero errors.
    Selection goes through the provider registry (M7, R3); this
    function stays the single TTS selection point (frozen contract)."""
    load_dotenv()
    name = config.get("tts", "sarvam")
    key_env = _TTS_KEY_ENV.get(name)
    if key_env and not os.environ.get(key_env):
        if name not in _fallback_warned:
            _fallback_warned.add(name)
            print(f"WARNING: tts={name} needs {key_env}, which is not "
                  "set — using the free offline Kokoro Hindi voices "
                  "instead (no key, no credits). Set "
                  f"{key_env} in .env to use {name}.",
                  file=sys.stderr, flush=True)
        name = "kokoro"
    return get_provider("tts", name, role=role)


def get_ai_provider(config: dict):
    """Content-generation provider per config (default: template)."""
    return get_provider("ai", config.get("ai", "template"))


def get_video_renderer(style: str, config: dict, visual_style: str | None = None):
    """Video renderer per job style (animated | stock), via the registry."""
    if style == "animated":
        return get_provider("video_renderer", "animated",
                            style=visual_style or config.get("visual_style", "whiteboard"))
    if style == "stock":
        return get_provider("video_renderer", "stock",
                            video_source=config.get("video", "local_stock"))
    raise ValueError(f"unknown style {style!r} (animated | stock)")


def get_music_provider(config: dict):
    """Music provider per config (default: none — voice only).

    ``local_bgm`` takes the optional track name from
    ``music_track`` in config/providers.yaml (a filename under
    assets/music/); an empty value means "first track found there".
    """
    name = config.get("music", "none")
    if name == "local_bgm":
        return get_provider("music", name,
                            track=config.get("music_track") or None)
    return get_provider("music", name)


def _apply_bgm(job_dir: Path, config: dict, log) -> bool:
    """Mix the configured background music underneath the voiceover
    and re-mux the finished video with the mixed audio.

    Called once, after the video is rendered and before the manifest
    is built (so the manifest's voiceover duration/SHA describe the
    mixed audio). ``music: none`` is a no-op and returns False; with
    no track in assets/music/ ``local_bgm`` is also a no-op. The
    video stream is copied untouched (``-c:v copy``) — only the audio
    track is replaced, and it has the same length as the voiceover,
    so QC's voiceover/video duration check is unaffected.
    """
    provider = get_music_provider(config)
    track = provider.get_track()
    if track is None:
        return False
    voiceover = job_dir / "voiceover-full.mp3"
    video = job_dir / "video.mp4"
    if not voiceover.exists() or not video.exists():
        return False
    log(f"background music: mixing {track.name} at -28 dB, 1.5 s fade-out...")
    provider.mix_with_voiceover(voiceover)
    tmp_video = job_dir / "_video-bgm.mp4"
    try:
        subprocess.run(
            [media_bins.ffmpeg(), "-y", "-v", "error",
             "-i", str(video), "-i", str(voiceover),
             "-map", "0:v", "-map", "1:a",
             "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
             "-shortest", str(tmp_video)],
            check=True)
        os.replace(tmp_video, video)
    except BaseException:
        tmp_video.unlink(missing_ok=True)
        raise
    log("background music: mixed")
    return True


def get_storage_provider(config: dict):
    """Storage provider per config (default: b2)."""
    name = config.get("storage", "b2")
    if name == "local":
        return get_provider("storage", "local",
                            root_dir=config.get("storage_root_dir"),
                            public_base_url=config.get("storage_public_base_url"))
    return get_provider("storage", name)


def _checkpoint(slug: str, step: str, status: str, state_db=None, detail=None) -> None:
    """Record a job step in the state registry (M7 resume, §2.6).
    Checkpointing never breaks a job: any failure here is swallowed."""
    try:
        from scripts import state as state_mod

        db = Path(state_db) if state_db else state_mod.DEFAULT_DB
        conn = state_mod.init_db(db)
        try:
            state_mod.record_step(conn, slug, step, status, detail=detail)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - checkpoints are best-effort
        pass


def _completed_steps(slug: str, state_db=None) -> set:
    """Steps recorded as completed for a job (resume source of truth)."""
    try:
        from scripts import state as state_mod

        db = Path(state_db) if state_db else state_mod.DEFAULT_DB
        if not db.exists():
            return set()
        conn = state_mod.init_db(db)
        try:
            rows = conn.execute(
                "SELECT step FROM job_steps WHERE job_slug = ? AND status = 'completed'",
                (slug,)).fetchall()
            return {r[0] for r in rows}
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - no checkpoint data means no resume
        return set()


def scene_narration(scene: dict) -> str:
    if scene.get("narration"):
        return str(scene["narration"]).strip()
    lines = list(scene.get("sub") or [])
    if scene.get("sub3"):
        lines = lines + [str(scene["sub3"])]
    return " ".join(str(line).strip() for line in lines if str(line).strip())


def scene_voice_text(scene: dict) -> str:
    """The text actually spoken for a scene — what the TTS provider
    synthesises. An optional per-scene ``tts_text`` wins: it lets a
    provider that handles mixed scripts (e.g. Sarvam Bulbul, which
    reads Devanagari Hindi + Latin English words in one utterance)
    speak text the screen never shows. Everything else — subtitles
    (``scene_subtitle``), whiteboard text, caption, hook score and
    script.md — still comes from ``scene_narration`` (Roman Hinglish),
    so a ``tts_text`` never leaks Devanagari onto the screen.
    """
    if scene.get("tts_text") and str(scene["tts_text"]).strip():
        return str(scene["tts_text"]).strip()
    return scene_narration(scene)


def scene_subtitle(scene: dict) -> str:
    lines = list(scene.get("sub") or [])
    if scene.get("sub3"):
        lines = lines + [str(scene["sub3"])]
    return " / ".join(str(line).strip() for line in lines if str(line).strip())


def probe_duration(path: Path) -> float:
    return animated.probe_duration(str(path))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_caption(storyboard: dict, topic: str) -> str:
    """Caption from the storyboard: hook + tool lines + ONE ask + hashtags.

    The template provider (and hand-authored storyboards) may carry a
    pre-built ``caption`` with the domain-appropriate ask; use it
    verbatim so a non-student Reel never gets the study-session ask.
    Otherwise build from the scenes (legacy storyboards without a
    caption key keep the previous behaviour).
    """
    if storyboard.get("caption"):
        return storyboard["caption"]
    scenes = storyboard["scenes"]
    hook = scene_narration(scenes[0])
    tool_scenes = [s for s in scenes if s.get("tool")]
    lines = [f"{topic}", "", hook, ""]
    for s in tool_scenes:
        narration = scene_narration(s)
        # The narration usually starts with the tool name ("ChatGPT — ...");
        # don't print it twice.
        prefix = f"{s['tool']} — "
        if narration.startswith(prefix):
            narration = narration[len(prefix):]
        lines.append(f"• {s['tool']} — {narration}")
    lines += ["", "Save this for your next study session.", ""]
    hashtags = storyboard.get("hashtags") or [
        "#AITools", "#Students", "#StudyTips", "#StudyWithMe", "#EdTech"]
    lines.append(" ".join(hashtags))
    return "\n".join(lines) + "\n"


def check_caption(caption: str) -> None:
    """The caption linter must return READY with exactly one ask."""
    import importlib.util
    path = ROOT / "skills" / "instagram_write_caption" / "scripts" / "caption.py"
    spec = importlib.util.spec_from_file_location("caption_linter", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result = module.analyse(caption)
    if result.get("verdict") != "READY" or len(result.get("asks", [])) != 1:
        raise RuntimeError(
            f"caption linter verdict {result.get('verdict')}, "
            f"asks {result.get('asks')}: caption is not READY with one ask")


def score_hook(hook: str, log) -> None:
    """Score the hook with the project's hook scorer (log-only: Hinglish
    hooks are scored against an English-trained model, so a low score is a
    warning, not a job failure)."""
    try:
        sys.path.insert(0, str(ROOT / "skills" / "instagram_generate_reel" / "scripts"))
        import hookscore
        results, overall, verdict, flags = hookscore.run(hook)
        log(f"hook score {overall:.1f} ({verdict})" + (f" flags: {flags}" if flags else ""))
    except Exception as exc:  # noqa: BLE001 - hook scoring must never break a job
        log(f"hook scoring unavailable: {exc}")


def build_manifest(job_slug: str, topic: str, style: str, video: Path,
                   voiceover: Path, scenes: list[dict], files: list[str]) -> dict:
    return {
        "job": job_slug,
        "version": 1,
        "topic": topic,
        "style": style,
        "status": "awaiting_approval",
        "approval": None,
        "video": {
            "file": video.name,
            "duration_s": round(probe_duration(video), 3),
            "resolution": "1080x1920",
            "fps": 30,
            "codec": "H.264 + AAC",
            "size_bytes": video.stat().st_size,
            "sha256": sha256_file(video),
        },
        "voiceover": {
            "file": voiceover.name,
            "duration_s": round(probe_duration(voiceover), 3),
        },
        "scenes": scenes,
        "files": files,
        "published": False,
    }


def run_animated(job_dir: Path, storyboard: dict, config: dict, log,
                 visual_style: str = "whiteboard", skip_voice: bool = False,
                 skip_render: bool = False) -> dict:
    """Voice -> render -> subtitles. Returns manifest scene entries."""
    scenes = storyboard["scenes"]
    voice_dir = job_dir / "voice"
    voice_dir.mkdir(parents=True, exist_ok=True)

    tts_cache: dict[str, object] = {}
    for sc in scenes:
        role = sc.get("speaker", "student")
        if role not in tts_cache:
            tts_cache[role] = get_tts_provider(role, config)
        narration = scene_voice_text(sc)
        if not narration:
            raise ValueError(f"scene {sc.get('n')}: no narration text")
        out = voice_dir / f"scene{sc['n']:02d}.mp3"
        if skip_voice and out.exists():
            log(f"voice scene {sc['n']} ({role}): skipped (resume, file exists)")
            sc["dur"] = round(probe_duration(out), 3)
            continue
        log(f"voice scene {sc['n']} ({role}): {narration[:60]}...")
        tts_cache[role].synthesize(narration, out)
        sc["dur"] = round(probe_duration(out), 3)
        # Rescale the subtitle timing markers to the measured voice length:
        # sub2_at/sub3_at were estimated against est_dur, and the real
        # narration can run faster or slower.
        est = sc.get("est_dur")
        if est and est > 0:
            factor = sc["dur"] / float(est)
            for key in ("sub2_at", "sub3_at"):
                if sc.get(key) is not None:
                    sc[key] = round(float(sc[key]) * factor, 3)
        log(f"  -> {out.name} {sc['dur']}s")

    storyboard_path = job_dir / "storyboard.json"
    storyboard["visual_style"] = visual_style
    storyboard_path.write_text(json.dumps(storyboard, indent=2, ensure_ascii=False),
                               encoding="utf-8")
    if skip_render and (job_dir / "video.mp4").exists():
        log("render animated video: skipped (resume, video exists)")
    else:
        log(f"render animated video ({len(scenes)} scenes, style {visual_style})...")
        renderer = get_video_renderer("animated", config, visual_style)
        # Stage per-frame PNGs inside the job dir (persistent disk), not
        # in /tmp: on this VM /tmp is a 512 MB tmpfs and a 10-scene
        # 1080x1920 render writes ~1,700 PNGs — enough to fill it and
        # crash the render with Errno 28 (seen on m7-verify-revision).
        frames_dir = job_dir / "frames"
        try:
            renderer.render(str(storyboard_path), str(voice_dir),
                            str(job_dir / "video.mp4"), frames_dir=frames_dir)
        finally:
            shutil.rmtree(frames_dir, ignore_errors=True)

    # Subtitles from measured voice durations (original subtitle text).
    starts: list[float] = []
    cursor = LEAD
    manifest_scenes = []
    gen_scenes = []
    for i, sc in enumerate(scenes):
        start = cursor
        starts.append(start)
        cursor = start + sc["dur"] + (PAUSE if i < len(scenes) - 1 else 0)
        gen_scenes.append({
            "start_s": start,
            "voice_duration_s": sc["dur"],
            "subtitle": scene_subtitle(sc),
            **({"sub3_at": sc["sub3_at"]} if sc.get("sub3_at") is not None else {}),
            **({"sub2_at": sc["sub2_at"]} if sc.get("sub2_at") is not None else {}),
        })
        manifest_scenes.append({
            "scene": sc["n"],
            "speaker": sc.get("speaker"),
            "voice_name": ("Plucky Trombone" if sc.get("speaker") == "student"
                           else "Attentive Key"),
            "start_s": round(start, 3),
            "voice_duration_s": sc["dur"],
            "subtitle": scene_subtitle(sc),
        })
    segments = generate_from_scenes(gen_scenes,
                                    video_duration=_video_duration(job_dir, log))
    write_srt(segments, job_dir / "subtitles.srt")
    log(f"subtitles: {len(segments)} cues")
    return manifest_scenes


def _video_duration(job_dir: Path, log) -> float | None:
    """Probed duration of the rendered video, for subtitle end-clamping.

    The animated renderer holds the last scene for a 1.0 s end tail, so
    the last subtitle cue must run to the video end (see
    scripts/subtitles/generate.py). Returns None (no clamping) if the
    video cannot be probed yet — e.g. the stock path, where subtitles
    are generated before the render.
    """
    video = job_dir / "video.mp4"
    if not video.exists():
        return None
    try:
        return probe_duration(video)
    except Exception as exc:  # noqa: BLE001 - a probe failure must not break the job
        log(f"warning: could not probe video duration for subtitles: {exc}")
        return None


def run_stock(job_dir: Path, storyboard: dict, config: dict, log,
              skip_voice: bool = False, skip_render: bool = False) -> dict:
    """Voice per scene -> assemble stock clips -> subtitles."""
    scenes = storyboard["scenes"]
    voice_dir = job_dir / "voice"
    voice_dir.mkdir(parents=True, exist_ok=True)
    topic = storyboard.get("topic", "")

    tts_cache: dict[str, object] = {}
    durations: list[float] = []
    for sc in scenes:
        role = sc.get("speaker", "student")
        if role not in tts_cache:
            tts_cache[role] = get_tts_provider(role, config)
        narration = scene_voice_text(sc)
        out = voice_dir / f"scene{sc['n']:02d}.mp3"
        if skip_voice and out.exists():
            log(f"voice scene {sc['n']} ({role}): skipped (resume, file exists)")
            sc["dur"] = round(probe_duration(out), 3)
            durations.append(sc["dur"])
            continue
        log(f"voice scene {sc['n']} ({role}): {narration[:60]}...")
        tts_cache[role].synthesize(narration, out)
        sc["dur"] = round(probe_duration(out), 3)
        durations.append(sc["dur"])
        log(f"  -> {out.name} {sc['dur']}s")

    # One voiceover file: the scene files joined back to back (no pauses —
    # the stock video's total length is the sum of the scene durations, and
    # QC requires voiceover and video durations to agree within 1 s).
    voiceover = job_dir / "voiceover-full.mp3"
    _join_audio([voice_dir / f"scene{sc['n']:02d}.mp3" for sc in scenes],
                voiceover, job_dir, pause=0.0)

    log("assemble stock video...")
    # Subtitles from measured durations (before the renderer: assemble
    # burns them in).
    starts: list[float] = []
    cursor = 0.0
    manifest_scenes = []
    gen_scenes = []
    for sc in scenes:
        starts.append(cursor)
        cursor += sc["dur"]
        gen_scenes.append({
            "start_s": starts[-1],
            "voice_duration_s": sc["dur"],
            "subtitle": scene_subtitle(sc),
        })
        manifest_scenes.append({
            "scene": sc["n"],
            "speaker": sc.get("speaker"),
            "start_s": round(starts[-1], 3),
            "voice_duration_s": sc["dur"],
            "subtitle": scene_subtitle(sc),
        })
    # The stock video's length is the voiceover length (scene durations
    # joined with no pauses), so the last cue already ends at the video
    # end; passing the expected duration makes that explicit and guards
    # against rounding the last cue short (see generate_from_scenes).
    segments = generate_from_scenes(
        gen_scenes, lead=0.0, pause=0.0,
        video_duration=sum(sc["dur"] for sc in scenes))
    write_srt(segments, job_dir / "subtitles.srt")
    log(f"subtitles: {len(segments)} cues")

    # The stock renderer needs the storyboard (with measured durations)
    # in the job folder before it runs — same file the animated path writes.
    (job_dir / "storyboard.json").write_text(
        json.dumps(storyboard, indent=2, ensure_ascii=False), encoding="utf-8")
    if skip_render and (job_dir / "video.mp4").exists():
        log("assemble stock video: skipped (resume, video exists)")
    else:
        renderer = get_video_renderer("stock", config)
        renderer.render(str(job_dir / "storyboard.json"), str(voice_dir),
                        str(job_dir / "video.mp4"))
    return manifest_scenes


def _join_audio(files: list[Path], out: Path, job_dir: Path, pause: float = PAUSE) -> Path:
    """Concatenate scene MP3s with `pause` seconds of silence between scenes."""
    if pause > 0:
        silence = job_dir / "_silence.mp3"
        subprocess.run([media_bins.ffmpeg(), "-y", "-v", "error", "-f", "lavfi", "-i",
                        "anullsrc=r=44100:cl=stereo", "-t", str(pause),
                        "-q:a", "9", "-acodec", "libmp3lame", str(silence)],
                       check=True)
    lst = job_dir / "_audio_list.txt"
    with open(lst, "w", encoding="utf-8") as f:
        for i, p in enumerate(files):
            f.write(f"file '{Path(p).as_posix()}'\n")
            if pause > 0 and i < len(files) - 1:
                f.write(f"file '{silence.as_posix()}'\n")
    subprocess.run([media_bins.ffmpeg(), "-y", "-v", "error", "-f", "concat", "-safe", "0",
                    "-i", str(lst), "-c:a", "libmp3lame", str(out)], check=True)
    lst.unlink(missing_ok=True)
    if pause > 0:
        silence.unlink(missing_ok=True)
    return out


def _final_qc(job_dir: Path, log) -> dict:
    """Run QC once, with write_review=True so review.md is written.

    The manifest lists only files that already exist at this point
    (see run_job: review.md and run.log are added to it only AFTER QC
    passes, once they exist), so the manifest check can no longer fail
    on files that QC itself has not written yet. There is no second
    pass: the first QC result is the verdict, and auto-correction (in
    run_job) re-runs this same function after fixing.
    """
    result = check_job(job_dir, write_review=True)
    for c in result["checks"]:
        log(f"QC {c['status']:<4} {c['name']:<10} {c['detail']}")
    return result


def _run_options(config: dict) -> dict:
    """M7 run options — all from config/providers.yaml, with REEL_*
    environment overrides for the CLI / tests.

    The frozen run_job() signature (docs/interfaces/core-engine.md §1)
    takes no options, so options travel through config + storyboard,
    never through parameters:
    - ``visual_style``: config key (default whiteboard); a storyboard
      may also carry a ``visual_style`` field, which wins.
    - ``ai``: AI provider name (default template).
    - ``resume``: config ``resume: true`` or REEL_RESUME=1 — resume
      from the last completed checkpoint.
    - ``state_db``: config ``state_db`` or REEL_STATE_DB — state DB path.
    - ``qc_auto_correct``: config (default true); REEL_NO_AUTO_CORRECT=1
      disables QC auto-correction.
    """
    import os

    return {
        "visual_style": config.get("visual_style", "whiteboard"),
        "ai": config.get("ai", "template"),
        "resume": (config.get("resume", "false").lower() == "true"
                   or os.environ.get("REEL_RESUME") == "1"),
        "state_db": config.get("state_db") or os.environ.get("REEL_STATE_DB") or None,
        "auto_correct": (config.get("qc_auto_correct", "true").lower() != "false"
                         and os.environ.get("REEL_NO_AUTO_CORRECT") != "1"),
    }


def run_job(topic: str, style: str, storyboard_path, job_dir) -> dict:
    """Run one job. Returns the manifest dict. Raises on any step failure.

    FROZEN signature (docs/interfaces/core-engine.md §1, pinned by
    tests/test_interfaces.py): exactly (topic, style, storyboard_path,
    job_dir). Nothing about this signature may change without the
    contract-change process.

    ``storyboard_path`` may be None: the AI provider (config ``ai``,
    default ``template``) then generates the storyboard from the topic —
    the fully automated pipeline (R1). Visual style comes from the
    storyboard's ``visual_style`` field or config ``visual_style``.
    Resume / QC auto-correction / state DB come from config keys
    (``resume``, ``qc_auto_correct``, ``state_db``) or REEL_* env
    overrides — see _run_options(). With resume on, the job re-runs
    from the last completed checkpoint in the state registry:
    completed idempotent steps are skipped, partial outputs of
    incomplete steps are discarded and re-rendered, never stitched.
    """
    job_dir = Path(job_dir)
    job_dir.mkdir(parents=True, exist_ok=True)
    log_lines: list[str] = []
    started = time.time()

    def log(msg: str) -> None:
        line = f"[{time.time() - started:7.1f}s] {msg}"
        print(line, flush=True)
        log_lines.append(line)

    config = load_providers_config()
    opts = _run_options(config)
    resume = opts["resume"]
    state_db = opts["state_db"]
    auto_correct = opts["auto_correct"]
    visual_style = opts["visual_style"]
    log(f"job {job_dir.name} | topic: {topic} | style: {style} | "
        f"visual_style: {visual_style} | tts: {config.get('tts')}")
    slug = job_dir.name
    completed = _completed_steps(slug, state_db) if resume else set()
    if resume:
        log(f"resume: completed steps in registry: {sorted(completed) or 'none'}")
        # Partial outputs of incomplete steps are discarded, never stitched.
        if "voice" not in completed:
            for old in (job_dir / "voice").glob("scene*.mp3"):
                old.unlink()
        if "render" not in completed and (job_dir / "video.mp4").exists():
            (job_dir / "video.mp4").unlink()

    if storyboard_path is None:
        provider = get_provider("ai", opts["ai"])
        log(f"generating storyboard with AI provider {provider.name()}...")
        storyboard = provider.generate_storyboard(topic)
        storyboard_path = job_dir / "storyboard.json"
        storyboard_path.write_text(json.dumps(storyboard, indent=2, ensure_ascii=False),
                                   encoding="utf-8")
    else:
        storyboard_path = Path(storyboard_path)
        storyboard = json.loads(storyboard_path.read_text(encoding="utf-8"))
    if storyboard.get("topic") and storyboard["topic"] != topic:
        log(f"WARNING: storyboard topic {storyboard['topic']!r} != --topic {topic!r}; using --topic")
    storyboard["topic"] = topic
    # A storyboard may carry its own visual_style field; it wins over config.
    visual_style = storyboard.get("visual_style") or visual_style
    if not storyboard.get("scenes"):
        raise ValueError("storyboard has no scenes")
    _checkpoint(slug, "research", "completed", state_db)
    if style == "animated":
        animated.load_storyboard(str(storyboard_path))
    score_hook(scene_narration(storyboard["scenes"][0]), log)

    skip_voice = resume and "voice" in completed and bool(
        list((job_dir / "voice").glob("scene*.mp3")))
    skip_render = resume and "render" in completed and (job_dir / "video.mp4").exists()
    try:
        if style == "animated":
            manifest_scenes = run_animated(job_dir, storyboard, config, log,
                                           visual_style=visual_style,
                                           skip_voice=skip_voice,
                                           skip_render=skip_render)
        elif style == "stock":
            manifest_scenes = run_stock(job_dir, storyboard, config, log,
                                        skip_voice=skip_voice,
                                        skip_render=skip_render)
        else:
            raise ValueError(f"unknown style {style!r} (animated | stock)")
    except Exception:
        _checkpoint(slug, "voice" if not skip_voice else "render", "failed", state_db)
        raise
    # Background music (opt-in): mix once, after the render, and only
    # when this run actually rendered — a resumed job whose video
    # already exists keeps its already-mixed audio.
    if not skip_render:
        _apply_bgm(job_dir, config, log)
    _checkpoint(slug, "voice", "completed", state_db)
    _checkpoint(slug, "render", "completed", state_db)

    video = job_dir / "video.mp4"
    voiceover = job_dir / "voiceover-full.mp3"
    if not video.exists():
        raise RuntimeError("video.mp4 was not produced")
    if not voiceover.exists():
        raise RuntimeError("voiceover-full.mp3 was not produced")

    title = storyboard.get("title") or topic
    log("cover...")
    make_cover(title, subtitle=topic, out=str(job_dir / "cover.png"))

    log("caption...")
    caption = build_caption(storyboard, topic)
    (job_dir / "caption.txt").write_text(caption, encoding="utf-8")
    check_caption(caption)
    log("caption linter: READY, one ask")

    (job_dir / "script.md").write_text(
        f"# {topic}\n\n" + "\n\n".join(
            f"## Scene {sc['n']}\n{scene_narration(sc)}" for sc in storyboard["scenes"]),
        encoding="utf-8")

    # The manifest lists ONLY files that exist right now: review.md is
    # written by QC and run.log at the end of the job, so neither is
    # listed until it exists (they are appended below, after QC passes).
    # Listing a file before it exists made the first QC pass fail on the
    # manifest for missing files — a sequencing artifact, not a real
    # defect — and hid the true QC verdict behind a re-run.
    files = ["video.mp4", "voiceover-full.mp3", "subtitles.srt", "cover.png",
             "caption.txt", "script.md", "storyboard.json", "manifest.json"]
    manifest = build_manifest(job_dir.name, topic, style, video, voiceover,
                              manifest_scenes, files)
    (job_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        from scripts import state as state_mod

        conn = state_mod.init_db(Path(state_db) if state_db else state_mod.DEFAULT_DB)
        try:
            state_mod.register_job(conn, manifest, job_dir / "manifest.json")
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - registry is derived state, never breaks a job
        pass

    log("QC...")
    result = _final_qc(job_dir, log)
    if not result["passed"] and auto_correct:
        log("QC failed — running auto-correction (allow-list only, max 3 attempts)...")
        report = correct_job(job_dir)
        for fix in report["fixes"]:
            log(f"QC fix attempt {fix['attempt']}: {fix['fix']} — {fix['outcome']}: {fix['detail']}")
        if report["passed"]:
            log("QC auto-correction succeeded — re-verifying QC")
            result = _final_qc(job_dir, log)
        else:
            _checkpoint(slug, "qc", "failed", state_db, detail=report["diagnostic"])
            raise RuntimeError(
                f"QC FAILED after auto-correction — {report['diagnostic']}. "
                "See review.md in the job directory")
    if not result["passed"]:
        _checkpoint(slug, "qc", "failed", state_db)
        raise RuntimeError("QC FAILED — see review.md in the job directory")
    _checkpoint(slug, "qc", "completed", state_db)

    # QC passed, so review.md now exists (QC wrote it) and run.log can
    # be written: only now are they added to the manifest, keeping it
    # accurate at every point — it never lists a file that does not exist.
    # Re-read the manifest from disk FIRST: a QC auto-correction may
    # have re-rendered the video, and correct_job's refresh_manifest()
    # updated the video SHA/size/duration on disk — writing back the
    # in-memory manifest built pre-QC would clobber those refreshed
    # values with the stale ones.
    (job_dir / "run.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")
    manifest = json.loads((job_dir / "manifest.json").read_text(encoding="utf-8"))
    for extra in ("review.md", "run.log"):
        if extra not in manifest["files"]:
            manifest["files"] = manifest["files"] + [extra]
    (job_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    # Record the QC verdict in the same manifest re-write: the publish
    # gate re-verifies this record (video SHA + timestamp + checks)
    # instead of trusting status alone. record_qc_pass() hashes the
    # actual video file on disk and writes the manifest atomically.
    manifest["qc"] = record_qc_pass(job_dir, result)

    log(f"done in {time.time() - started:.1f}s — status awaiting_approval, NOT published")
    (job_dir / "run.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")
    return manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run one Instagram Reel job end to end.")
    ap.add_argument("--topic", required=True)
    ap.add_argument("--style", choices=["animated", "stock"], default="animated")
    ap.add_argument("--storyboard", default=None,
                    help="storyboard JSON file (omit to generate it with the "
                         "AI provider from config/providers.yaml)")
    ap.add_argument("--job-dir", default=None,
                    help="job directory (default output/jobs/<slug>)")
    ap.add_argument("--slug", default=None, help="job slug (default from topic)")
    # Visual style / AI provider are config + storyboard options (see
    # _run_options): --visual-style would need a run_job parameter, and
    # the run_job signature is FROZEN. Set visual_style in
    # config/providers.yaml or in the storyboard's visual_style field.
    ap.add_argument("--resume", action="store_true",
                    help="resume from the last completed checkpoint "
                         "(sets REEL_RESUME=1 for this run)")
    ap.add_argument("--state-db", default=None,
                    help="state DB path (sets REEL_STATE_DB for this run)")
    ap.add_argument("--no-auto-correct", action="store_true",
                    help="disable QC auto-correction (fail on first QC failure)")
    args = ap.parse_args(argv)

    slug = args.slug or slugify(args.topic)
    job_dir = Path(args.job_dir) if args.job_dir else ROOT / "output" / "jobs" / slug
    if args.resume:
        os.environ["REEL_RESUME"] = "1"
    if args.state_db:
        os.environ["REEL_STATE_DB"] = args.state_db
    if args.no_auto_correct:
        os.environ["REEL_NO_AUTO_CORRECT"] = "1"
    try:
        manifest = run_job(args.topic, args.style,
                           Path(args.storyboard) if args.storyboard else None,
                           job_dir)
    except (ValueError, FileNotFoundError, RuntimeError,
            subprocess.CalledProcessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"job complete: {job_dir / 'video.mp4'}")
    print(f"  duration {manifest['video']['duration_s']}s, "
          f"SHA-256 {manifest['video']['sha256'][:16]}...")
    print("  status awaiting_approval — NOT published")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
