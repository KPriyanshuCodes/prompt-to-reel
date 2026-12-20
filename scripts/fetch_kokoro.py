#!/usr/bin/env python3
"""Download Kokoro model files into assets/voices/ (stdlib only).

Used by the bootstrap scripts (``--with-kokoro``, the default) and
runnable by hand — no API key, no account, just two files:

    .venv/bin/python scripts/fetch_kokoro.py [--voices-dir DIR] [--force]

- ``kokoro-v1.0.onnx`` (~310 MB) and ``voices-v1.0.bin`` (~27 MB)
  from the kokoro-onnx releases (URLs live in
  ``providers/tts/kokoro_tts.py`` — the single source of truth).
- Files that already exist are skipped unless ``--force`` is given.
- Downloads go to a temp file first and are moved into place
  atomically, so an interrupted download never leaves a corrupt
  model file behind.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from providers.tts.kokoro_tts import (MODEL_FILE, MODEL_URL,  # noqa: E402
                                      VOICES_FILE, VOICES_URL)

FILES = ((MODEL_FILE, MODEL_URL), (VOICES_FILE, VOICES_URL))
CHUNK_SIZE = 1 << 20


def download(url: str, dest: Path) -> Path:
    """Download ``url`` to ``dest`` atomically (temp file + replace)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        request = urllib.request.Request(url, headers={
            "User-Agent": "reel-automation-fetch-kokoro/1.0"})
        with urllib.request.urlopen(request, timeout=300) as response:
            with tempfile.NamedTemporaryFile(
                    dir=str(dest.parent), delete=False,
                    prefix=dest.name + ".", suffix=".part") as tmp:
                tmp_path = Path(tmp.name)
                while True:
                    chunk = response.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    tmp.write(chunk)
        os.replace(tmp_path, dest)
        tmp_path = None
    except (urllib.error.URLError, OSError) as exc:
        raise RuntimeError(f"download failed for {url}: {exc}") from exc
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return dest


def fetch_kokoro(voices_dir: str | Path, force: bool = False,
                 log=print) -> list[Path]:
    """Ensure both Kokoro model files exist under ``voices_dir``.

    Returns the paths (downloaded or already present). Skips files
    that already exist unless ``force`` is given.
    """
    voices_dir = Path(voices_dir)
    fetched: list[Path] = []
    for filename, url in FILES:
        dest = voices_dir / filename
        if dest.is_file() and not force:
            log(f"kokoro: {filename} already present, skipping")
            fetched.append(dest)
            continue
        log(f"kokoro: downloading {filename} ...")
        download(url, dest)
        log(f"kokoro: wrote {dest} ({dest.stat().st_size} bytes)")
        fetched.append(dest)
    return fetched


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Download Kokoro model files into assets/voices/.")
    ap.add_argument("--voices-dir", default=str(ROOT / "assets" / "voices"),
                    help="directory for kokoro-v1.0.onnx + voices-v1.0.bin "
                         "(default: assets/voices/)")
    ap.add_argument("--force", action="store_true",
                    help="re-download even if the files already exist")
    args = ap.parse_args(argv)
    try:
        fetch_kokoro(args.voices_dir, force=args.force)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print("kokoro model files ready in", args.voices_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
