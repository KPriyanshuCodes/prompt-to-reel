"""Facebook Login provider (graph.facebook.com, API v27.0) — M7, WS-B.

Mock-verified ONLY. No live Meta call is made by this module, and no
live verification is claimed. Live verification belongs to WS-D / M8
and needs Gate 1 facts this module does not have (see the M8 items
in docs/auth-providers.md).

Model (frozen contract, docs/interfaces/auth-provider.md §"Per-provider
facts", PRODUCT-ARCHITECTURE.md §5.1–§5.2):

- Host ``graph.facebook.com`` (not ``graph.instagram.com``).
- Token: Facebook User or Page token. Unlike Unified Login's BISU
  token, this token IS refreshable through the OAuth exchange
  (``grant_type=fb_exchange_token``) — ``refresh_token()`` and
  ``exchange_for_long_lived()`` delegate to that same pattern, in
  the same shape as the M3 Instagram Login refresh
  (``providers/instagram/tokens.py``): a failed refresh raises
  ``TokenRefreshError`` and the stored token is unchanged.
- Scopes (publish path, contract names): ``instagram_basic`` +
  ``instagram_content_publish`` + ``pages_read_engagement``.
  Insights scope: ``instagram_manage_insights`` (same permission
  name as under the other logins — verify at M8 along with the
  publish scopes).
- Account discovery: the Page-linked Instagram accounts, via
  ``GET /me/accounts`` — each Page's
  ``instagram_business_account{id,username}``. Pages with no linked
  Instagram account are skipped; a token with no linked account
  discovers an empty list (not an error).
- Prerequisite: a linked Facebook Page. Facebook Login is the
  fallback offered by the dashboard today (2026-11-17) and is
  verifiable immediately, but it only publishes to Instagram
  accounts linked to a Facebook Page the authorizing user manages.
  If no Page is linked, ``discover_accounts()`` returns [] and
  publishing has nowhere to go — that is a configuration fact to
  fix in the dashboard, not a code error to paper over.

Reuse: the publish path is NOT rebuilt here. ``make_client()``
returns a ``InstagramGraphClient`` subclass that overrides only
``_url()`` to point at ``graph.facebook.com`` — quota, container
creation/polling/publishing, validation, and rate-limit handling
are all inherited unchanged from ``providers/instagram/graph.py``.
Code exchange / long-lived exchange reuse ``graph._json_or_error``
for the error contract (5xx transient, 4xx not, 429 is a
rate-limit stop).

Token values are NEVER logged and NEVER appear in an error message.
"""
from __future__ import annotations

import urllib.parse
from typing import Callable

import requests

from providers.instagram import graph as _graph
from providers.instagram import provider as _provider
from providers.instagram.provider import AuthProvider, GraphClientProtocol
from providers.instagram.tokens import TokenRefreshError

GRAPH_HOST = "https://graph.facebook.com"
API_VERSION = _graph.API_VERSION  # pinned v27.0, same as the frozen contract
AUTHORIZE_URL = "https://www.facebook.com/v27.0/dialog/oauth"
TOKEN_URL = "https://graph.facebook.com/v27.0/oauth/access_token"

SCOPES = ["instagram_basic", "instagram_content_publish",
          "pages_read_engagement"]
INSIGHTS_SCOPE = "instagram_manage_insights"


class _FacebookHostGraphClient(_graph.InstagramGraphClient):
    """InstagramGraphClient bound to graph.facebook.com.

    Only ``_url()`` is overridden — every publish-path method
    (quota, container, poll, publish, verify) is inherited verbatim
    from the M3 client, so the publish path never knows which login
    is active.
    """

    def _url(self, *parts: str) -> str:
        return "/".join([GRAPH_HOST, API_VERSION] + [str(p) for p in parts])


def _fb_exchange_token(http_get: Callable, url_params: dict,
                       action: str) -> dict:
    """GET the Facebook token endpoint; return its JSON payload.

    Raises GraphAPIError (via _json_or_error) on HTTP failure, and
    GraphAPIError on a network failure (transient). No token value
    is ever in the error.
    """
    try:
        resp = http_get(TOKEN_URL, params=url_params, timeout=30)
    except Exception as exc:  # noqa: BLE001
        raise _graph.GraphAPIError(
            "%s failed: could not reach Meta (%s)."
            % (action, type(exc).__name__), transient=True)
    return _graph._json_or_error(resp, action)


