"""Instagram Graph API client — Instagram Login (graph.instagram.com).

Milestone 3. Verified against Meta's official docs 2026-11-17
(MILESTONE-3-PLAN.md; research report in
~/workspace/research_notes/instagram-login-m3-verification-20261117-0147/report.md).

- API version pinned to v27.0 (released Nov 4, 2026; current at build time).
  Re-check the changelog before bumping it.
- Login: Instagram Login only. Facebook Login is a documented fallback and
  is NOT implemented here (resumable upload, Page tokens, and Facebook
  Login scopes are out of scope for this client).
- Publishing: container -> poll -> publish. The video MUST be at a
  publicly accessible URL — Meta fetches it; there is no direct upload on
  Instagram Login and no resumable upload on this path.
- Quota is read live from GET /{ig-id}/content_publishing_limit at runtime.
  Meta's own docs contradict themselves (100 vs 50 posts/24h), so no quota
  number is hard-coded anywhere in this file.
- Rate limits: on HTTP 429, or when the X-Business-Use-Case-Usage header
  reports time to regain access, this client STOPS with RateLimitError and
  never retries around the limit.
- No token value is ever logged or included in an error message.
"""
from __future__ import annotations

import json
import subprocess
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import requests
from scripts import media_bins

API_VERSION = "v27.0"
GRAPH_HOST = "https://graph.instagram.com"
AUTHORIZE_URL = "https://www.instagram.com/oauth/authorize"
CODE_TOKEN_URL = "https://api.instagram.com/oauth/access_token"
LONG_LIVED_URL = "https://graph.instagram.com/access_token"

SCOPES = ["instagram_business_basic", "instagram_business_content_publish"]
INSIGHTS_SCOPE = "instagram_business_manage_insights"

# Reels media limits (IG User Media reference, as quoted verbatim by
# multiple secondary sources — the official reference page returned 403 to
# the researcher, so re-check it before changing these numbers):
# MOV/MP4, H.264 or HEVC + AAC, 23-60 fps, max 1920 px wide, 3 s-15 min,
# <= 300 MB. This project publishes 1080x1920 H.264+AAC MP4.
MAX_DURATION_S = 15 * 60
MIN_DURATION_S = 3
MAX_SIZE_BYTES = 300 * 1024 * 1024
MAX_WIDTH_PX = 1920
EXPECTED_WIDTH = 1080
EXPECTED_HEIGHT = 1920

POLL_INTERVAL_S = 60
POLL_MAX_ATTEMPTS = 5  # Meta: query once per minute, for no more than 5 min.
CONTAINER_EXPIRY_HOURS = 24


class GraphAPIError(RuntimeError):
    """A Meta API call failed. Carries Meta's error code/message, never a token."""

    def __init__(self, message: str, status: int | None = None,
                 transient: bool = False):
        super().__init__(message)
        self.status = status
        self.transient = transient  # True only for 5xx / network errors.


class RateLimitError(GraphAPIError):
    """Meta rate-limited the call. Stop; do not retry around the limit."""

    def __init__(self, message: str, regain_in_s: int | None = None):
        super().__init__(message, status=429, transient=False)
        self.regain_in_s = regain_in_s


class ContainerError(GraphAPIError):
    """The media container failed, expired, or never became ready."""


class MediaValidationError(ValueError):
    """The Reel file or video URL does not meet Meta's publishing rules."""


# ---------------------------------------------------------------------------
# OAuth (Instagram Login)
# ---------------------------------------------------------------------------

