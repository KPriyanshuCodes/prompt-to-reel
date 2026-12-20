"""Cross-platform font resolution.

The renderer and the cover generator used to search Linux-only
paths (``/usr/share/fonts/...``) and fall back to Pillow's default
bitmap font everywhere else — on Windows/macOS the cover typography
silently degraded. Fonts are now resolved in this order:

1. The bundled fonts in ``assets/characters/`` (the handwritten
   Caveat-Bold / PatrickHand the installer downloads) — these exist
   on every machine once installed, on every OS.
2. The named font in the OS font directories (Linux
   ``/usr/share/fonts`` + ``~/.fonts``, macOS ``/Library/Fonts`` +
   ``~/Library/Fonts``, Windows ``%WINDIR%\\Fonts``).
3. The bundled handwritten font as a last resort (bold ->
   Caveat-Bold, regular -> PatrickHand) before Pillow's default.

``find_font`` / ``resolve_font_path`` take an explicit ``root`` so
tests can point them at a fake repo tree; the default is the real
repo root (this file lives in ``scripts/``).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PIL import ImageFont

ROOT = Path(__file__).resolve().parents[1]
BUNDLED_FONTS_DIR = Path("assets") / "characters"
BUNDLED_BOLD = "Caveat-Bold.ttf"
BUNDLED_REGULAR = "PatrickHand.ttf"


def system_font_dirs() -> list[Path]:
    """OS font directories, in search order. Windows/macOS entries
    only apply on their platform; Linux entries are harmless elsewhere."""
    dirs = [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"),
            Path.home() / ".fonts",
            Path.home() / ".local" / "share" / "fonts"]
    if sys.platform == "darwin":
        dirs += [Path("/Library/Fonts"), Path("/System/Library/Fonts"),
                 Path.home() / "Library" / "Fonts"]
    if os.name == "nt" or sys.platform == "win32":
        windir = os.environ.get("WINDIR", r"C:\Windows")
        dirs.append(Path(windir) / "Fonts")
    return dirs


def _find_in_dir(filename: str, directory: Path) -> Path | None:
    if not directory.is_dir():
        return None
    direct = directory / filename
    if direct.is_file():
        return direct
    # Font dirs are often nested by family (e.g. truetype/dejavu/).
    for candidate in directory.rglob(filename):
        if candidate.is_file():
            return candidate
    return None


def find_font(filename: str, root: Path | None = None) -> Path | None:
    """Locate `filename`: bundled ``assets/characters/`` first, then
    the OS font directories. Returns None when it is nowhere."""
    root = Path(root) if root else ROOT
    found = _find_in_dir(filename, root / BUNDLED_FONTS_DIR)
    if found is not None:
        return found
    for directory in system_font_dirs():
        found = _find_in_dir(filename, directory)
        if found is not None:
            return found
    return None


def resolve_font_path(filename: str, *, bold: bool = False,
                      root: Path | None = None) -> Path | None:
    """Resolve `filename`, falling back to the bundled handwritten
    font (Caveat-Bold for bold, PatrickHand otherwise) when the
    named font is not installed anywhere. Returns None only when
    even the bundled fallback is missing."""
    found = find_font(filename, root=root)
    if found is not None:
        return found
    fallback = BUNDLED_BOLD if bold else BUNDLED_REGULAR
    if filename != fallback:
        return find_font(fallback, root=root)
    return None


def load_font(filename: str, size: int, *, bold: bool = False,
              root: Path | None = None):
    """Load `filename` at `size` points, with the bundled fallback;
    Pillow's default font only when nothing is resolvable."""
    path = resolve_font_path(filename, bold=bold, root=root)
    if path is not None:
        try:
            return ImageFont.truetype(str(path), max(12, int(size)))
        except OSError:
            pass
    return ImageFont.load_default()
