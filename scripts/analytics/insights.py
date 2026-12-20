"""Instagram Insights fetching for Milestone 4 (Analytics).

Lives in scripts/analytics/, NOT providers/instagram/: it is the analytics
consumer of the M3 Graph client, written against the M3 interface contract
(MILESTONE-3-PLAN.md §1/§4) before that client exists.

Contract:
- Host: graph.instagram.com (Instagram Login). Permission:
  instagram_business_manage_insights (+ instagram_business_basic, which
  every instagram_business_* permission depends on).
- Endpoints: GET /{ig-user-id}/insights (account) and
  GET /{ig-media-id}/insights (media). Media metrics requested:
  views, reach, likes, comments, shares, saved.
- The HTTP call is injected as request_fn(method, url, params) -> dict
  (parsed JSON). In production it is wired to the M3 Graph client; in
  tests it is a mock. No live Meta call is made from this module on its
  own.
- The token is loaded lazily (inside _load_token, never at module
  import) through the same plumbing the publish paths use: the
  configured login's provider from the frozen registry
  (providers/instagram/provider.py). Instagram Login loads via
  TokenStore + ensure_fresh_token (providers/instagram/tokens.py, the
  loader scripts/publish.py uses); Unified / Facebook Login read the
  provider's stored token from its environment variable
  (UNI_ACCESS_TOKEN / FB_ACCESS_TOKEN — the same variable
  scripts/publish_unified.py reads). No login ever falls back to
  another login's token store.
- KNOWN LIMIT (not fixed here): the HTTP transport below still speaks
  the Instagram Login contract — graph.instagram.com with the token as
  an `access_token` query parameter. A Unified (BISU) token must go as
  an Authorization: Bearer header to graph.facebook.com (live-verified
  rule, providers/instagram/unified.py) and its insights scope is
  instagram_manage_insights, not instagram_business_manage_insights.
  Reworking the insights transport per provider needs M8 live
  verification and is a separate work item; the token-loading bug
  fixed here is a precondition for it, not the whole job.
- If the insights permission is not granted / not offered in the
  dashboard (known docs inconsistency: Meta's Business Login page omits
  instagram_business_manage_insights while the Insights guides require
  it), metrics come back as UNAVAILABLE with a reason — never zeros.
- A Reel with no published Instagram media ID has NO metrics (not zeros).
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from .metrics import (
    REASON_NO_MEDIA,
    REASON_NO_PERMISSION,
    empty_snapshot,
    parse_account_insights,
    parse_media_insights,
    published_media_id,
)

API_VERSION = "v27.0"  # Current version in Meta's Content Publishing examples; confirm at M3 build time.
GRAPH_HOST = "https://graph.instagram.com"
MEDIA_METRICS = "views,reach,likes,comments,shares,saved"
ACCOUNT_METRICS = "reach"


class InsightsError(Exception):
    """A fetch failed (network, HTTP error, malformed response)."""


class InsightsUnavailable(Exception):
    """Insights cannot be fetched at all for this job/account.

    Distinct from InsightsError: the data is unavailable for a known
    reason (not published, permission not granted, no token stored) —
    not a transient failure worth retrying blindly.
    """


def http_request(method, url, params=None):
    """Real HTTP request function (stdlib urllib) for production wiring.

    request_fn signature: request_fn(method, url, params) -> parsed JSON.
    Raises InsightsError on HTTP/network failure, including Meta's error
    body when one is returned.
    """
    params = dict(params or {})
    if method.upper() == "GET" and params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        data = None
    else:
        data = urllib.parse.urlencode(params).encode("utf-8") if params else None
    req = urllib.request.Request(url, data=data, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        raise InsightsError(f"Graph API HTTP {exc.code}: {body[:500]}") from exc
    except urllib.error.URLError as exc:
        raise InsightsError(f"Graph API request failed: {exc}") from exc


def _load_token():
    """Load the access token for the configured Instagram login.

    The real plumbing, per login — never a new token path, never a
    fallback to another login's store:
    - "instagram": TokenStore + ensure_fresh_token from
      providers/instagram/tokens.py (exactly what scripts/publish.py
      uses: refresh when due, loud failure on missing/expired).
    - "unified" / "facebook": the provider's stored token, read from
      the environment variable named by
      provider.token_env_keys()["access_token"] (UNI_ACCESS_TOKEN /
      FB_ACCESS_TOKEN — the same variable scripts/publish_unified.py
      reads). No refresh is attempted: Unified's BISU token has no
      OAuth refresh grant, and there is no stored-token write path
      for the other logins here — a stale token fails loudly at Meta
      instead of being silently replaced.

    The provider modules are imported lazily, inside the function, so
    this module still imports cleanly without them. A missing token,
    an expired token, or an unknown configured login is
    InsightsUnavailable with the concrete next step — never a bare
    ImportError, never a silent fallback.
    """
    from providers.instagram.provider import get_provider_from_config
    from providers.instagram.tokens import TokenError

    try:
        provider = get_provider_from_config()
    except ValueError as exc:
        raise InsightsUnavailable(
            "Cannot load an insights token: %s" % exc) from exc

    if provider.name == "instagram":
        from providers.instagram.tokens import TokenStore, ensure_fresh_token
        try:
            return ensure_fresh_token(TokenStore())
        except TokenError as exc:
            raise InsightsUnavailable(str(exc)) from exc

    env_key = provider.token_env_keys()["access_token"]
    token = os.environ.get(env_key)
    if not token:
        raise InsightsUnavailable(
            "No %s access token is stored (env %s is unset). Complete "
            "the %s login flow first; no token is requested or stored "
            "via chat." % (provider.name, env_key, provider.name))
    return token


def fetch_insights(media_id, request_fn, ig_user_id=None, token=None,
                   permission_granted=True, job=None):
    """Fetch insights for one published Reel. Returns a metrics snapshot.

    - media_id: Instagram media ID of the published Reel (required).
    - request_fn: injected callable (method, url, params) -> parsed JSON.
    - ig_user_id: when given, account insights are fetched too and stored
      under snapshot["account"].
    - token: long-lived Instagram access token. When None, it is loaded
      lazily via _load_token() — the configured login's real token
      plumbing (TokenStore + ensure_fresh_token for Instagram Login;
      the provider's token env var for Unified / Facebook Login).
    - permission_granted: False when the dashboard does not offer/grant
      instagram_business_manage_insights — returns an unavailable
      snapshot, never zeros, and makes no API call.
    """
    if not media_id:
        raise InsightsUnavailable(REASON_NO_MEDIA)
    if not permission_granted:
        return empty_snapshot(job, media_id, reason=REASON_NO_PERMISSION)
    if token is None:
        token = _load_token()

    base = f"{GRAPH_HOST}/{API_VERSION}"
    try:
        media_payload = request_fn(
            "GET",
            f"{base}/{media_id}/insights",
            {"metric": MEDIA_METRICS, "access_token": token},
        )
    except InsightsError:
        raise
    except Exception as exc:  # A mock/transport failure is a fetch failure.
        raise InsightsError(f"insights request failed: {exc}") from exc
    _raise_on_meta_error(media_payload)

    snapshot = parse_media_insights(media_payload, job, media_id)

    if ig_user_id:
        account_payload = request_fn(
            "GET",
            f"{base}/{ig_user_id}/insights",
            {"metric": ACCOUNT_METRICS, "period": "day",
             "access_token": token},
        )
        _raise_on_meta_error(account_payload)
        snapshot["account"] = parse_account_insights(account_payload)
    return snapshot


def _raise_on_meta_error(payload):
    """Meta returns errors as {"error": {"code", "message", ...}} with HTTP 200
    in some paths. A permission error (code 10 / 200) is unavailability,
    not a number — surface it as such, never as zeros."""
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        err = payload["error"]
        code = err.get("code")
        message = err.get("message", "")
        if code in (10, 200):
            raise InsightsUnavailable(
                f"insights permission error from Meta (code {code}): {message}. "
                f"Check instagram_business_manage_insights in the dashboard."
            )
        raise InsightsError(f"Graph API error (code {code}): {message}")


def fetch_insights_for_job(job_dir, request_fn, token=None,
                           permission_granted=True):
    """Fetch insights for a job directory, enforcing the no-media-ID rule.

    Reads the job manifest. When the job has no published Instagram media
    ID (published is False/None, or has no media_id), returns an
    unavailable snapshot — NO metrics, not zeros — and makes no API call.
    The caller decides whether to save the snapshot (collect_and_save
    does; a pure read does not).
    """
    from pathlib import Path

    job_dir = Path(job_dir)
    manifest_path = job_dir / "manifest.json"
    if not manifest_path.exists():
        raise InsightsUnavailable(f"no manifest.json in {job_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    media_id = published_media_id(manifest)
    if not media_id:
        return empty_snapshot(
            manifest.get("job") or manifest.get("job_id") or job_dir.name,
            None, reason=REASON_NO_MEDIA,
        )
    ig_user_id = None
    published = manifest.get("published") or {}
    if isinstance(published, dict):
        ig_user_id = published.get("ig_user_id")
    return fetch_insights(
        media_id, request_fn, ig_user_id=ig_user_id, token=token,
        permission_granted=permission_granted,
        job=manifest.get("job") or manifest.get("job_id") or job_dir.name,
    )


def collect_and_save(job_dir, request_fn, token=None, permission_granted=True):
    """Fetch a job's insights and append the snapshot to metrics.json.

    Returns the snapshot. Raises InsightsUnavailable / InsightsError on
    failure; nothing is saved on failure, so a failed fetch never writes
    a zero-filled snapshot.
    """
    from .metrics import save_metrics

    snapshot = fetch_insights_for_job(
        job_dir, request_fn, token=token,
        permission_granted=permission_granted,
    )
    save_metrics(job_dir, snapshot)
    return snapshot
