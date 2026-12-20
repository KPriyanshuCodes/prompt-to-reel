"""Local-filesystem / public-URL storage provider (M7, WS-A).

Free/local default for users who already serve files from a public
directory (e.g. a static host, or a local folder synced to one):
`store_file` copies the video into `<root>/<bucket>/<file_key>` and
`public_url` returns `<public_base_url>/<bucket>/<file_key>`.

No card, no account, no upload API — the user controls the serving.
If no `public_base_url` is configured, public_url fails loudly
instead of returning a URL Meta cannot fetch.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from .base import StorageProvider


class LocalStorageProvider(StorageProvider):
    def __init__(self, root_dir: str | Path | None = None,
                 public_base_url: str | None = None):
        self.root_dir = Path(root_dir) if root_dir else None
        self.public_base_url = (public_base_url or "").rstrip("/")

    def name(self) -> str:
        return "local"

    def public_url(self, bucket: str, file_key: str,
                   valid_seconds: int = 86400) -> str:
        if not self.public_base_url:
            raise ValueError(
                "local storage provider needs a public_base_url "
                "(storage_public_base_url in config/providers.yaml): "
                "without a public URL Meta cannot fetch the video.")
        return f"{self.public_base_url}/{bucket}/{file_key}"

    def store_file(self, local_path: str | Path, bucket: str,
                   file_key: str) -> str:
        if self.root_dir is None:
            raise ValueError(
                "local storage provider needs a root_dir "
                "(storage_root_dir in config/providers.yaml) to store files.")
        dest = self.root_dir / bucket / file_key
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(str(local_path), str(dest))
        return self.public_url(bucket, file_key)
