"""Storage provider registry (M7, WS-A): B2 + local-filesystem/public-URL.

Currently Backblaze B2 (private bucket + time-limited authorized
download URLs, Milestone 3 — see providers/storage/b2.py) and the
local provider (providers/storage/local.py). Factories are lazy so
importing this package never imports an implementation.
"""
from providers.registry import register_provider


def _b2(request_fn=None, raw_request_fn=None, **kwargs):
    from .b2 import (  # noqa: E402
        B2Error, credentials_from_env, mint_authorized_url, upload_file)
    from .base import StorageProvider  # noqa: E402
    import hashlib  # noqa: E402
    from pathlib import Path  # noqa: E402

    class B2StorageProvider(StorageProvider):
        def __init__(self):
            # Injectable transports (tests only): None means the real
            # urllib transports in providers/storage/b2.py.
            self._request_fn = request_fn
            self._raw_request_fn = raw_request_fn

        def name(self) -> str:
            return "b2"

        def public_url(self, bucket: str, file_key: str,
                       valid_seconds: int = 86400) -> str:
            return mint_authorized_url(bucket, file_key,
                                       valid_seconds=valid_seconds,
                                       request_fn=self._request_fn)

        def store_file(self, local_path: str | Path, bucket: str,
                       file_key: str) -> str:
            """Upload `local_path` to `bucket/file_key` (verified) and
            return its public URL. The upload goes through
            ``upload_file()`` with the credentials from
            ``credentials_from_env()``; the adapter additionally
            checks the returned SHA-256 against the local file's own
            SHA-256 (upload_file already verifies the stored bytes
            by download-back — this is the adapter's own check that
            the verified bytes are the local bytes) and refuses to
            mint a URL when the upload was not verified."""
            result = upload_file(
                bucket, file_key, local_path,
                request_fn=self._request_fn,
                raw_request_fn=self._raw_request_fn,
                **credentials_from_env())
            if not result.get("verified"):
                raise B2Error(
                    "Backblaze B2 upload of %r was not verified: "
                    "refusing to mint a URL for unverified bytes."
                    % file_key)
            local_sha256 = hashlib.sha256(
                Path(local_path).read_bytes()).hexdigest()
            if result.get("sha256") != local_sha256:
                raise B2Error(
                    "Backblaze B2 upload SHA-256 mismatch for %r: the "
                    "uploaded bytes do not match the local file."
                    % file_key)
            return self.public_url(bucket, file_key)

    return B2StorageProvider()


def _local(root_dir=None, public_base_url=None, **kwargs):
    from .local import LocalStorageProvider

    return LocalStorageProvider(root_dir=root_dir,
                                public_base_url=public_base_url)


register_provider("storage", "b2", _b2)
register_provider("storage", "local", _local)

