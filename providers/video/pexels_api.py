"""Pexels API video source (optional fallback only).

Only runs when PEXELS_API_KEY is set. Pexels API key issuance is currently
paused, so in Milestone 1 this provider is expected to raise and the local
stock source is the default. Manual download into assets/stock/ is preferred.
"""
from __future__ import annotations

import os
from pathlib import Path

import requests

from .base import VideoSource

API_URL = "https://api.pexels.com/videos/search"


class PexelsAPI(VideoSource):
    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or os.environ.get("PEXELS_API_KEY", "")
        if not self.api_key:
            raise RuntimeError(
                "PEXELS_API_KEY is not set. Pexels API key issuance is paused; "
                "download stock footage manually into assets/stock/ instead.")

    def get_clips(self, topic: str, count: int) -> list[Path]:
        resp = requests.get(API_URL, headers={"Authorization": self.api_key},
                            params={"query": topic, "per_page": count,
                                    "orientation": "portrait", "size": "medium"},
                            timeout=30)
        resp.raise_for_status()
        raise NotImplementedError(
            "Pexels search works, but downloading and indexing the returned "
            "clips into assets/stock/ is not wired up in Milestone 1. "
            "Download the clips manually instead.")

    def name(self) -> str:
        return "pexels_api"
