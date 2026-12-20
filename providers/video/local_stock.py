"""Local stock footage source (default in Milestone 1).

Reads clips from assets/stock/ and their metadata from
assets/stock/sources.json (a list of {"file": ..., "tags": [...], "source": ...}).
Clips are manually downloaded (e.g. from Pexels) — no API key needed.
"""
from __future__ import annotations

import json
from pathlib import Path

from .base import VideoSource

VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv"}


class LocalStock(VideoSource):
    def __init__(self, stock_dir: str | Path | None = None):
        self.stock_dir = Path(stock_dir) if stock_dir else Path(__file__).resolve().parents[2] / "assets" / "stock"
        self.index_path = self.stock_dir / "sources.json"

    def _index(self) -> list[dict]:
        if not self.index_path.exists():
            return []
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return []
        return data if isinstance(data, list) else []

    def get_clips(self, topic: str, count: int) -> list[Path]:
        entries = self._index()
        topic_words = {w.lower() for w in topic.replace(",", " ").split() if len(w) > 2}
        scored: list[tuple[int, Path]] = []
        for entry in entries:
            path = self.stock_dir / entry.get("file", "")
            if not path.exists() or path.suffix.lower() not in VIDEO_EXTS:
                continue
            tags = {str(t).lower() for t in entry.get("tags", [])}
            scored.append((len(topic_words & tags), path))
        scored.sort(key=lambda item: (-item[0], item[1].name))
        clips = [p for _, p in scored]
        if not clips:  # fall back to any clip on disk, in name order
            clips = sorted(p for p in self.stock_dir.iterdir()
                           if p.is_file() and p.suffix.lower() in VIDEO_EXTS)
        return clips[:count]

    def name(self) -> str:
        return "local_stock"
