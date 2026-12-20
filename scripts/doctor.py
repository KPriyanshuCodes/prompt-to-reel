"""Diagnostics — `doctor` (M7, WS-A, §2.1).

One command that verifies the whole chain on any machine: Python,
FFmpeg, TTS voices, config, styles, skills, fonts, Antigravity skills,
Claude Code skills, Codex skills, B2/token presence, disk space. Each check is PASS /
FAIL / WARN with the exact fix. Runs at install, after upgrades, and on
demand. It never prints a secret value, never makes a live Meta/B2 call
unless --live is given, and never publishes anything.

Claude Code is an optional host (Priyanshu's decision, 2026-11-19):
installing its skills needs no Anthropic access, but invoking Claude
Code needs the user's own eligible Anthropic access (a Claude
subscription). No subscription, API key, or billing setup is ever
required by this project, and Claude Code is never a blocker.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Host paths and font constants live in scripts/host_paths.py — the
# single source of truth shared with scripts/install.py (they used
# to be hand-synced copies here). The names below are re-exported so
# existing imports (``doctor_mod.FONT_FILES`` etc.) keep working.
from scripts.host_paths import (  # noqa: E402
    ANTIGRAVITY_CLI_PATH,
    ANTIGRAVITY_LEGACY_SKILLS_DIR,
    ANTIGRAVITY_PLUGIN_SKILLS_DIR,
    ANTIGRAVITY_PLUGINS_DIR,
    ANTIGRAVITY_SKILLS_DIR,
    CLAUDE_CODE_SKILLS_DIR,
    CODEX_SKILLS_DIR,
    FONT_DIR,
    FONT_NAMES,
)

# Filenames only — the form this module checks (presence only); the
# download URLs and SHA-256 hashes live in host_paths.FONT_FILES.
FONT_FILES = FONT_NAMES

MIN_PYTHON = (3, 11)
MIN_FREE_DISK_BYTES = 1_000_000_000


def _check(name, status, detail, fix=""):
    return {"name": name, "status": status, "detail": detail, "fix": fix}


def check_python() -> dict:
    v = sys.version_info
    if (v.major, v.minor) >= MIN_PYTHON:
        return _check("python", "PASS", f"Python {v.major}.{v.minor}.{v.micro}")
    return _check("python", "FAIL", f"Python {v.major}.{v.minor} (need 3.11+)",
                  "Install Python 3.11+ from python.org and re-run install.py")


def _which_or_path(cmd: str, env_path: str | None = None):
    if env_path and Path(env_path).is_file():
        return env_path
    return shutil.which(cmd)


def check_ffmpeg() -> dict:
    """ffmpeg/ffprobe via the shared resolver (scripts/media_bins.py):
    system PATH first, then the bootstrapper's .tools/ffmpeg/, then
    static-ffmpeg. probe() never downloads, so this check never
    triggers a download — a static-ffmpeg install whose binaries are
    not yet fetched still passes, with the download noted.
    """
    from scripts import media_bins

    probe = media_bins.probe()
    ffmpeg, ffprobe = probe["ffmpeg"], probe["ffprobe"]
    if ffmpeg.path is None or ffprobe.path is None:
        if "static-ffmpeg" in (ffmpeg.source, ffprobe.source):
            return _check(
                "ffmpeg", "PASS",
                "ffmpeg/ffprobe via static-ffmpeg (binaries download "
                "automatically on first use)",
                "Or run scripts/fetch_ffmpeg.py to fetch them now into "
                ".tools/ffmpeg/")
        missing = [name for name, res in probe.items()
                   if res.path is None]
        return _check(
            "ffmpeg", "FAIL",
            f"{', '.join(missing)} not found: not on PATH, not in "
            ".tools/ffmpeg/, static-ffmpeg not installed",
            "Run the zero-touch bootstrap (scripts/bootstrap.sh on "
            "macOS/Linux, scripts/bootstrap.ps1 on Windows) — it "
            "fetches ffmpeg automatically — or install ffmpeg on PATH")
    proc = subprocess.run([ffmpeg.path, "-version"],
                          capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    first = proc.stdout.splitlines()[0] if proc.stdout else "ffmpeg"
    source = ffmpeg.source
    detail = f"{first} (source: {source})" if source != "system" else first
    return _check("ffmpeg", "PASS", detail)


def _active_tts_provider(root: Path = ROOT) -> str:
    """The TTS provider selected in config/providers.yaml."""
    from scripts.yaml_lite import load_flat_config

    config = load_flat_config(root / "config" / "providers.yaml")
    return config.get("tts") or "muse_hinglish"


def check_tts(root: Path = ROOT) -> dict:
    """Check whichever TTS provider is active in config/providers.yaml —
    not just the Muse CLI. On Windows/macOS the Muse CLI
    (/opt/hatch/bin/tts) does not exist, so a machine configured for
    Sarvam/ElevenLabs must not be warned about a CLI it never needed.

    - muse_hinglish: the host CLI must be present (PASS) or the check
      warns (the Piper fallback and the portable providers are named
      in the fix).
    - piper: reuses the Piper check below.
    - kokoro: reuses the Kokoro check below (package + model files).
    - sarvam / elevenlabs: the provider's API key must be present in
      the environment or .env (presence only — the value is never
      shown, and no live API call is made).
    - anything else: FAIL (check_config reports the same problem).
    """
    provider = _active_tts_provider(root)
    if provider == "muse_hinglish":
        cli = os.environ.get("MUSE_TTS_CLI", "/opt/hatch/bin/tts")
        if Path(cli).is_file() or shutil.which("tts"):
            return _check("tts", "PASS",
                          f"tts=muse_hinglish: Muse TTS CLI found ({cli}); "
                          "voices Plucky Trombone + Attentive Key")
        return _check("tts", "WARN",
                      "tts=muse_hinglish: Muse TTS CLI not found — Hinglish "
                      "voices unavailable on this machine",
                      "Switch to a portable provider (tts: sarvam or "
                      "tts: elevenlabs in config/providers.yaml, with its "
                      "API key in .env), the free offline Kokoro provider "
                      "(tts: kokoro) or the Piper fallback "
                      "(tts: piper); see INSTALL.md")
    if provider == "piper":
        result = check_piper(root)
        return _check("tts", result["status"],
                      f"tts=piper: {result['detail']}", result["fix"])
    if provider == "kokoro":
        result = check_kokoro(root)
        return _check("tts", result["status"],
                      f"tts=kokoro: {result['detail']}", result["fix"])
    if provider in ("sarvam", "elevenlabs"):
        key_env = ("SARVAM_API_KEY" if provider == "sarvam"
                   else "ELEVENLABS_API_KEY")
        values = _env_file_values(root)
        if values.get(key_env):
            return _check("tts", "PASS",
                          f"tts={provider}: API key present in "
                          "environment/.env (value never shown)")
        # No key: runs fall back to the free offline Kokoro voices
        # (scripts/run_job.py get_tts_provider), so this is a PASS
        # when Kokoro is ready — a fresh user needs no key at all.
        kokoro = check_kokoro(root)
        if kokoro["status"] == "PASS":
            return _check("tts", "PASS",
                          f"tts={provider}: no {key_env} — free offline "
                          "Kokoro Hindi fallback ready (no key needed)")
        return _check("tts", "WARN",
                      f"tts={provider}: no {key_env} configured and the "
                      "Kokoro fallback is not ready",
                      "Run the bootstrap (it installs the free Kokoro "
                      f"voices), or put your key in the local .env "
                      f"({key_env}=... — never paste a key in chat)")
    return _check("tts", "FAIL",
                  f"unknown tts provider {provider!r} in config/providers.yaml",
                  "Set tts: to muse_hinglish, piper, sarvam, elevenlabs or kokoro")


def check_piper(root: Path = ROOT) -> dict:
    if importlib.util.find_spec("piper") is None:
        return _check("tts (Piper fallback)", "WARN",
                      "piper package not installed",
                      "pip install piper-tts (optional fallback only)")
    voices = list((root / "assets" / "voices").glob("*.onnx"))
    if not voices:
        return _check("tts (Piper fallback)", "WARN",
                      "piper installed but no voice model in assets/voices/",
                      "python -m piper.download_voices en_US-lessac-medium --data-dir assets/voices")
    return _check("tts (Piper fallback)", "PASS", f"piper + {len(voices)} voice model(s)")


def check_kokoro(root: Path = ROOT) -> dict:
    """Kokoro check: the kokoro_onnx package plus both model files in
    assets/voices/. No key, no network — the package and the files are
    the whole provider.

    Filenames and download URLs come from the provider itself via the
    registry (single source of truth in providers/tts/kokoro_tts.py)
    — doctor never imports a provider implementation directly (M7, R3).
    """
    if importlib.util.find_spec("kokoro_onnx") is None:
        return _check("tts (Kokoro)", "WARN",
                      "kokoro_onnx package not installed",
                      "pip install kokoro-onnx (MIT package; no key, no "
                      "account — the model runs offline)")
    import providers.tts  # noqa: F401 - registers tts providers
    from providers.registry import get_provider

    provider = get_provider("tts", "kokoro",
                            voices_dir=root / "assets" / "voices")
    missing = [p for p in (provider.model_path, provider.voices_path)
               if not p.is_file()]
    if missing:
        return _check("tts (Kokoro)", "WARN",
                      "kokoro_onnx installed but model file(s) missing: "
                      + ", ".join(p.name for p in missing),
                      "Download them once into assets/voices/:\n"
                      f"  {provider.model_url}\n  {provider.voices_url}")
    return _check("tts (Kokoro)", "PASS",
                  "kokoro_onnx + kokoro-v1.0.onnx + voices-v1.0.bin; "
                  "voices hm_omega + hf_alpha (Hindi)")


def check_config(root: Path = ROOT) -> dict:
    from scripts.yaml_lite import load_flat_config

    config = load_flat_config(root / "config" / "providers.yaml")
    if not config:
        return _check("config", "FAIL", "config/providers.yaml missing or empty",
                      "Re-run scripts/install.py, or restore config/providers.yaml from git")
    import providers.ai  # noqa: F401 - registers ai providers
    import providers.music  # noqa: F401
    import providers.storage  # noqa: F401
    import providers.tts  # noqa: F401
    import providers.video  # noqa: F401
    from providers.registry import has_provider

    for category, key in (("tts", "tts"), ("ai", "ai"),
                          ("storage", "storage"), ("video_renderer", "video_renderer"),
                          ("music", "music")):
        name = config.get(key)
        if name and not has_provider(category, name):
            return _check("config", "FAIL",
                          f"config/providers.yaml: unknown {key} provider {name!r}",
                          f"Set {key} to a registered provider, or re-run install.py")
    return _check("config", "PASS",
                  f"providers.yaml OK (tts={config.get('tts')}, ai={config.get('ai')}, "
                  f"storage={config.get('storage')}, music={config.get('music')}, "
                  f"style={config.get('visual_style')})")


def check_styles(root: Path = ROOT) -> dict:
    from scripts.video import styles

    names = styles.list_styles(root / "config" / "styles")
    if "whiteboard" not in names:
        return _check("styles", "FAIL", "whiteboard style missing from config/styles/",
                      "Restore config/styles/whiteboard.yaml from git")
    try:
        for name in names:
            styles.load_style(name, root / "config" / "styles")
    except ValueError as exc:
        return _check("styles", "FAIL", str(exc),
                      "Fix the style YAML file named in the error, or restore it from git")
    return _check("styles", "PASS", f"{len(names)} style(s): {', '.join(names)}")


def check_skills(root: Path = ROOT) -> dict:
    skills = sorted(p.name for p in (root / "skills").glob("*") if p.is_dir())
    if len(skills) < 13:
        return _check("skills", "FAIL", f"only {len(skills)} skill(s) in skills/",
                      "Restore skills/ from git, or re-run install.py")
    return _check("skills", "PASS", f"{len(skills)} skills in skills/")


def check_fonts(root: Path = ROOT) -> dict:
    """The two handwritten fonts the renderer loads. FAIL when either
    is missing (a fresh clone without the installer download); the fix
    is to re-run the installer, which downloads them from google/fonts."""
    missing = [n for n in FONT_FILES
               if not (root / FONT_DIR / n).is_file()]
    if not missing:
        return _check("fonts", "PASS",
                      f"{len(FONT_FILES)} font(s) present in assets/characters/")
    return _check("fonts", "FAIL",
                  f"missing font(s): {', '.join(missing)}",
                  "Re-run python scripts/install.py to download the fonts "
                  "(or download them manually — see README.md).")


def check_antigravity(root: Path = ROOT, home: Path | None = None) -> dict:
    """Antigravity skills install. Filesystem / CLI-presence only —
    fast, and never requires Antigravity to be running.

    WARN when Antigravity is not detected at all (optional host, not
    an error). FAIL when it is detected but the 13 skills are missing
    or incomplete. PASS when all 13 are present either as the direct
    skills copy (~/.gemini/config/skills/) or via the installed plugin
    (~/.gemini/config/plugins/reel-automation/skills/)."""
    home = Path(home) if home else Path.home()
    names = sorted(p.name for p in (root / "skills").glob("*") if p.is_dir())
    skills_dir = home / ANTIGRAVITY_SKILLS_DIR
    detected = (shutil.which("agy") is not None
                or (home / ANTIGRAVITY_CLI_PATH).is_file()
                or (home / ANTIGRAVITY_PLUGINS_DIR).exists()
                or skills_dir.exists()
                or (home / ANTIGRAVITY_LEGACY_SKILLS_DIR).exists())
    if not detected:
        return _check("antigravity", "WARN",
                      "Antigravity not detected on this machine "
                      "(optional host — only matters if you use Antigravity)",
                      "Install Antigravity, then re-run scripts/install.py; "
                      "or ignore this warning.")
    present = {n for n in names
               if (skills_dir / n / "SKILL.md").is_file()
               or (home / ANTIGRAVITY_PLUGIN_SKILLS_DIR / n / "SKILL.md").is_file()}
    if names and len(present) == len(names):
        via = ("skills copy" if all((skills_dir / n / "SKILL.md").is_file()
                                    for n in names)
               else "plugin")
        return _check("antigravity", "PASS",
                      f"{len(names)} skills installed in Antigravity ({via})")
    missing = sorted(set(names) - present)
    return _check("antigravity", "FAIL",
                  f"Antigravity detected but {len(missing)} of {len(names)} "
                  f"skill(s) missing: {', '.join(missing[:3])}"
                  + ("…" if len(missing) > 3 else ""),
                  "Re-run python scripts/install.py to copy the skills into "
                  "Antigravity, or install the plugin from the public repo: "
                  "`agy plugin install KPriyanshuCodes/reel-automation`.")


def check_codex(root: Path = ROOT, home: Path | None = None) -> dict:
    """Codex skills install. Filesystem only — fast, and never
    requires Codex to be running or authenticated.

    WARN when Codex is not detected at all (optional host, not an
    error). FAIL when it is detected but the 13 skills are missing
    or incomplete. PASS when all 13 are present as the skills copy
    (~/.codex/skills/). Invoking Codex needs the user's own OpenAI
    access; no OpenAI key is ever needed for the install itself,
    and Codex is optional — the project never requires it."""
    home = Path(home) if home else Path.home()
    names = sorted(p.name for p in (root / "skills").glob("*") if p.is_dir())
    skills_dir = home / CODEX_SKILLS_DIR
    detected = (home / ".codex").exists()
    if not detected:
        return _check("codex", "WARN",
                      "Codex not detected on this machine "
                      "(optional host — only matters if you use Codex; "
                      "invoking it needs your own OpenAI access)",
                      "Install Codex, then re-run scripts/install.py; "
                      "or ignore this warning.")
    present = {n for n in names
               if (skills_dir / n / "SKILL.md").is_file()}
    if names and len(present) == len(names):
        return _check("codex", "PASS",
                      f"{len(names)} skills installed in Codex (skills copy). "
                      "Invoking Codex needs your own OpenAI access — no "
                      "OpenAI key is needed for the install itself.")
    missing = sorted(set(names) - present)
    return _check("codex", "FAIL",
                  f"Codex detected but {len(missing)} of {len(names)} "
                  f"skill(s) missing: {', '.join(missing[:3])}"
                  + ("…" if len(missing) > 3 else ""),
                  "Re-run python scripts/install.py to copy the skills into "
                  "Codex.")


def check_claude_code(root: Path = ROOT, home: Path | None = None) -> dict:
    """Claude Code skills install. Filesystem only — fast, and never
    requires Claude Code to be running or authenticated.

    WARN when Claude Code is not detected at all (optional host, not
    an error). FAIL when it is detected but the 13 skills are missing
    or incomplete. PASS when all 13 are present as the skills copy
    (~/.claude/skills/). Invoking Claude Code needs the user's own
    eligible Anthropic access (a Claude subscription); no Anthropic
    key or subscription is ever needed for the install itself, and
    Claude Code is optional — the project never requires it."""
    home = Path(home) if home else Path.home()
    names = sorted(p.name for p in (root / "skills").glob("*") if p.is_dir())
    skills_dir = home / CLAUDE_CODE_SKILLS_DIR
    detected = (home / ".claude").exists()
    if not detected:
        return _check("claude_code", "WARN",
                      "Claude Code not detected on this machine "
                      "(optional host — only matters if you use Claude Code; "
                      "invoking it needs your own eligible Anthropic access)",
                      "Install Claude Code, then re-run scripts/install.py; "
                      "or ignore this warning.")
    present = {n for n in names
               if (skills_dir / n / "SKILL.md").is_file()}
    if names and len(present) == len(names):
        return _check("claude_code", "PASS",
                      f"{len(names)} skills installed in Claude Code (skills copy). "
                      "Invoking Claude Code needs your own eligible Anthropic "
                      "access (a Claude subscription) — no Anthropic key is "
                      "needed for the install itself.")
    missing = sorted(set(names) - present)
    return _check("claude_code", "FAIL",
                  f"Claude Code detected but {len(missing)} of {len(names)} "
                  f"skill(s) missing: {', '.join(missing[:3])}"
                  + ("…" if len(missing) > 3 else ""),
                  "Re-run python scripts/install.py to copy the skills into "
                  "Claude Code, or install the plugin from the public repo: "
                  "`claude plugin install reel-automation@reel-automation`.")


def _env_file_values(root: Path) -> dict:
    values = {}
    env_path = root / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                values[k.strip()] = v.strip()
    for k, v in os.environ.items():
        values.setdefault(k, v)
    return values


def check_b2(root: Path = ROOT) -> dict:
    values = _env_file_values(root)
    if values.get("B2_KEY_ID") and values.get("B2_APPLICATION_KEY"):
        return _check("b2", "PASS", "B2 key present in environment/.env (value never shown)")
    return _check("b2", "WARN", "no B2 key configured (only needed when publishing)",
                  "Create a B2 application key via the secure flow — see "
                  "INSTALL.md. Never paste a key in chat.")


def check_token(root: Path = ROOT) -> dict:
    values = _env_file_values(root)
    if values.get("IG_ACCESS_TOKEN"):
        return _check("instagram token", "PASS",
                      "IG token present in environment/.env (value never shown)")
    return _check("instagram token", "WARN",
                  "no Instagram token configured (only needed when publishing)",
                  "Complete the Meta OAuth flow — see INSTALL.md. "
                  "Never paste a token in chat.")


def check_disk(root: Path = ROOT) -> dict:
    free = shutil.disk_usage(str(root)).free
    if free < MIN_FREE_DISK_BYTES:
        return _check("disk", "FAIL", f"only {free // 1_000_000} MB free (need >= 1 GB)",
                      "Free disk space — a Reel needs ~100 MB of working space")
    return _check("disk", "PASS", f"{free // 1_000_000_000} GB free")


def check_all(root: Path = ROOT, home: Path | None = None) -> list[dict]:
    """Run every diagnostic. Order is stable; each result is independent.
    `home` overrides the home directory used by the Antigravity check
    (defaults to the real home; tests pass a temp home)."""
    # Piper is an optional manual fallback only — checking it here
    # warned on every fresh install (its model is never downloaded),
    # so it is only checked when tts: piper is actually selected.
    return [check_python(), check_ffmpeg(), check_tts(root),
            check_config(root), check_styles(root), check_skills(root),
            check_fonts(root),
            check_antigravity(root, home=home),
            check_claude_code(root, home=home),
            check_codex(root, home=home),
            check_b2(root), check_token(root), check_disk(root)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Diagnose the Prompt2Reel install.")
    ap.add_argument("--root", default=str(ROOT))
    args = ap.parse_args(argv)
    results = check_all(Path(args.root))
    for r in results:
        print(f"{r['status']:<4} {r['name']:<22} {r['detail']}")
        if r["status"] != "PASS" and r.get("fix"):
            print(f"     fix: {r['fix']}")
    failed = [r for r in results if r["status"] == "FAIL"]
    print(f"doctor: {sum(1 for r in results if r['status'] == 'PASS')} passed, "
          f"{len(failed)} failed, "
          f"{sum(1 for r in results if r['status'] == 'WARN')} warning(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