def build_authorize_url(ig_app_id: str, redirect_uri: str,
                        scopes: list[str] | None = None,
                        state: str | None = None,
                        force_reauth: bool = False,
                        enable_fb_login: bool | None = None) -> str:
    """Build the Instagram Login authorize URL.

    ``ig_app_id`` is the Instagram App ID (Instagram product > API setup
    with Instagram Login), NOT the Meta App ID. Using the Meta App ID here
    fails. ``redirect_uri`` must exactly match a Valid OAuth Redirect URI
    in the dashboard.
    """
    if not ig_app_id:
        raise ValueError("Instagram App ID is required (IG_APP_ID).")
    if not redirect_uri:
        raise ValueError("redirect_uri is required.")
    params = {
        "client_id": ig_app_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": ",".join(scopes or SCOPES),
    }
    if state:
        params["state"] = state
    if force_reauth:
        params["force_reauth"] = "true"
    if enable_fb_login is not None:
        params["enable_fb_login"] = "true" if enable_fb_login else "false"
    return AUTHORIZE_URL + "?" + urllib.parse.urlencode(params)


def strip_code(code: str) -> str:
    """Strip Meta's trailing '#_' from a returned authorization code."""
    return code[:-2] if code.endswith("#_") else code


def exchange_code_for_short_token(code: str, ig_app_id: str,
                                  ig_app_secret: str, redirect_uri: str,
                                  http_post=requests.post) -> dict:
    """Exchange a 1-hour, single-use authorization code for a short-lived
    (1-hour) token. Returns {"access_token", "user_id", "permissions"}."""
    code = strip_code(code)
    try:
        resp = http_post(
            CODE_TOKEN_URL,
            data={"client_id": ig_app_id,
                  "client_secret": ig_app_secret,
                  "grant_type": "authorization_code",
                  "redirect_uri": redirect_uri,
                  "code": code},
            timeout=30,
        )
    except Exception as exc:  # noqa: BLE001
        raise GraphAPIError("Code exchange failed: could not reach Meta (%s)."
                            % type(exc).__name__, transient=True)
    data = _json_or_error(resp, "code exchange")
    if "access_token" not in data or "user_id" not in data:
        raise GraphAPIError("Code exchange returned no access_token/user_id.")
    return {"access_token": data["access_token"],
            "user_id": str(data["user_id"]),
            "permissions": data.get("permissions", [])}


def exchange_for_long_lived_token(short_token: str, app_secret: str,
                                  http_get=requests.get) -> dict:
    """Exchange a short-lived token for a 60-day long-lived token.
    Returns {"access_token", "expires_in"} (expires_in in seconds)."""
    try:
        resp = http_get(
            LONG_LIVED_URL,
            params={"grant_type": "ig_exchange_token",
                    "client_secret": app_secret,
                    "access_token": short_token},
            timeout=30,
        )
    except Exception as exc:  # noqa: BLE001
        raise GraphAPIError("Long-lived exchange failed: could not reach "
                            "Meta (%s)." % type(exc).__name__, transient=True)
    data = _json_or_error(resp, "long-lived token exchange")
    if "access_token" not in data or "expires_in" not in data:
        raise GraphAPIError("Long-lived exchange returned no access_token/"
                            "expires_in.")
    return {"access_token": data["access_token"],
            "expires_in": int(data["expires_in"])}


# ---------------------------------------------------------------------------
# Media validation
# ---------------------------------------------------------------------------

def validate_video_url(video_url: str) -> None:
    """The video must be at a publicly accessible HTTPS URL: Meta fetches
    it, and localhost / private / auth-gated URLs fail."""
    parsed = urllib.parse.urlparse(video_url)
    if parsed.scheme != "https":
        raise MediaValidationError(
            "video_url must be https (got scheme %r). Meta fetches the "
            "video from a public server; http/local URLs are not accepted."
            % parsed.scheme)
    host = (parsed.hostname or "").lower()
    if not host or host in ("localhost",):
        raise MediaValidationError("video_url must be publicly accessible, "
                                   "not localhost.")
    if host.startswith(("127.", "10.", "192.168.")):
        raise MediaValidationError("video_url must be publicly accessible, "
                                   "not a private address.")
    if host.startswith("172."):
        # 172.16.0.0/12 is private; 172.15.x and below / 172.32+ are public.
        parts = host.split(".")
        if len(parts) == 4 and parts[1].isdigit() and 16 <= int(parts[1]) <= 31:
            raise MediaValidationError("video_url must be publicly "
                                       "accessible, not a private address.")
    if not parsed.path:
        raise MediaValidationError("video_url must point at a video file.")


