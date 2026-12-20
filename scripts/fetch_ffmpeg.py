#!/usr/bin/env python3
"""Fetch ffmpeg/ffprobe into .tools/ffmpeg/bin/ via static-ffmpeg.

Used by the bootstrap scripts and runnable by hand — no manual
``winget`` / ``brew`` / ``apt`` install, no terminal restart:

    .venv/bin/python scripts/fetch_ffmpeg.py [--tools-dir DIR] [--force]

- Resolves the platform ffmpeg + ffprobe through the ``static-ffmpeg``
  pip package (installed via requirements.txt), which downloads the
  binaries on first use, then copies them into ``.tools/ffmpeg/bin/``
  so the repo's own resolver (``scripts/media_bins.py``) finds them
  without the package at runtime.
- Binaries that already exist are skipped unless ``--force`` is given.
"""
from __future__ import annotations

import argparse
import importlib.util
import shutil
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEFAULT_TOOLS_DIR = ROOT / ".tools" / "ffmpeg"


def fetch_ffmpeg(tools_dir: str | Path, force: bool = False,
                 log=print) -> dict[str, Path]:
    """Ensure ffmpeg + ffprobe exist under ``tools_dir/bin/``.

    Returns ``{"ffmpeg": Path, "ffprobe": Path}``. Raises
    ``RuntimeError`` when the static-ffmpeg package is missing or the
    download fails.
    """
    if importlib.util.find_spec("static_ffmpeg") is None:
        raise RuntimeError(
            "static-ffmpeg is not installed. Install it with: "
            "pip install -r requirements.txt (it is listed there), "
            "or run the bootstrap script.")
    try:
        from static_ffmpeg import run
    except ImportError as exc:
        raise RuntimeError(
            "static-ffmpeg is not installed. Install it with: "
            "pip install -r requirements.txt (it is listed there), "
            "or run the bootstrap script.") from exc
    bin_dir = Path(tools_dir) / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    existing = {}
    for name in ("ffmpeg", "ffprobe"):
        for suffix in (".exe", ""):
            candidate = bin_dir / f"{name}{suffix}"
            if candidate.is_file():
                existing[name] = candidate
                break
    if not force and len(existing) == 2:
        log("ffmpeg: binaries already present in "
            f"{bin_dir}, skipping")
        return existing
    log("ffmpeg: fetching platform binaries via static-ffmpeg ...")
    try:
        ffmpeg_src, ffprobe_src = \
            run.get_or_fetch_platform_executables_else_raise()
    except Exception as exc:  # noqa: BLE001 - network/download failure
        raise RuntimeError(
            f"static-ffmpeg could not fetch the binaries: {exc}") from exc
    fetched: dict[str, Path] = {}
    for name, src in (("ffmpeg", ffmpeg_src), ("ffprobe", ffprobe_src)):
        src_path = Path(src)
        dest = bin_dir / src_path.name
        if not force and dest.is_file():
            log(f"ffmpeg: {dest.name} already present, skipping")
            fetched[name] = dest
            continue
        shutil.copy2(src_path, dest)
        dest.chmod(dest.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP
                   | stat.S_IXOTH)
        log(f"ffmpeg: wrote {dest} ({dest.stat().st_size} bytes)")
        fetched[name] = dest
    return fetched


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Fetch ffmpeg/ffprobe into .tools/ffmpeg/bin/.")
    ap.add_argument("--tools-dir", default=str(DEFAULT_TOOLS_DIR),
                    help="ffmpeg tools directory (default: .tools/ffmpeg/)")
    ap.add_argument("--force", action="store_true",
                    help="re-fetch even if the binaries already exist")
    args = ap.parse_args(argv)
    try:
        fetch_ffmpeg(args.tools_dir, force=args.force)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print("ffmpeg/ffprobe ready in", Path(args.tools_dir) / "bin")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