class FacebookLoginProvider(AuthProvider):
    """Facebook Login (Facebook User / Page token)."""

    name = "facebook"
    graph_host = GRAPH_HOST
    api_version = API_VERSION
    scopes = list(SCOPES)
    insights_scope = INSIGHTS_SCOPE
    token_prefix = "FB"

    # -- helpers ------------------------------------------------------------
    def _require(self, value: str | None, what: str, env: str) -> str:
        if not value:
            raise ValueError(
                "%s is required for Facebook Login (constructor argument "
                "or env %s)." % (what, env))
        return value

    # -- OAuth --------------------------------------------------------------
    def build_authorize_url(self, redirect_uri: str | None = None,
                            scopes: list[str] | None = None,
                            state: str | None = None) -> str:
        """Facebook Login authorize URL (dialog/oauth, scope flow)."""
        app_id = self._require(self.app_id, "Meta App ID",
                               self._env_app_id())
        uri = redirect_uri or self.redirect_uri
        if not uri:
            raise ValueError(
                "redirect_uri is required for Facebook Login (argument or "
                "env %s)." % self._env_redirect_uri())
        params = {
            "client_id": app_id,
            "redirect_uri": uri,
            "response_type": "code",
            "scope": ",".join(scopes or self.scopes),
        }
        if state:
            params["state"] = state
        return AUTHORIZE_URL + "?" + urllib.parse.urlencode(params)

    def exchange_code(self, code: str, redirect_uri: str | None = None,
                      http_post: Callable | None = None) -> dict:
        """Exchange a 1-hour, single-use authorization code.

        Returns {"access_token", "user_id", "permissions"}. Meta's
        trailing "#_" is stripped from the code (contract).
        M8 live-verification note: the Facebook token endpoint's live
        response carries ``access_token`` / ``token_type`` /
        ``expires_in`` and does NOT return ``user_id`` or
        ``permissions`` — those keys are passed through when present
        and are otherwise ``None`` / ``[]`` here; WS-D must resolve
        the user id via ``/me`` / ``discover_accounts()`` at M8
        rather than assuming this call supplies it. Nothing is
        invented to fill the gap.
        """
        app_id = self._require(self.app_id, "Meta App ID",
                               self._env_app_id())
        app_secret = self._require(self.app_secret, "Meta App Secret",
                                   self._env_app_secret())
        uri = redirect_uri or self.redirect_uri
        if not uri:
            raise ValueError(
                "redirect_uri is required for Facebook Login (argument or "
                "env %s)." % self._env_redirect_uri())
        code = _graph.strip_code(code)
        try:
            resp = (http_post or requests.post)(
                TOKEN_URL,
                data={"client_id": app_id,
                      "client_secret": app_secret,
                      "redirect_uri": uri,
                      "code": code},
                timeout=30,
            )
        except Exception as exc:  # noqa: BLE001
            raise _graph.GraphAPIError(
                "Code exchange failed: could not reach Meta (%s)."
                % type(exc).__name__, transient=True)
        data = _graph._json_or_error(resp, "code exchange")
        if "access_token" not in data:
            raise _graph.GraphAPIError(
                "Code exchange returned no access_token.")
        return {"access_token": data["access_token"],
                "user_id": (str(data["user_id"])
                            if data.get("user_id") is not None else None),
                "permissions": data.get("permissions", [])}

    def exchange_for_long_lived(self, short_token: str,
                                http_get: Callable | None = None) -> dict:
        """Exchange a short-lived token for a long-lived (60-day) one.

        Facebook's ``fb_exchange_token`` grant. Returns
        {"access_token", "expires_in"} (seconds). M8 must verify the
        live lifetime semantics against the dashboard/docs.
        """
        app_id = self._require(self.app_id, "Meta App ID",
                               self._env_app_id())
        app_secret = self._require(self.app_secret, "Meta App Secret",
                                   self._env_app_secret())
        data = _fb_exchange_token(
            http_get or _graph.requests.get,
            {"grant_type": "fb_exchange_token",
             "client_id": app_id,
             "client_secret": app_secret,
             "fb_exchange_token": short_token},
            "long-lived token exchange")
        if "access_token" not in data or "expires_in" not in data:
            raise _graph.GraphAPIError(
                "Long-lived exchange returned no access_token/expires_in.")
        return {"access_token": data["access_token"],
                "expires_in": int(data["expires_in"])}

    def refresh_token(self, access_token: str,
                      http_get: Callable | None = None) -> tuple[str, int]:
        """Refresh a long-lived Facebook token (same fb_exchange_token
        grant, re-exchanging the current long-lived token).

        Returns (new_token, expires_in_seconds). A failed refresh
        raises TokenRefreshError and the stored token is unchanged —
        the same contract as tokens.refresh_long_lived_token.
        """
        app_id = self._require(self.app_id, "Meta App ID",
                               self._env_app_id())
        app_secret = self._require(self.app_secret, "Meta App Secret",
                                   self._env_app_secret())
        try:
            data = _fb_exchange_token(
                http_get or _graph.requests.get,
                {"grant_type": "fb_exchange_token",
                 "client_id": app_id,
                 "client_secret": app_secret,
                 "fb_exchange_token": access_token},
                "token refresh")
        except _graph.GraphAPIError as exc:
            raise TokenRefreshError(
                "Token refresh failed (%s). The stored token is "
                "unchanged; re-login may be required." % exc) from exc
        new_token = data.get("access_token")
        expires_in = data.get("expires_in")
        if not new_token or not isinstance(expires_in, int):
            raise TokenRefreshError(
                "Token refresh returned an unexpected response (no "
                "access_token or expires_in). The stored token is "
                "unchanged.")
        return new_token, expires_in

    # -- client + discovery -------------------------------------------------
    def make_client(self, access_token: str, user_id: str,
                    http=None, sleep: Callable[[float], None] | None = None,
                    ) -> GraphClientProtocol:
        return _FacebookHostGraphClient(access_token, user_id,
                                        http=http, sleep=sleep)

    def discover_accounts(self, access_token: str,
                          http_get: Callable | None = None) -> list[dict]:
        """Page-linked Instagram accounts: GET /me/accounts.

        Each managed Page's ``instagram_business_account`` (if the
        Page has one linked) becomes one entry:
        {"ig_user_id", "username" | None}. Pages with no linked
        Instagram account are skipped. Requires a linked Facebook
        Page — without one this returns [].
        """
        data = _provider._get_json(
            http_get or _graph.requests.get,
            "/".join([self.graph_host, self.api_version, "me", "accounts"]),
            {"fields": "id,name,instagram_business_account{id,username}",
             "access_token": access_token},
            "account discovery")
        accounts: list[dict] = []
        for page in data.get("data", []) or []:
            ig = page.get("instagram_business_account") or {}
            if ig.get("id") is None:
                continue
            accounts.append({"ig_user_id": str(ig["id"]),
                             "username": ig.get("username")})
        return accounts
