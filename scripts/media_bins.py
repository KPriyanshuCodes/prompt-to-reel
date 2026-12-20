"""Shared ffmpeg/ffprobe resolver — zero-manual-install media binaries.

Every subprocess call in this repo that shells out to ffmpeg or
ffprobe goes through here, so a user never has to install ffmpeg
themselves (no ``winget`` / ``brew`` / ``apt``, no terminal restart
to fix PATH). Resolution order, first hit wins:

1. ``FFMPEG_PATH`` / ``FFPROBE_PATH`` environment overrides (an
   explicit user choice always wins).
2. System PATH (``shutil.which``) — returned as the bare name
   (``"ffmpeg"`` / ``"ffprobe"``), exactly as the code used to call
   them, so existing behaviour on a machine with ffmpeg installed
   is unchanged.
3. ``.tools/ffmpeg/bin/`` under the repo root — populated by the
   bootstrapper (``scripts/bootstrap.sh`` / ``scripts/bootstrap.ps1``)
   via ``scripts/fetch_ffmpeg.py``. Absolute path.
4. The ``static-ffmpeg`` pip package (lazy import; downloads the
   platform ffmpeg + ffprobe binaries on first use into its own
   cache). Absolute path.

``ffmpeg()`` / ``ffprobe()`` raise ``FileNotFoundError`` with the
exact fix when nothing resolves. ``probe()`` reports what would
resolve WITHOUT downloading anything — ``doctor.py`` uses it, so a
diagnostic check never triggers a download.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]


class _Resolved(NamedTuple):
    path: str | None
    # "env" | "system" | "tools" | "static-ffmpeg" | "missing"
    source: str
    # True when the binary is available but still needs a download
    # (static-ffmpeg installed, binaries not yet fetched).
    needs_download: bool


def _exe_names(name: str) -> list[str]:
    if sys.platform == "win32":
        return [f"{name}.exe", name]
    return [name]


def _tools_candidates(name: str, root: Path) -> list[Path]:
    tools = root / ".tools" / "ffmpeg"
    return [tools / "bin" / exe for exe in _exe_names(name)] + \
        [tools / exe for exe in _exe_names(name)]


def _resolve_one(name: str, env_var: str, root: Path,
                 fetch: bool) -> _Resolved:
    # 1. Explicit env override.
    override = os.environ.get(env_var)
    if override and Path(override).is_file():
        return _Resolved(override, "env", False)
    # 2. System PATH — bare name, as before.
    if shutil.which(name):
        return _Resolved(name, "system", False)
    # 3. Bootstrapper-fetched .tools/ffmpeg/bin/.
    for candidate in _tools_candidates(name, root):
        if candidate.is_file():
            return _Resolved(str(candidate), "tools", False)
    # 4. static-ffmpeg package.
    if importlib.util.find_spec("static_ffmpeg") is None:
        return _Resolved(None, "missing", False)
    if not fetch:
        return _Resolved(None, "static-ffmpeg", True)
    try:
        from static_ffmpeg import run
    except ImportError:
        return _Resolved(None, "missing", False)
    try:
        ffmpeg_path, ffprobe_path = \
            run.get_or_fetch_platform_executables_else_raise()
    except Exception as exc:  # noqa: BLE001 - network/download failure
        raise RuntimeError(
            f"static-ffmpeg could not fetch the {name} binary: {exc}. "
            "Run scripts/fetch_ffmpeg.py again, or install ffmpeg "
            "on PATH.") from exc
    resolved = ffmpeg_path if name == "ffmpeg" else ffprobe_path
    return _Resolved(str(resolved), "static-ffmpeg", False)


def _raise_missing(name: str) -> None:
    raise FileNotFoundError(
        f"{name} not found: not on PATH, not in .tools/ffmpeg/, and "
        "the static-ffmpeg package is not installed. Fix: run the "
        "zero-touch bootstrap (scripts/bootstrap.sh on macOS/Linux, "
        "scripts/bootstrap.ps1 on Windows) — it fetches ffmpeg "
        "automatically — or install ffmpeg on PATH.")


def ffmpeg(root: Path | None = None) -> str:
    """Path/name of the ffmpeg binary to exec (see module docstring)."""
    resolved = _resolve_one("ffmpeg", "FFMPEG_PATH", root or ROOT, fetch=True)
    if resolved.path is None:
        _raise_missing("ffmpeg")
    return resolved.path


def ffprobe(root: Path | None = None) -> str:
    """Path/name of the ffprobe binary to exec (see module docstring)."""
    resolved = _resolve_one("ffprobe", "FFPROBE_PATH", root or ROOT,
                            fetch=True)
    if resolved.path is None:
        _raise_missing("ffprobe")
    return resolved.path


def probe(root: Path | None = None) -> dict[str, _Resolved]:
    """What ffmpeg/ffprobe would resolve to, WITHOUT downloading.

    Used by doctor.py so a diagnostic never triggers a static-ffmpeg
    download: a ``static-ffmpeg`` source with ``needs_download=True``
    means the package is installed and the binaries will arrive on
    first use.
    """
    root = root or ROOT
    return {
        "ffmpeg": _resolve_one("ffmpeg", "FFMPEG_PATH", root, fetch=False),
        "ffprobe": _resolve_one("ffprobe", "FFPROBE_PATH", root,
                                fetch=False),
    }
