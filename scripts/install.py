"""Cross-platform installer (M7, WS-A, §3.1) — Ponytail-grade, Python.

Flow: detect OS -> check prerequisites (doctor) -> install free
dependencies (pip, requirements.txt) -> detect hosts present
(Claude Code, Codex, Muse, Antigravity) -> install skills into each (generated
host layouts) -> run the setup wizard with safe defaults -> verify
with doctor -> report in plain language what works and what still
needs the human.

Only three steps ever need the human: creating their Meta app,
creating their B2 bucket, and consenting to Instagram OAuth — the
wizard gives the exact clicks for each.

Claude Code is an optional host (Priyanshu's decision, 2026-11-19):
installing its skills needs no Anthropic access, but invoking Claude
Code needs the user's own eligible Anthropic access (a Claude
subscription). No subscription, API key, or billing setup is ever
required by this project, and Claude Code is never a blocker.

NEVER in chat / never as plain-text input: no passwords, access
tokens, or secrets are ever requested or pasted here. The installer
refuses secret-looking input (refuse_secret) and directs the user
to the secure flow; secrets live only in the local .env (0600).
No lifecycle hooks, no telemetry, no Node.js dependency.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import doctor as doctor_mod  # noqa: E402
# Host paths and font constants live in scripts/host_paths.py — the
# single source of truth shared with scripts/doctor.py (they used
# to be hand-synced copies here). The names below are re-exported so
# existing imports (``install_mod.FONT_FILES`` etc.) keep working.
from scripts.host_paths import (  # noqa: E402
    ANTIGRAVITY_CLI_PATH,
    ANTIGRAVITY_LEGACY_SKILLS_DIR,
    ANTIGRAVITY_PLUGIN_SKILLS_DIR,
    ANTIGRAVITY_PLUGINS_DIR,
    ANTIGRAVITY_SKILLS_DIR,
    CLAUDE_CODE_SKILLS_DIR,
    CODEX_SKILLS_DIR,
    FONT_DIR,
    FONT_FILES,
    MUSE_SKILLS_DIR,
)


# NOTE: skills/ is the single canonical skill source (it used to be
# generated from muse-skills/ by scripts/check-host-layouts.py; both
# are gone — install_skills copies skills/ directly for every host).

SECRET_LIKE_MIN_LENGTH = 20


def looks_like_secret(value: str) -> bool:
    """Heuristic guard: a long token-like string with no spaces is
    treated as a secret and refused as plain-text input."""
    value = (value or "").strip()
    return len(value) >= SECRET_LIKE_MIN_LENGTH and " " not in value


def refuse_secret(value: str, field: str = "secret") -> None:
    """Raise if `value` looks like a secret pasted as plain text."""
    if looks_like_secret(value):
        raise ValueError(
            f"refusing {field} as plain-text input: secrets are never pasted "
            "into the installer or chat. Enter it through the secure flow "
            "instead (see INSTALL.md) — it goes into the "
            "local .env only.")


def detect_os() -> str:
    return platform.system().lower()  # windows | darwin | linux


def _antigravity_detected(home: Path) -> bool:
    """Antigravity is present when the `agy` CLI is on PATH or at its
    official install location (~/.local/bin/agy), when either global
    skills directory exists (current or legacy), or when any plugin
    is installed."""
    if shutil.which("agy") is not None:
        return True
    if (home / ANTIGRAVITY_CLI_PATH).is_file():
        return True
    if (home / ANTIGRAVITY_PLUGINS_DIR).exists():
        return True
    return ((home / ANTIGRAVITY_SKILLS_DIR).exists()
            or (home / ANTIGRAVITY_LEGACY_SKILLS_DIR).exists())


def detect_hosts(home: Path | None = None) -> list[str]:
    """Hosts present on this machine, by their marker directories.
    Muse is always available (its skills live in ~/workspace/custom-skills)."""
    home = Path(home) if home else Path.home()
    hosts = ["muse"]
    if (home / ".claude").exists():
        hosts.append("claude_code")
    if (home / ".codex").exists():
        hosts.append("codex")
    if _antigravity_detected(home):
        hosts.append("antigravity")
    return hosts


def host_skills_dir(host: str, home: Path | None = None) -> Path:
    home = Path(home) if home else Path.home()
    if host == "muse":
        return home / MUSE_SKILLS_DIR
    if host == "claude_code":
        return home / CLAUDE_CODE_SKILLS_DIR
    if host == "codex":
        return home / CODEX_SKILLS_DIR
    if host == "antigravity":
        # Always the current global path, even when detection fired on
        # the legacy dir: the current path is recognised by the App,
        # IDE and CLI alike (antigravity.google/docs/skills).
        return home / ANTIGRAVITY_SKILLS_DIR
    raise ValueError(f"unknown host {host!r}")


def install_skills(root: Path, home: Path, hosts: list[str],
                   dry_run: bool = False) -> dict[str, list[str]]:
    """Copy the canonical skills/ into each host's skills dir.
    Returns {host: [skill names installed]}. Dry-run reports without writing."""
    names = sorted(p.name for p in (root / "skills").iterdir() if p.is_dir())
    installed: dict[str, list[str]] = {}
    for host in hosts:
        dest_root = host_skills_dir(host, home)
        installed[host] = []
        for name in names:
            src = root / "skills" / name
            dest = dest_root / name
            if dry_run:
                installed[host].append(name)
                continue
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(src, dest)
            installed[host].append(name)
    return installed


def install_dependencies(root: Path, dry_run: bool = False) -> str:
    """Install free dependencies from requirements.txt (pip)."""
    if dry_run:
        return "dry-run: would run pip install -r requirements.txt"
    proc = subprocess.run([sys.executable, "-m", "pip", "install", "-r",
                           str(root / "requirements.txt")],
                          capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"pip install failed:\n{proc.stderr[-2000:]}")
    return "dependencies installed (pip install -r requirements.txt)"


# TrueType magic bytes (plus the CFF 'OTTO' and collection 'ttcf'
# markers) — a download that returns an HTML error page fails this.
_TTF_MAGICS = (b"\x00\x01\x00\x00", b"OTTO", b"ttcf")


def _font_manual_instructions() -> str:
    lines = ["Download the two fonts manually and put them in assets/characters/:"]
    for filename, url, _sha in FONT_FILES:
        lines.append(f"  {filename}: {url}")
    lines.append("Target directory: <repo>/assets/characters/")
    return "\n".join(lines)


def _download_font(url: str, expected_sha256: str) -> bytes:
    """Fetch one font file and verify it. Raises RuntimeError on any
    failure (network error, non-200 status, non-font content, or a
    SHA-256 mismatch — the upstream file may have changed)."""
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status} for {url}")
            data = resp.read()
    except (urllib.error.URLError, OSError) as exc:
        raise RuntimeError(f"could not download {url}: {exc}") from exc
    if len(data) < 100 or data[:4] not in _TTF_MAGICS:
        raise RuntimeError(
            f"download from {url} did not return a font file "
            f"({len(data)} bytes, bad magic)")
    digest = hashlib.sha256(data).hexdigest()
    if digest != expected_sha256:
        raise RuntimeError(
            f"download from {url} failed the SHA-256 check "
            f"(got {digest[:12]}…, expected {expected_sha256[:12]}…) — "
            "the upstream file may have changed")
    return data


def install_fonts(root: Path, dry_run: bool = False) -> list[str]:
    """Download the handwritten fonts into assets/characters/ when
    missing. Only downloads what is missing; never re-downloads a
    present font. Downloads to a temp file first, then moves it into
    place — a failed download never leaves a partial font. Raises
    RuntimeError (loud, with the manual-download instructions) if a
    download fails: the fonts are required for Reel generation."""
    root = Path(root)
    notes: list[str] = []
    fonts_dir = root / FONT_DIR
    for filename, url, sha256 in FONT_FILES:
        dest = fonts_dir / filename
        if dest.is_file():
            notes.append(f"font {filename} already present")
            continue
        if dry_run:
            notes.append(f"dry-run: would download font {filename} from {url}")
            continue
        try:
            data = _download_font(url, sha256)
        except RuntimeError as exc:
            raise RuntimeError(
                f"FAILED to download the required font {filename}: {exc}. "
                "The handwritten fonts are required for Reel generation. "
                + _font_manual_instructions()) from exc
        fonts_dir.mkdir(parents=True, exist_ok=True)
        tmp = fonts_dir / f".{filename}.tmp"
        try:
            tmp.write_bytes(data)
            os.replace(tmp, dest)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        notes.append(f"font {filename} downloaded ({len(data)} bytes)")
    return notes


def read_version(root: Path = ROOT) -> str:
    version_file = Path(root) / "VERSION"
    return version_file.read_text(encoding="utf-8").strip() if version_file.exists() else "0.0.0"


def install(root: Path = ROOT, home: Path | None = None, dry_run: bool = False,
            skip_deps: bool = False, skip_setup: bool = False,
            extra_hosts: list[str] | None = None) -> dict:
    """Run the full install. Returns a report dict (also printed by main)."""
    root, home = Path(root), Path(home) if home else Path.home()
    report: dict = {"os": detect_os(), "version": read_version(root),
                    "hosts": [], "installed": {}, "doctor": [], "notes": []}
    prereqs = doctor_mod.check_all(root, home=home)
    report["doctor"] = prereqs
    # The antigravity, claude_code, codex and fonts checks FAIL when
    # the host is detected but the skills are not yet installed (or,
    # for fonts, when the fonts have not been downloaded yet) —
    # installing those skills / downloading those fonts is this
    # script's job, so they never block the install; the final doctor
    # run below re-checks them. Every other FAIL still blocks.
    # ffmpeg is also non-blocking: requirements.txt (static-ffmpeg)
    # plus scripts/fetch_ffmpeg.py provide it, and the final doctor
    # run re-checks it.
    failed = [c for c in prereqs if c["status"] == "FAIL"
              and c["name"] not in {"antigravity", "claude_code", "codex",
                                    "fonts", "ffmpeg"}]
    if failed:
        report["notes"].append(
            "Prerequisite check failed: " + "; ".join(
                f"{c['name']}: {c['fix']}" for c in failed))
        return report
    if not skip_deps:
        report["notes"].append(install_dependencies(root, dry_run=dry_run))
    hosts = detect_hosts(home)
    # Bootstrap is the Antigravity-first flow: it passes --host antigravity
    # so skills install even on a fresh machine where Antigravity has not
    # yet created ~/.gemini (detection alone would miss it, doctor would
    # only WARN, and bootstrap would still print Ready with no skill).
    for host in extra_hosts or []:
        if host not in hosts:
            hosts.append(host)
    report["hosts"] = hosts
    report["installed"] = install_skills(root, home, hosts, dry_run=dry_run)
    # The handwritten fonts are not shipped in the repo (they are
    # install-time downloads), so the installer downloads them on
    # first install. A failed download raises RuntimeError and fails
    # the install loudly — the fonts are required for Reel generation.
    report["notes"].extend(install_fonts(root, dry_run=dry_run))
    if "antigravity" in hosts and shutil.which("agy") is not None:
        # Note only — never a failure, and never shell out to `agy`:
        # the plugin manifest lives in .antigravity-plugin/, but
        # installing it by marketplace/URL has not been verified from
        # a clean machine yet — the skills copy above is the verified
        # Antigravity install path for now.
        report["notes"].append(
            "Antigravity plugin route: the plugin manifest lives in "
            ".antigravity-plugin/, but installing it by marketplace/URL "
            "has not been verified from a clean machine yet — the skills "
            "copy above is the verified Antigravity install path for now.")
    if "claude_code" in hosts:
        # Note only — never a failure: Claude Code is an optional host
        # and invoking it needs the user's own eligible Anthropic
        # access (a Claude subscription). The install itself needs no
        # Anthropic key or subscription, and the project never
        # requires Claude Code.
        report["notes"].append(
            "Claude Code is an optional host: the skills are installed "
            "here, but invoking Claude Code needs your own eligible "
            "Anthropic access (a Claude subscription). No Anthropic key "
            "or subscription is needed for the install itself, and "
            "Claude Code is not required to use Prompt2Reel.")
    (root / ".install.json").write_text(json.dumps(
        {"version": report["version"], "hosts": hosts}, indent=2), encoding="utf-8") \
        if not dry_run else None
    # Dry-run must not write anything: run_setup rewrites .env and
    # config/providers.yaml (it once reverted a tts default mid-cleanup).
    if not skip_setup and not dry_run:
        from scripts.setup import run_setup

        report["setup"] = run_setup(root, non_interactive=True)
    final = doctor_mod.check_all(root, home=home)
    report["doctor_final"] = final
    report["notes"].append(
        "Install complete. Still needs you (exact steps in INSTALL.md, "
        "\"Publishing prerequisites\"): "
        "create your Meta app, create your B2 bucket, consent to Instagram OAuth.")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Install Prompt2Reel (Product A).")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--home", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip-deps", action="store_true")
    ap.add_argument("--skip-setup", action="store_true")
    ap.add_argument("--host", action="append", default=[],
                    choices=["muse", "claude_code", "codex", "antigravity"],
                    help="also install skills for this host even if not detected")
    args = ap.parse_args(argv)
    try:
        report = install(Path(args.root),
                         Path(args.home) if args.home else None,
                         dry_run=args.dry_run, skip_deps=args.skip_deps,
                         skip_setup=args.skip_setup,
                         extra_hosts=args.host)
    except (ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Prompt2Reel {report['version']} — OS: {report['os']}")
    print(f"Hosts: {', '.join(report['hosts']) or 'none detected'}")
    for host, names in report["installed"].items():
        print(f"  {host}: {len(names)} skill(s) installed")
    for note in report["notes"]:
        print(f"  {note}")
    failed = [c for c in report.get("doctor_final", report["doctor"])
              if c["status"] == "FAIL"]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