def probe_video(path: str | Path) -> dict:
    """ffprobe a local video file (same pattern as scripts/qc/check_job.py)."""
    path = Path(path)
    if not path.is_file():
        raise MediaValidationError("Video file not found: %s" % path)
    proc = subprocess.run(
        [media_bins.ffprobe(), "-v", "error", "-show_streams", "-show_format",
         "-of", "json", str(path)],
        capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise MediaValidationError("ffprobe failed for %s: %s"
                                   % (path, proc.stderr.strip()))
    return json.loads(proc.stdout)


def validate_reel_file(path: str | Path, probe: dict | None = None) -> dict:
    """Validate a local Reel against Meta's publishing rules before any
    upload is attempted. Returns the probe dict. Raises MediaValidationError
    on the first failure — nothing is uploaded."""
    path = Path(path)
    if path.suffix.lower() not in (".mp4", ".mov"):
        raise MediaValidationError("Reel must be MP4 or MOV (got %s)."
                                   % path.suffix)
    size = path.stat().st_size
    if size > MAX_SIZE_BYTES:
        raise MediaValidationError(
            "Reel is %.1f MB, over Meta's 300 MB limit."
            % (size / 1024 / 1024))
    probe = probe or probe_video(path)
    streams = probe.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        raise MediaValidationError("Reel has no video stream.")
    if audio is None:
        raise MediaValidationError("Reel has no audio stream.")
    if video.get("codec_name") not in ("h264", "hevc"):
        raise MediaValidationError("Video codec must be H.264 or HEVC (got %s)."
                                   % video.get("codec_name"))
    if audio.get("codec_name") != "aac":
        raise MediaValidationError("Audio codec must be AAC (got %s)."
                                   % audio.get("codec_name"))
    width = int(video.get("width", 0))
    height = int(video.get("height", 0))
    if width > MAX_WIDTH_PX:
        raise MediaValidationError("Video width %d px exceeds Meta's 1920 px "
                                   "maximum." % width)
    if (width, height) != (EXPECTED_WIDTH, EXPECTED_HEIGHT):
        raise MediaValidationError(
            "Expected 1080x1920 vertical video (got %dx%d). This project "
            "publishes 1080x1920 Reels only." % (width, height))
    duration = float(probe.get("format", {}).get("duration", 0) or 0)
    if not MIN_DURATION_S <= duration <= MAX_DURATION_S:
        raise MediaValidationError(
            "Reel duration %.1f s is outside Meta's 3 s-15 min range."
            % duration)
    return probe


# ---------------------------------------------------------------------------
# Graph client
# ---------------------------------------------------------------------------

class InstagramGraphClient:
    """Instagram Login client (graph.instagram.com, API v27.0).

    ``http`` is any object with .get/.post matching requests' signatures
    (used for mocked tests); defaults to the requests module. ``sleep`` is
    injectable so poll tests do not wait a minute per attempt.
    """

    def __init__(self, access_token: str, ig_user_id: str,
                 http=None, sleep: Callable[[float], None] | None = None):
        if not access_token:
            raise ValueError("An Instagram access token is required.")
        if not ig_user_id:
            raise ValueError("An Instagram user id is required.")
        self.access_token = access_token
        self.ig_user_id = str(ig_user_id)
        self.http = http or requests
        self.sleep = sleep or time.sleep

    def _url(self, *parts: str) -> str:
        return "/".join([GRAPH_HOST, API_VERSION] + [str(p) for p in parts])

    def _check_rate_limit(self, resp) -> None:
        """Stop on rate limits. Never retry around them."""
        usage = resp.headers.get("X-Business-Use-Case-Usage", "")
        if resp.status_code == 429 or "estimated_time_to_regain_access" in usage:
            regain = None
            try:
                parsed = json.loads(usage) if usage.startswith("{") else {}
                regain = parsed.get("estimated_time_to_regain_access")
            except (ValueError, TypeError):
                regain = None
            raise RateLimitError(
                "Meta rate limit reached (HTTP %d). Stopping — do not retry "
                "around a rate limit. %s"
                % (resp.status_code,
                   ("Estimated time to regain access: %s s." % regain)
                   if regain is not None else ""),
                regain_in_s=regain)

    def _json_or_error(self, resp, action: str) -> dict:
        self._check_rate_limit(resp)
        data = _json_or_error(resp, action)
        return data

    def _get(self, *parts: str, params: dict | None = None) -> dict:
        params = dict(params or {})
        params["access_token"] = self.access_token
        try:
            resp = self.http.get(self._url(*parts), params=params, timeout=60)
        except Exception as exc:  # noqa: BLE001
            raise GraphAPIError("GET %s failed: could not reach Meta (%s)."
                                % ("/".join(parts), type(exc).__name__),
                                transient=True)
        return self._json_or_error(resp, "GET " + "/".join(parts))

    def _post(self, *parts: str, data: dict | None = None) -> dict:
        payload = dict(data or {})
        payload["access_token"] = self.access_token
        try:
            resp = self.http.post(self._url(*parts), data=payload, timeout=60)
        except Exception as exc:  # noqa: BLE001
            raise GraphAPIError("POST %s failed: could not reach Meta (%s)."
                                % ("/".join(parts), type(exc).__name__),
                                transient=True)
        return self._json_or_error(resp, "POST " + "/".join(parts))

    # -- quota -------------------------------------------------------------
    def get_publishing_quota(self) -> dict:
        """Read the live publishing quota. Meta's docs contradict themselves
        (100 vs 50 posts/24h), so the returned values are used as-is and
        never replaced by a hard-coded number."""
        return self._get(self.ig_user_id, "content_publishing_limit")

    # -- publishing --------------------------------------------------------
    def create_container(self, video_url: str, caption: str | None = None,
                         cover_url: str | None = None,
                         thumb_offset: int | None = None,
                         share_to_feed: bool | None = None,
                         is_ai_generated: bool | None = None) -> str:
        """Create a Reels media container. Returns the container id."""
        validate_video_url(video_url)
        data: dict = {"media_type": "REELS", "video_url": video_url}
        if caption:
            if len(caption) > 2200:
                raise MediaValidationError("Caption is %d chars, over Meta's "
                                           "2,200-char limit." % len(caption))
            data["caption"] = caption
        if cover_url:
            data["cover_url"] = cover_url
        if thumb_offset is not None:
            data["thumb_offset"] = str(thumb_offset)
        if share_to_feed is not None:
            data["share_to_feed"] = "true" if share_to_feed else "false"
        if is_ai_generated is not None:
            data["is_ai_generated"] = "true" if is_ai_generated else "false"
        result = self._post(self.ig_user_id, "media", data=data)
        if "id" not in result:
            raise GraphAPIError("Container creation returned no id.")
        return str(result["id"])

    def get_container_status(self, container_id: str) -> str:
        """Return the container status_code (FINISHED / IN_PROGRESS /
        ERROR / EXPIRED / PUBLISHED)."""
        result = self._get(container_id, params={"fields": "status_code"})
        return str(result.get("status_code", ""))

    def wait_for_container(self, container_id: str,
                           max_attempts: int = POLL_MAX_ATTEMPTS,
                           interval_s: float = POLL_INTERVAL_S) -> str:
        """Poll once per interval until FINISHED. Raises ContainerError on
        ERROR, EXPIRED, or timeout (containers expire after 24h)."""
        for attempt in range(1, max_attempts + 1):
            status = self.get_container_status(container_id)
            if status == "FINISHED":
                return status
            if status == "PUBLISHED":
                return status
            if status == "ERROR":
                raise ContainerError(
                    "Media container %s failed (status ERROR). The video "
                    "was not published." % container_id)
            if status == "EXPIRED":
                raise ContainerError(
                    "Media container %s expired (containers expire after "
                    "24 hours if not published)." % container_id)
            if attempt < max_attempts:
                self.sleep(interval_s)
        raise ContainerError(
            "Media container %s was not FINISHED after %d polls "
            "(once per minute, max 5 minutes per Meta's guidance). "
            "The video was not published." % (container_id, max_attempts))

    def publish_container(self, container_id: str) -> str:
        """Publish a FINISHED container. Returns the Instagram media id."""
        result = self._post(self.ig_user_id, "media_publish",
                            data={"creation_id": container_id})
        if "id" not in result:
            raise GraphAPIError("Publish returned no media id.")
        return str(result["id"])

    def get_media(self, media_id: str) -> dict:
        """Fetch a published media object (used to verify the publish)."""
        return self._get(media_id, params={
            "fields": "id,media_type,media_product_type,permalink,timestamp,caption"})

    def publish_reel(self, video_url: str, caption: str | None = None,
                     cover_url: str | None = None,
                     **kwargs) -> dict:
        """Full flow: quota check -> container -> poll -> publish -> verify.

        Returns {"container_id", "media_id", "permalink",
        "media_product_type"}. Raises before publishing on any failure;
        nothing is published unless every step succeeds.

        ``on_progress`` (optional, passed via kwargs so this signature
        stays identical to the frozen GraphClientProtocol) is called
        with ("container", container_id) as soon as the container is
        created and with ("media", media_id) as soon as
        publish_container returns, so the caller can persist both ids
        durably before the fetch-back verification runs. The fetched
        media object is validated by validate_published_media()
        BEFORE this returns, so a failed verification can never be
        recorded as a publish.
        """
        on_progress = kwargs.pop("on_progress", None)
        quota = self.get_publishing_quota()
        usage = quota.get("quota_usage")
        total = quota.get("quota_total")
        if usage is not None and total is not None and usage >= total:
            raise GraphAPIError(
                "Publishing quota exhausted (%s/%s in the rolling 24h "
                "window). Not publishing." % (usage, total))
        container_id = self.create_container(video_url, caption=caption,
                                             cover_url=cover_url, **kwargs)
        if on_progress is not None:
            on_progress("container", container_id)
        self.wait_for_container(container_id)
        media_id = self.publish_container(container_id)
        if on_progress is not None:
            on_progress("media", media_id)
        media = self.get_media(media_id)
        validate_published_media(media, media_id)
        return {"container_id": container_id,
                "media_id": media_id,
                "permalink": media.get("permalink"),
                "media_product_type": media.get("media_product_type"),
                "media_type": media.get("media_type")}


def validate_published_media(media: dict, media_id: str) -> dict:
    """Validate a fetch-back media object before it is recorded as a
    publish (publishing-policy point 8).

    Checks: the returned id (as a string) equals the published media
    id; the permalink is a non-empty ``https://www.instagram.com/``
    URL; ``media_product_type`` is ``"REELS"``. ``media_type`` is
    only the underlying type — ``"VIDEO"`` there never substitutes
    for the ``"REELS"`` product type — but when it is present it
    must be ``"VIDEO"``. Raises GraphAPIError describing the failed
    check(s) and the fetched object (never a token) on any failure.
    Returns the media object unchanged when it validates.
    """
    problems: list[str] = []
    if not isinstance(media, dict):
        raise GraphAPIError(
            "Publish verification failed for media id %s: Meta returned "
            "no media object (%r)." % (media_id, media))
    if str(media.get("id")) != str(media_id):
        problems.append("id %r does not match the published media id %r"
                        % (media.get("id"), media_id))
    permalink = media.get("permalink")
    if (not isinstance(permalink, str) or not permalink
            or not permalink.startswith("https://www.instagram.com/")):
        problems.append("permalink %r is not a non-empty "
                        "https://www.instagram.com/ URL" % (permalink,))
    if media.get("media_product_type") != "REELS":
        problems.append("media_product_type %r is not 'REELS'"
                        % (media.get("media_product_type"),))
    media_type = media.get("media_type")
    if media_type is not None and media_type != "VIDEO":
        problems.append("media_type %r is not 'VIDEO'" % (media_type,))
    if problems:
        raise GraphAPIError(
            "Publish verification failed for media id %s: %s. Fetched "
            "object: %r" % (media_id, "; ".join(problems), media))
    return media


def _json_or_error(resp, action: str) -> dict:
    """Parse a Meta response, raising GraphAPIError on HTTP errors.

    5xx is transient (safe to retry once); 4xx is not. HTTP 429 is a rate
    limit: stop, never retry around it. The error text comes from Meta's
    own payload; no token is ever in it."""
    if resp.status_code == 429:
        raise RateLimitError(
            "%s failed (HTTP 429). Meta rate limit reached — stopping, "
            "do not retry around a rate limit." % action)
    try:
        data = resp.json()
    except ValueError:
        raise GraphAPIError(
            "%s failed (HTTP %d, non-JSON response)." % (action, resp.status_code),
            status=resp.status_code, transient=resp.status_code >= 500)
    if resp.status_code >= 400:
        err = data.get("error", {}) if isinstance(data, dict) else {}
        msg = err.get("message") or data.get("message") or "unknown error"
        code = err.get("code")
        raise GraphAPIError(
            "%s failed (HTTP %d%s): %s"
            % (action, resp.status_code,
               (" code %s" % code) if code is not None else "", msg),
            status=resp.status_code, transient=resp.status_code >= 500)
    if not isinstance(data, dict):
        raise GraphAPIError("%s returned an unexpected response." % action)
    return data


def load_config(path: str | Path | None = None) -> dict:
    """Load config/instagram.yaml (defaults if the file is absent).

    Minimal YAML subset: only top-level `key: value` and `key:` list items
    are parsed — the file is project config, not arbitrary YAML.
    """
    defaults = {
        "login": "instagram",
        "api_version": API_VERSION,
        "graph_host": GRAPH_HOST,
        "scopes": list(SCOPES),
        "insights_scope": INSIGHTS_SCOPE,
        "poll_interval_s": POLL_INTERVAL_S,
        "poll_max_attempts": POLL_MAX_ATTEMPTS,
        # Video hosting — private Backblaze B2 bucket (see
        # providers/storage/b2.py). Flat keys: this loader only parses
        # top-level `key: value` lines. Empty means unconfigured:
        # the bucket is resolved by providers/storage/b2.py
        # resolve_bucket() (B2_BUCKET_NAME env var wins over this
        # value) and the literal placeholder "your-bucket-name" is
        # rejected there — never default to it.
        "b2_bucket": "",
        "b2_url_valid_seconds": 86400,
    }
    cfg_path = Path(path) if path else Path(__file__).resolve().parents[2] / "config" / "instagram.yaml"
    if not cfg_path.is_file():
        return defaults
    current_key: str | None = None
    for raw in cfg_path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        if line.startswith("  - ") or line.startswith("- "):
            if current_key == "scopes":
                defaults["scopes"].append(line.strip()[2:].strip())
            continue
        if ":" in line:
            key, _, value = line.partition(":")
            key = key.strip()
            value = value.strip()
            if key in defaults and isinstance(defaults[key], list):
                defaults[key] = []
                current_key = key
                if value:
                    defaults[key].append(value)
                continue
            current_key = None
            if key in defaults:
                if value in ("true", "false"):
                    defaults[key] = value == "true"
                elif value.isdigit():
                    defaults[key] = int(value)
                elif value:
                    defaults[key] = value
    return defaults
