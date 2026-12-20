"""Backblaze B2 authorized download URLs for the private video bucket.

Milestone 3 hosting. The private B2 bucket — configured with the
``B2_BUCKET_NAME`` environment variable (which wins) or ``b2_bucket``
in config/instagram.yaml; see ``resolve_bucket()`` — is private and
encrypted, and no card is on file, so it cannot be made public
(Backblaze requires a payment history, or a small card payment
credited to the account, before a first public bucket). The literal
placeholder ``"your-bucket-name"`` is NOT a bucket: it is rejected
wherever a bucket name is resolved (``resolve_bucket()`` raises
B2Error for it), so a missing bucket configuration fails loudly
instead of minting against a bucket that is not the user's.

Meta still needs a URL it can fetch, so this module mints a
time-limited authorized download URL for one file in the private
bucket:

    b2_authorize_account
      -> b2_list_buckets (resolve the bucket name to its id)
      -> b2_get_download_authorization (token, valid 1 s - 7 days)
      -> {downloadUrl}/file/{bucket}/{file}?Authorization={token}

The URL is minted IMMEDIATELY before Meta container creation (see
scripts/publish.py) and is never stored: it expires, and it carries a
download token. The publish flow uploads the approved video file
itself with ``upload_file()`` in this module — which verifies the
stored bytes by SHA-256 after upload (download-back check), so the
bytes Meta fetches are proven to be the approved bytes — and then
mints the URL for the uploaded object. Nobody uploads the video by
hand in the B2 web console: the storage provider's ``store_file()``
(providers/storage/__init__.py) is the upload entry point.

``resolve_bucket()`` resolves the bucket name: ``B2_BUCKET_NAME``
first, then the ``b2_bucket`` config value, rejecting the literal
placeholder and raising B2Error when neither is configured.
``credentials_from_env()`` unifies the two credential paths for
``upload_file()`` / ``mint_authorized_url()``: it returns
``{"auth_header": ...}`` when ``B2_AUTH_HEADER`` is set (the vault
surrogate path, used verbatim), else ``{"key_id": ...,
"application_key": ...}`` when the env key pair is set, else raises
B2Error. Callers pass its return value as ``**kwargs``.

Credentials come from the environment (B2_KEY_ID / B2_APPLICATION_KEY),
written by the secure setup flow when the implementation is ready — never
paste a key in chat, never commit .env, never log a key or a token. No
credential exists yet: with none configured, minting fails loudly with a
plain message instead of silently degrading. ``credentials_from_env()``
is the single place that reads them (see its docstring).

There is a second credential path, ``auth_header``: callers that hold a
complete pre-built ``Authorization`` header value (for example the
``Basic <base64>`` string stored as one api_key connection in the Muse
vault, fetched as a surrogate) pass it to ``authorize()`` /
``mint_authorized_url()`` and it is used verbatim for the
b2_authorize_account call — no base64 step, no re-encoding, no prefix
added. The two paths are mutually exclusive: passing ``auth_header``
together with ``key_id`` or ``application_key`` raises B2Error.

Stdlib only (urllib). All HTTP is injectable via ``request_fn`` so tests
never touch Backblaze: request_fn(method, url, headers=None,
json_body=None) -> parsed JSON dict.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import urllib.error
import urllib.parse
import urllib.request

AUTH_URL = "https://api.backblazeb2.com/b2api/v3/b2_authorize_account"

# The literal placeholder bucket name. It is the value the public
# tree used to carry as the live default (redaction commit 850c7a0)
# and it is NOT a real bucket: resolve_bucket() rejects it wherever
# it appears, so a missing bucket configuration fails loudly instead
# of minting/uploading against a bucket that is not the user's.
PLACEHOLDER_BUCKET = "your-bucket-name"

# B2's ceiling for a download authorization: 604,800 s (7 days).
# publish.py uses 24 h by default — ample for a fetch that happens
# seconds after minting, short enough that a leaked link dies quickly.
DEFAULT_VALID_SECONDS = 86400
MAX_VALID_SECONDS = 604800


class B2Error(Exception):
    """Anything wrong with B2: missing credentials, unknown bucket,
    failed authorization, or a B2 API error. Never contains a key or
    a download token."""


def http_request(method: str, url: str, headers: dict | None = None,
                 json_body: dict | None = None,
                 timeout: int = 30) -> dict:
    """One JSON request to the B2 API. Returns the parsed JSON body.

    Raises B2Error on HTTP errors (with B2's own error message when the
    body parses) or on unparseable responses. The URL passed here never
    contains a credential or a token.
    """
    data = json.dumps(json_body).encode("utf-8") if json_body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8"))
            detail = payload.get("message") or payload.get("code") or ""
        except Exception:  # noqa: BLE001 - error body is best-effort
            detail = ""
        raise B2Error("B2 request failed: %s %s -> HTTP %s%s"
                      % (method, _safe_url(url), exc.code,
                         (" (%s)" % detail) if detail else ""))
    except urllib.error.URLError as exc:
        raise B2Error("B2 request failed: %s %s -> %s"
                      % (method, _safe_url(url), exc.reason))
    except (http.client.HTTPException, OSError) as exc:
        # Transport failures (e.g. RemoteDisconnected when the remote
        # end closes the connection without a response) are B2Errors,
        # not tracebacks: the caller prints them and exits cleanly.
        raise B2Error("B2 request failed: %s %s -> %s"
                      % (method, _safe_url(url), exc))


def _safe_url(url: str) -> str:
    """Strip any query string before a URL is used in an error message,
    so a download token can never leak into logs or tracebacks."""
    return url.split("?", 1)[0]


def load_b2_credentials() -> tuple[str, str]:
    """Read the B2 application key from the environment. Raises B2Error
    with a plain message when it is not configured — the key is created
    via the secure setup flow only when the implementation is ready."""
    key_id = os.environ.get("B2_KEY_ID", "").strip()
    application_key = os.environ.get("B2_APPLICATION_KEY", "").strip()
    if not key_id or not application_key:
        raise B2Error(
            "No Backblaze B2 application key is configured (B2_KEY_ID / "
            "B2_APPLICATION_KEY are empty). Create one via the secure "
            "setup flow when the implementation is ready; never paste a "
            "key in chat.")
    return key_id, application_key


def resolve_bucket(config_bucket: str | None = None) -> str:
    """Resolve the B2 bucket name. Precedence: (1) the
    ``B2_BUCKET_NAME`` environment variable when non-empty, (2) the
    ``config_bucket`` value (``b2_bucket`` from config/instagram.yaml)
    when non-empty. The literal placeholder ``PLACEHOLDER_BUCKET``
    (``"your-bucket-name"``) is rejected in either source — it is not
    a real bucket, and silently using it used to make the default
    publish path mint against a bucket that is not the user's. When
    neither source names a real bucket, raises B2Error telling the
    user to set ``B2_BUCKET_NAME`` or ``b2_bucket`` in
    config/instagram.yaml."""
    env_bucket = os.environ.get("B2_BUCKET_NAME", "").strip()
    if env_bucket == PLACEHOLDER_BUCKET:
        raise B2Error(
            "B2_BUCKET_NAME is set to the placeholder %r: replace it "
            "with the real Backblaze B2 bucket name (or unset it and "
            "set b2_bucket in config/instagram.yaml)."
            % PLACEHOLDER_BUCKET)
    if env_bucket:
        return env_bucket
    cfg_bucket = (config_bucket or "").strip()
    if cfg_bucket == PLACEHOLDER_BUCKET:
        raise B2Error(
            "config b2_bucket is set to the placeholder %r: replace it "
            "with the real Backblaze B2 bucket name (or set "
            "B2_BUCKET_NAME in the environment)."
            % PLACEHOLDER_BUCKET)
    if cfg_bucket:
        return cfg_bucket
    raise B2Error(
        "No Backblaze B2 bucket is configured: set B2_BUCKET_NAME in "
        "the environment or b2_bucket in config/instagram.yaml to the "
        "real bucket name. Publishing cannot proceed without one.")


def credentials_from_env() -> dict:
    """Return the credential kwargs for ``upload_file()`` /
    ``mint_authorized_url()`` from the environment, unifying the two
    credential paths. ``{"auth_header": ...}`` when ``B2_AUTH_HEADER``
    is set (the vault surrogate path, used verbatim — it wins over
    the key pair); else ``{"key_id": ..., "application_key": ...}``
    when ``B2_KEY_ID`` and ``B2_APPLICATION_KEY`` are both set.
    Raises B2Error when neither is configured. The message never
    contains a credential value."""
    auth_header = os.environ.get("B2_AUTH_HEADER", "").strip()
    if auth_header:
        return {"auth_header": auth_header}
    key_id = os.environ.get("B2_KEY_ID", "").strip()
    application_key = os.environ.get("B2_APPLICATION_KEY", "").strip()
    if key_id and application_key:
        return {"key_id": key_id, "application_key": application_key}
    raise B2Error(
        "No Backblaze B2 credential is configured: set B2_AUTH_HEADER "
        "(vault surrogate) or B2_KEY_ID and B2_APPLICATION_KEY in the "
        "environment. Never paste a key in chat.")


def authorize(key_id: str | None = None,
              application_key: str | None = None,
              request_fn=None, *, auth_header: str | None = None) -> dict:
    """b2_authorize_account. Returns the account record: apiUrl,
    downloadUrl, authorizationToken, accountId. The token is returned
    to the caller and never logged.

    With ``auth_header`` given, that value is used VERBATIM as the
    Authorization header for the call — no base64 step, no re-encoding,
    no prefix added. ``auth_header`` is mutually exclusive with
    ``key_id`` / ``application_key``: passing both raises B2Error.
    Without ``auth_header``, the header is built the usual way from
    ``key_id`` / ``application_key`` (``Basic base64(key:secret)``).
    """
    if auth_header is not None:
        if key_id is not None or application_key is not None:
            raise B2Error(
                "Pass either auth_header or key_id/application_key, "
                "not both.")
        header = auth_header
    else:
        credentials = base64.b64encode(
            ("%s:%s" % (key_id, application_key)).encode("utf-8")).decode("ascii")
        header = "Basic " + credentials
    request_fn = request_fn or http_request
    # B2's API server parses every POST body as JSON: an empty body is
    # rejected with HTTP 400 "object should start with brace" (verified
    # live 2026-11-17 — an empty-body probe and the real authorize call
    # both failed this way, while a "{}" body reached auth and returned
    # the expected 401 for a bad credential). The authorize call takes
    # no parameters, so the body is the empty object.
    return request_fn("POST", AUTH_URL,
                      headers={"Authorization": header}, json_body={})


def resolve_bucket_id(api_url: str, auth_token: str, account_id: str,
                      bucket_name: str, request_fn=None) -> str:
    """Resolve a bucket name to its B2 bucket id via b2_list_buckets."""
    request_fn = request_fn or http_request
    payload = request_fn(
        "POST", api_url + "/b2api/v3/b2_list_buckets",
        headers={"Authorization": auth_token},
        json_body={"accountId": account_id})
    for bucket in payload.get("buckets", []):
        if bucket.get("bucketName") == bucket_name:
            return bucket["bucketId"]
    raise B2Error("Backblaze B2 bucket %r not found in this account."
                  % bucket_name)


def _storage_api(account: dict) -> dict:
    """The storageApi block of an authorize response ({} if absent).

    The live B2 API nests apiUrl/downloadUrl/bucketId/bucketName under
    apiInfo.storageApi (verified live 2026-11-18); older responses carry
    apiUrl/downloadUrl top-level.
    """
    return (account.get("apiInfo") or {}).get("storageApi") or {}


def _storage_api_urls(account: dict) -> tuple[str, str]:
    """apiUrl + downloadUrl for an authorized account.

    Prefer the nested apiInfo.storageApi shape, fall back to the old
    top-level keys.
    """
    storage = _storage_api(account)
    api_url = storage.get("apiUrl") or account.get("apiUrl")
    download_url = storage.get("downloadUrl") or account.get("downloadUrl")
    if not api_url or not download_url:
        raise B2Error(
            "Backblaze B2 authorize response has no apiUrl/downloadUrl.")
    return api_url, download_url


def _raw_request(method: str, url: str, headers: dict | None = None,
                 data: bytes | None = None, timeout: int = 120) -> bytes:
    """One raw (non-JSON) request to B2, returning response bytes.

    Used for the binary upload and download-back verification, where
    the body is video bytes, not JSON. Errors are B2Errors whose
    message never contains a credential or token (the URL is stripped
    of its query string first)."""
    request = urllib.request.Request(url, data=data, method=method)
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        raise B2Error("B2 request failed: %s %s -> HTTP %s"
                      % (method, _safe_url(url), exc.code))
    except urllib.error.URLError as exc:
        raise B2Error("B2 request failed: %s %s -> %s"
                      % (method, _safe_url(url), exc.reason))
    except (http.client.HTTPException, OSError) as exc:
        raise B2Error("B2 request failed: %s %s -> %s"
                      % (method, _safe_url(url), exc))


def _authorize_account(key_id=None, application_key=None, request_fn=None,
                       auth_header=None) -> tuple[dict, str, str]:
    """Authorize and return (account, api_url, download_url)."""
    account = authorize(key_id, application_key, request_fn,
                        auth_header=auth_header)
    api_url, download_url = _storage_api_urls(account)
    return account, api_url, download_url


def _resolve_bucket_id_for_account(account: dict, api_url: str,
                                   bucket_name: str,
                                   request_fn=None) -> str:
    """Bucket id from the authorize response when it names the bucket,
    else via b2_list_buckets (same shortcut mint_authorized_url uses)."""
    storage = _storage_api(account)
    if storage.get("bucketName") == bucket_name and storage.get("bucketId"):
        return storage["bucketId"]
    return resolve_bucket_id(api_url, account["authorizationToken"],
                             account["accountId"], bucket_name, request_fn)


def download_file_bytes(bucket_name: str, file_key: str,
                        *, key_id: str | None = None,
                        application_key: str | None = None,
                        auth_header: str | None = None,
                        request_fn=None, raw_request_fn=None) -> bytes:
    """Download one file's bytes from a private B2 bucket.

    Uses the account authorization token against
    ``{downloadUrl}/file/{bucket}/{file_key}`` (b2_download_file_by_name
    semantics). The bytes are returned to the caller for hashing —
    never logged. ``raw_request_fn(method, url, headers, data) ->
    bytes`` is injectable so tests never touch Backblaze."""
    if auth_header is not None:
        if key_id is not None or application_key is not None:
            raise B2Error(
                "Pass either auth_header or key_id/application_key, "
                "not both.")
    elif key_id is None or application_key is None:
        key_id, application_key = load_b2_credentials()
    request_fn = request_fn or http_request
    raw_request_fn = raw_request_fn or _raw_request
    account, _api_url, download_url = _authorize_account(
        key_id, application_key, request_fn, auth_header)
    encoded_key = urllib.parse.quote(file_key, safe="/")
    url = "%s/file/%s/%s" % (download_url, bucket_name, encoded_key)
    return raw_request_fn(
        "GET", url,
        headers={"Authorization": account["authorizationToken"]},
        data=None)


def upload_file(bucket_name: str, file_key: str,
                data, *, key_id: str | None = None,
                application_key: str | None = None,
                auth_header: str | None = None,
                request_fn=None, raw_request_fn=None,
                content_type: str = "video/mp4",
                verify: bool = True) -> dict:
    """Upload bytes to a private B2 bucket and verify what landed.

    ``data`` is bytes, or a path (str/Path) to a file to read.
    Flow (b2_upload_file, stdlib only):
      authorize -> b2_get_upload_url -> POST the raw bytes to the
      upload URL -> compare the returned ``contentSha1`` with the
      SHA-1 of the uploaded bytes -> (when ``verify`` is True)
      download the object back and compare its SHA-256 with the
      SHA-256 of the uploaded bytes.

    The download-back SHA-256 check is what closes the substitution
    hole in the publish path: the platform proves the bytes Meta
    will fetch are the bytes that were approved, instead of trusting
    that the upload wrote what was sent. A mismatch at either step
    raises B2Error and the caller must treat the upload as failed
    (the object must not be published).

    Returns {"file_key", "file_id", "sha1", "sha256", "size_bytes",
    "verified": bool}. Credentials follow the same two paths as
    mint_authorized_url (env key pair, or a verbatim auth_header).
    """
    if isinstance(data, (str, os.PathLike)):
        with open(data, "rb") as fh:
            raw = fh.read()
    else:
        raw = bytes(data)
    sha1 = hashlib.sha1(raw).hexdigest()
    sha256 = hashlib.sha256(raw).hexdigest()
    if auth_header is not None:
        if key_id is not None or application_key is not None:
            raise B2Error(
                "Pass either auth_header or key_id/application_key, "
                "not both.")
    elif key_id is None or application_key is None:
        key_id, application_key = load_b2_credentials()
    request_fn = request_fn or http_request
    raw_request_fn = raw_request_fn or _raw_request
    account, api_url, _download_url = _authorize_account(
        key_id, application_key, request_fn, auth_header)
    auth_token = account["authorizationToken"]
    bucket_id = _resolve_bucket_id_for_account(
        account, api_url, bucket_name, request_fn)
    upload = request_fn(
        "POST", api_url + "/b2api/v3/b2_get_upload_url",
        headers={"Authorization": auth_token},
        json_body={"bucketId": bucket_id})
    upload_url = upload.get("uploadUrl")
    upload_token = upload.get("authorizationToken")
    if not upload_url or not upload_token:
        raise B2Error("Backblaze B2 b2_get_upload_url returned no "
                      "uploadUrl/authorizationToken.")
    response = raw_request_fn(
        "POST", upload_url,
        headers={"Authorization": upload_token,
                 "X-Bz-File-Name": urllib.parse.quote(file_key, safe="/"),
                 "Content-Type": content_type,
                 "X-Bz-Content-Sha1": sha1},
        data=raw)
    try:
        payload = json.loads(response.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise B2Error("Backblaze B2 upload returned an unparseable "
                      "response.") from exc
    if payload.get("contentSha1") not in (None, sha1):
        raise B2Error("Backblaze B2 upload SHA-1 mismatch for %r: "
                      "B2 stored a different object than was sent."
                      % file_key)
    verified = False
    if verify:
        downloaded = download_file_bytes(
            bucket_name, file_key, key_id=key_id,
            application_key=application_key, auth_header=auth_header,
            request_fn=request_fn, raw_request_fn=raw_request_fn)
        if hashlib.sha256(downloaded).hexdigest() != sha256:
            raise B2Error("Backblaze B2 upload verification failed for "
                          "%r: the bytes stored under the key do not "
                          "match the uploaded bytes (SHA-256 mismatch)."
                          % file_key)
        verified = True
    return {"file_key": file_key,
            "file_id": payload.get("fileId"),
            "sha1": sha1, "sha256": sha256,
            "size_bytes": len(raw), "verified": verified}


def mint_authorized_url(bucket_name: str, file_key: str,
                        valid_seconds: int = DEFAULT_VALID_SECONDS,
                        *, key_id: str | None = None,
                        application_key: str | None = None,
                        auth_header: str | None = None,
                        request_fn=None) -> str:
    """Mint a time-limited authorized download URL for one file in a
    private B2 bucket.

    ``valid_seconds`` is clamped to B2's range (1 - 604,800). Call this
    immediately before Meta container creation and use the URL once;
    never store it (it expires and it carries a download token).

    Credentials come from ``key_id`` / ``application_key`` (falling
    back to ``load_b2_credentials()`` from the environment), or from
    ``auth_header`` — a complete pre-built Authorization header value
    used verbatim for b2_authorize_account, with no base64 step and
    no credential lookup. ``auth_header`` and ``key_id`` /
    ``application_key`` are mutually exclusive; passing both raises
    B2Error.
    """
    if auth_header is not None:
        if key_id is not None or application_key is not None:
            raise B2Error(
                "Pass either auth_header or key_id/application_key, "
                "not both.")
    elif key_id is None or application_key is None:
        key_id, application_key = load_b2_credentials()
    valid_seconds = max(1, min(int(valid_seconds), MAX_VALID_SECONDS))
    request_fn = request_fn or http_request

    account = authorize(key_id, application_key, request_fn,
                        auth_header=auth_header)
    api_url, download_url = _storage_api_urls(account)
    auth_token = account["authorizationToken"]
    storage = _storage_api(account)
    if storage.get("bucketName") == bucket_name and storage.get("bucketId"):
        # The authorize response already names this key's bucket. Use
        # its bucketId directly: B2 rejects b2_list_buckets for this
        # token (verified live 2026-11-18: HTTP 401 even though the key
        # lists the listBuckets capability), while
        # b2_get_download_authorization with this bucketId succeeds.
        bucket_id = storage["bucketId"]
    else:
        bucket_id = resolve_bucket_id(api_url, auth_token,
                                      account["accountId"], bucket_name,
                                      request_fn)
    payload = request_fn(
        "POST", api_url + "/b2api/v3/b2_get_download_authorization",
        headers={"Authorization": auth_token},
        json_body={"bucketId": bucket_id,
                   "fileNamePrefix": file_key,
                   "validDurationInSeconds": valid_seconds})
    token = payload["authorizationToken"]
    encoded_key = urllib.parse.quote(file_key, safe="/")
    encoded_token = urllib.parse.quote(token, safe="")
    return ("%s/file/%s/%s?Authorization=%s"
            % (download_url, bucket_name, encoded_key,
               encoded_token))
