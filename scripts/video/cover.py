#!/usr/bin/env python3
"""Generate a 1080x1920 Reel cover image with Pillow.

Usage:
  python -m scripts.video.cover --title "5 AI TOOLS" --subtitle "for students" --out cover.jpg
  python -m scripts.video.cover --title "5 AI TOOLS" --background frame.jpg --out cover.jpg

Fonts are resolved cross-platform (scripts/fonts.py): the bundled
handwritten fonts in assets/characters/ first, then the OS font
directories (Linux, macOS and Windows) — never a Linux-only path.
"""
from __future__ import annotations

import argparse
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from scripts.fonts import find_font, resolve_font_path

W, H = 1080, 1920


def _font(size: int, bold: bool = True,
          root: Path | None = None) -> ImageFont.FreeTypeFont:
    """Cover font: DejaVu Sans / Arial where installed (searched
    cross-platform by scripts/fonts.py), else the bundled handwritten
    font (Caveat-Bold / PatrickHand) from assets/characters/ — never
    a Linux-only path, and Pillow's default bitmap font only when
    nothing at all is resolvable."""
    for name in ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",
                 "arialbd.ttf" if bold else "arial.ttf"):
        path = find_font(name, root=root)
        if path is not None:
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                continue
    fallback = resolve_font_path(
        "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",
        bold=bold, root=root)
    if fallback is not None:
        try:
            return ImageFont.truetype(str(fallback), size)
        except OSError:
            pass
    return ImageFont.load_default()


def make_cover(title: str, subtitle: str = "", background: str | None = None,
               out: str = "cover.jpg", bg_color: tuple = (17, 24, 39),
               accent: tuple = (245, 158, 11),
               root: Path | None = None) -> Path:
    if background and Path(background).exists():
        img = Image.open(background).convert("RGB")
        img = img.resize((W, H))
        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 120))
        img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    else:
        img = Image.new("RGB", (W, H), bg_color)
    draw = ImageDraw.Draw(img)
    # Accent bar near the top third.
    draw.rectangle([90, 700, 990, 716], fill=accent)
    title_font = _font(110, root=root)
    lines = textwrap.wrap(title.upper(), width=12)
    y = 760
    for line in lines:
        draw.text((90, y), line, font=title_font, fill=(255, 255, 255))
        y += 140
    if subtitle:
        draw.text((90, y + 30), subtitle, font=_font(52, bold=False, root=root), fill=(255, 255, 255))
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=92)
    return Path(out)


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate a Reel cover image.")
    ap.add_argument("--title", required=True)
    ap.add_argument("--subtitle", default="")
    ap.add_argument("--background", default=None)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = make_cover(args.title, args.subtitle, args.background, args.out)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
