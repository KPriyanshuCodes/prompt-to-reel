"""Shared host paths and font constants — the single source of truth.

``scripts/install.py`` and ``scripts/doctor.py`` used to keep their own
copies of the Antigravity paths and the handwritten-font (filename,
URL, SHA-256) triples, kept in sync by hand — and they drifted. Both
modules now import these names from here (and re-export them, so
``install_mod.FONT_FILES`` / ``doctor_mod.FONT_FILES`` keep working).

This module imports nothing from the project, so there is no import
cycle whichever direction it is used from. All paths are relative to
the user's home directory (``Path.home() / <dir>``), except
``FONT_DIR``, which is relative to the repo root.
"""
from __future__ import annotations

from pathlib import Path

# Antigravity (Google) — global standalone-skills location, per the
# official skills docs (antigravity.google/docs/skills): the App loads
# skills from <workspace>/.agents/skills/ (workspace scope) and
# ~/.gemini/config/skills/ (global scope). The legacy IDE path
# ~/.gemini/antigravity/skills/ is still read (third-party-reported;
# not on the official page). The plugin route installs into
# ~/.gemini/config/plugins/<plugin-name>/ instead.
ANTIGRAVITY_SKILLS_DIR = Path(".gemini") / "config" / "skills"
ANTIGRAVITY_LEGACY_SKILLS_DIR = Path(".gemini") / "antigravity" / "skills"
ANTIGRAVITY_PLUGIN_SKILLS_DIR = (Path(".gemini") / "config" / "plugins"
                                 / "reel-automation" / "skills")
ANTIGRAVITY_PLUGIN_NAME = "reel-automation"
# The official `agy` installer places the binary at ~/.local/bin/agy,
# which is not on PATH in every shell — check the file directly too.
ANTIGRAVITY_CLI_PATH = Path(".local") / "bin" / "agy"
# Any installed plugin implies Antigravity was here (plugin route).
ANTIGRAVITY_PLUGINS_DIR = Path(".gemini") / "config" / "plugins"

# Skills directories for the other hosts (relative to the home dir).
MUSE_SKILLS_DIR = Path("workspace") / "custom-skills"
CLAUDE_CODE_SKILLS_DIR = Path(".claude") / "skills"
CODEX_SKILLS_DIR = Path(".codex") / "skills"

# Handwritten fonts the renderer needs (SIL OFL 1.1, from the
# google/fonts GitHub repo). They are NOT shipped in the public repo
# (binary files cannot go through the snapshot upload), so the
# installer downloads them on first install. The local filenames are
# what the renderer loads (scripts/video/animated.py); the upstream
# filenames differ — Caveat ships as a variable font, Patrick Hand as
# *-Regular.ttf. Verified byte-identical to the repo copies on
# 2026-11-19: the SHA-256 hashes below are the downloaded files'
# hashes, and the tests pin the (filename, URL, SHA-256) triples.
FONT_DIR = Path("assets") / "characters"
FONT_FILES = (
    ("Caveat-Bold.ttf",
     "https://raw.githubusercontent.com/google/fonts/main/ofl/caveat/Caveat%5Bwght%5D.ttf",
     "0bdb6b660482d31531b3945849fba5916b3ef8695da7024a9e6b9ee3c4157988"),
    ("PatrickHand.ttf",
     "https://raw.githubusercontent.com/google/fonts/main/ofl/patrickhand/PatrickHand-Regular.ttf",
     "0f173b3e6cb6d1af25babf7f0057c5ac4ee11f9992b0469bb817e967ef4ad0fc"),
)
# Filenames only — the form scripts/doctor.py checks (presence only).
FONT_NAMES = tuple(name for name, _url, _sha in FONT_FILES)
