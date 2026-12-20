"""Pronunciation respellings for TTS input — shared by every TTS provider.

The replacements in ``config/pronunciation.json`` apply to TTS INPUT
ONLY: script, subtitles and whiteboard text are never changed. This
module is the single implementation; ``providers/tts/muse_tts.py``
re-exports ``load_pronunciation`` / ``apply_pronunciation`` for
backwards compatibility, and the Sarvam, ElevenLabs and Piper
providers all call ``apply_pronunciation`` before synthesising, so a
respelling works identically whichever provider is active in
``config/providers.yaml``.

Source: ``output/jobs/m2-animated-ai-tools/pilot/pronunciation/PRONUNCIATION_GUIDE.md``
(ASR-checked 2026-11-17; only 3 respellings survived testing).
``match`` values: ``word`` = whole-word, case-sensitive;
``standalone_digit`` = the digit on its own, not part of a larger number.
"""
from __future__ import annotations

import json
import re
from pathlib import Path


def _default_pronunciation_path() -> Path:
    return Path(__file__).resolve().parents[2] / "config" / "pronunciation.json"


def load_pronunciation(mapping_path: str | Path | None = None) -> list[dict]:
    """Load the replacement list from config/pronunciation.json (data only)."""
    path = Path(mapping_path) if mapping_path else _default_pronunciation_path()
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return data["replacements"]


def apply_pronunciation(text: str, mapping: list[dict] | None = None) -> str:
    """Apply pronunciation respellings to TTS input text ONLY.

    Each mapping entry is ``{"find": ..., "replace": ...,
    "match": "word" | "standalone_digit"}``:

    - ``word``: whole-word, case-sensitive match (``\\b<find>\\b``).
    - ``standalone_digit``: the digit on its own, not part of a larger
      number (``5`` -> ``paanch``, but ``15`` and ``5.5`` are untouched).
    """
    if mapping is None:
        mapping = load_pronunciation()
    out = text
    for entry in mapping:
        find = entry["find"]
        match = entry.get("match", "word")
        if match == "standalone_digit":
            # Standalone digit only: not part of a larger number, including
            # decimals — "5" matches, "15", "5.5" and "1.5" do not, but a
            # sentence-final "5." does.
            pattern = r"(?<!\d)(?<!\d\.)" + re.escape(find) + r"(?!\d)(?!\.\d)"
        else:  # "word"
            pattern = r"\b" + re.escape(find) + r"\b"
        out = re.sub(pattern, entry["replace"], out)
    return out
