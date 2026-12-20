"""Style system (M7, WS-A, §2.4) — styles are data, never a second renderer.

Loads ``config/styles/<name>.yaml`` plus the character library
(``characters.yaml``) and brand kit (``brand-kit.yaml``). The
animated renderer (scripts/video/animated.py) applies a style by
reassigning its colour globals from the loaded definition; the
locked whiteboard values in whiteboard.yaml are exactly the values
the renderer used when they were hardcoded, so the default look is
unchanged.

Renderer timing (LEAD/PAUSE/FPS) is FROZEN by the core-engine
contract — a style file may record motion values, but the renderer
does not take timing from a style.
"""
from __future__ import annotations

from pathlib import Path

from scripts.yaml_lite import load_yaml

STYLES_DIR = Path(__file__).resolve().parents[2] / "config" / "styles"
_RESERVED = {"characters.yaml", "brand-kit.yaml"}


def list_styles(styles_dir: Path | None = None) -> list[str]:
    """Style names available (every *.yaml except characters/brand-kit)."""
    directory = Path(styles_dir) if styles_dir else STYLES_DIR
    if not directory.exists():
        return []
    return sorted(p.stem for p in directory.glob("*.yaml")
                  if p.name not in _RESERVED)


def load_style(name: str, styles_dir: Path | None = None) -> dict:
    """Load + validate a style definition. Unknown name -> ValueError."""
    directory = Path(styles_dir) if styles_dir else STYLES_DIR
    path = directory / f"{name}.yaml"
    if not path.exists():
        raise ValueError(
            f"unknown style {name!r}; available: {', '.join(list_styles(directory)) or '<none>'}")
    style = load_yaml(path)
    _validate_style(name, style)
    style["characters_def"] = load_characters(directory)
    style["brand_kit"] = load_brand_kit(directory)
    return style


def _validate_style(name: str, style: dict) -> None:
    palette = style.get("palette") or {}
    backgrounds = palette.get("backgrounds") or {}
    if not backgrounds:
        raise ValueError(f"style {name!r}: palette.backgrounds is empty")
    for bg_name, rgb in backgrounds.items():
        if (not isinstance(rgb, list) or len(rgb) != 3
                or any(not isinstance(v, int) or not 0 <= v <= 255 for v in rgb)):
            raise ValueError(
                f"style {name!r}: background {bg_name!r} must be [r, g, b] ints, got {rgb!r}")
    if style.get("name") not in (None, name):
        raise ValueError(f"style file {name}.yaml declares name {style.get('name')!r}")
    for char in style.get("characters") or []:
        if char not in ("student", "teacher"):
            raise ValueError(f"style {name!r}: unknown character {char!r}")


def load_characters(styles_dir: Path | None = None) -> dict:
    """Character library: student + teacher, fixed appearance definitions."""
    directory = Path(styles_dir) if styles_dir else STYLES_DIR
    chars = load_yaml(directory / "characters.yaml")
    for required in ("student", "teacher"):
        if required not in chars:
            raise ValueError(f"characters.yaml is missing {required!r}")
        if not chars[required].get("voice"):
            raise ValueError(f"character {required!r} has no voice")
    return chars


def load_brand_kit(styles_dir: Path | None = None) -> dict:
    directory = Path(styles_dir) if styles_dir else STYLES_DIR
    return load_yaml(directory / "brand-kit.yaml")


def rgb(style: dict, *keys: str) -> tuple[int, int, int]:
    """Walk `style` by keys and return the [r, g, b] list as a tuple."""
    node = style
    for key in keys:
        node = node[key]
    return tuple(int(v) for v in node)
