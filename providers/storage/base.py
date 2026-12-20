"""Storage provider interface (M7, WS-A, §2.5).

Two implementations: Backblaze B2 (private bucket + time-limited
authorized download URL, built in M3) and local-filesystem /
public-URL (a file served from a public directory the user
controls). Both satisfy the same contract: given a bucket and a
file key, return a URL Meta can fetch. No provider ever stores a
minted URL — B2 URLs expire and carry a download token.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class StorageProvider(ABC):
    """Host a finished video file at a public URL Meta can fetch."""

    @abstractmethod
    def name(self) -> str:
        """Short provider name, e.g. 'b2'."""

    @abstractmethod
    def public_url(self, bucket: str, file_key: str,
                   valid_seconds: int = 86400) -> str:
        """Return a fetchable URL for `file_key` in `bucket`."""

    def store_file(self, local_path: str | Path, bucket: str,
                   file_key: str) -> str:
        """Copy/upload `local_path` to `bucket/file_key` and return its
        public URL. The base default raises: a provider that cannot
        upload must say so, never mint a URL for a file that was not
        uploaded (the old default did exactly that for B2)."""
        raise NotImplementedError(
            "store_file must be implemented by the provider — the "
            "default must never mint a URL for a file that was not "
            "uploaded")
