"""Unified Login provider (graph.facebook.com, API v27.0) — M7, WS-B.

Mock-verified ONLY. No live Meta call is made by this module, and no
live verification is claimed. Live verification belongs to WS-D / M8
and needs Gate 1 facts this module does not have (see the M8 items
at the end of this docstring and in docs/auth-providers.md).

Model (frozen contract, docs/interfaces/auth-provider.md §"Per-provider
facts", PRODUCT-ARCHITECTURE.md §5.1–§5.2):

- Host ``graph.facebook.com`` (not ``graph.instagram.com``).
- Token: Business Integration System User token (BISU / SUAT), owned
  by the Business Portfolio, not by a person. There is NO OAuth
  refresh grant for it — ``refresh_token()`` and
  ``exchange_for_long_lived()`` raise ``TokenRefreshNotSupported``.
  Rotation/revocation go through Meta's separate token-management
  API, which is an M8 live-verification item (not implemented here).
- Scopes (publish path, contract names): ``instagram_basic`` +
  ``instagram_content_publish``. The exact
  ``instagram_content_publish`` scope name under Unified Login is an
  M8 live-verification item — the contract says to verify it in the
  dashboard / permissions reference at M8, and this module uses the
  contract's stated name and nothing invented beyond it.
  Insights scope: ``instagram_manage_insights``.
- Account discovery: ``GET /me/assigned_instagram_accounts``
  (paginated). ``/me`` is the system user; the portfolio is the
  ``client_business_id``.
- Authorize flow: Facebook Login for Business. The dashboard
  configuration (Use cases -> Manage messaging & content on
  Instagram -> API setup with Unified login) produces a
  ``config_id``; the authorize URL carries that ``config_id`` (it
  encodes the app and the permissions, so no ``client_id`` / scope
  parameters are sent). The config is created in the dashboard at
  M8, so construction must NOT require it — ``config_id`` comes
  from the constructor argument or the ``UNI_CONFIG_ID``
  environment variable, and is only required at
  ``build_authorize_url()`` time, where a missing value fails
  loudly with the dashboard step named.
- Portfolio required: YES — the app must be portfolio-owned.
  Portfolio creation was temporarily blocked on 2026-11-17 (new
  Facebook account), so Unified Login is blocked until that lifts.
  That is why the Facebook Login fallback exists alongside it.

Reuse: the publish path is NOT rebuilt here. ``make_client()``
returns a ``InstagramGraphClient`` subclass that overrides only
``_url()`` to point at ``graph.facebook.com`` — quota, container
creation/polling/publishing, validation, and rate-limit handling
are all inherited unchanged from ``providers/instagram/graph.py``.
``make_client()`` defaults the HTTP layer to a
``BearerHttpAdapter`` when none is passed, so the BISU token is
sent as an ``Authorization: Bearer`` header, never as an
``access_token`` parameter (an explicitly passed layer is used
as-is).
Code exchange reuses ``graph._json_or_error`` for the error
contract (5xx transient, 4xx not, 429 is a rate-limit stop).

Token values are NEVER logged and NEVER appear in an error message.
"""
from __future__ import annotations

import os
import urllib.parse
from typing import Callable

import requests

from providers.instagram import graph as _graph
from providers.instagram.bearer_http import BearerHttpAdapter
from providers.instagram.provider import (
    AuthProvider,
    GraphClientProtocol,
    TokenRefreshNotSupported,
)

GRAPH_HOST = "https://graph.facebook.com"
API_VERSION = _graph.API_VERSION  # pinned v27.0, same as the frozen contract
AUTHORIZE_URL = "https://www.facebook.com/v27.0/dialog/oauth"
TOKEN_URL = "https://graph.facebook.com/v27.0/oauth/access_token"

SCOPES = ["instagram_basic", "instagram_content_publish"]
INSIGHTS_SCOPE = "instagram_manage_insights"

# Safety bound so a malformed paginated discovery response cannot loop
# forever. Real portfolios have far fewer assigned accounts than this.
_MAX_DISCOVERY_PAGES = 10


class _FacebookHostGraphClient(_graph.InstagramGraphClient):
    """InstagramGraphClient bound to graph.facebook.com.

    Only ``_url()`` is overridden — every publish-path method
    (quota, container, poll, publish, verify) is inherited verbatim
    from the M3 client, so the publish path never knows which login
    is active.
    """

    def _url(self, *parts: str) -> str:
        return "/".join([GRAPH_HOST, API_VERSION] + [str(p) for p in parts])


class UnifiedLoginProvider(AuthProvider):
    """Unified Login (Facebook Login for Business, BISU/SUAT token)."""

    name = "unified"
    graph_host = GRAPH_HOST
    api_version = API_VERSION
    scopes = list(SCOPES)
    insights_scope = INSIGHTS_SCOPE
    token_prefix = "UNI"

    def __init__(self, app_id: str | None = None,
                 app_secret: str | None = None,
                 redirect_uri: str | None = None,
                 config_id: str | None = None):
        super().__init__(app_id=app_id, app_secret=app_secret,
                         redirect_uri=redirect_uri)
        # Created in the Meta dashboard at M8; construction must not
        # require it (it does not exist yet for this app).
        self.config_id = config_id or os.environ.get("UNI_CONFIG_ID")

    # -- helpers ------------------------------------------------------------
    def _require(self, value: str | None, what: str, env: str) -> str:
        if not value:
            raise ValueError(
                "%s is required for Unified Login (constructor argument "
                "or env %s)." % (what, env))
        return value

    # -- OAuth --------------------------------------------------------------
    def build_authorize_url(self, redirect_uri: str | None = None,
                            scopes: list[str] | None = None,
                            state: str | None = None) -> str:
        """Facebook Login for Business authorize URL (config_id flow).

        The ``config_id`` encodes the app and the requested
        permissions, so no ``client_id`` or ``scope`` parameter is
        sent. ``scopes`` is accepted for interface compatibility and
        ignored — the dashboard configuration owns the scopes.
        Raises ValueError if no config_id is configured yet.
        """
        config_id = self._require(
            self.config_id, "config_id",
            "UNI_CONFIG_ID (create it in the Meta dashboard at M8: "
            "Use cases -> Manage messaging & content on Instagram -> "
            "API setup with Unified login)")
        uri = redirect_uri or self.redirect_uri
        if not uri:
            raise ValueError(
                "redirect_uri is required for Unified Login (argument or "
                "env %s)." % self._env_redirect_uri())
        params = {
            "config_id": config_id,
            "redirect_uri": uri,
            "response_type": "code",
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
        and are otherwise ``None`` here; WS-D must resolve the
        system-user id via ``/me`` / ``discover_accounts()`` at M8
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
                "redirect_uri is required for Unified Login (argument or "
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
        """No long-lived exchange exists for a BISU token.

        The BISU/SUAT token is issued by the portfolio and managed
        through Meta's separate token-management API (M8
        live-verification item) — there is no OAuth exchange grant.
        """
        raise TokenRefreshNotSupported(
            "Unified Login's BISU token has no OAuth long-lived "
            "exchange. Use Meta's token-management API for the "
            "portfolio-owned token (verify at M8); do not retry an "
            "OAuth exchange.")

    def refresh_token(self, access_token: str,
                      http_get: Callable | None = None) -> tuple[str, int]:
        """No OAuth refresh grant exists for a BISU token."""
        raise TokenRefreshNotSupported(
            "Unified Login's BISU token has no OAuth refresh grant. "
            "Use Meta's token-management API for the portfolio-owned "
            "token (verify at M8); do not retry a refresh.")

    # -- client + discovery -------------------------------------------------
    def make_client(self, access_token: str, user_id: str,
                    http=None, sleep: Callable[[float], None] | None = None,
                    ) -> GraphClientProtocol:
        # Default transport is the Bearer adapter: a BISU token must
        # be sent as an Authorization: Bearer header, never as an
        # access_token query parameter / form field — the Bearer
        # placement is the only one live-verified against
        # graph.facebook.com (M8). An explicitly passed http layer
        # is used as-is: scripts/publish_unified.py already passes
        # its own adapter (no double wrap), and tests pass fakes.
        if http is None:
            http = BearerHttpAdapter(access_token)
        return _FacebookHostGraphClient(access_token, user_id,
                                        http=http, sleep=sleep)

    def discover_accounts(self, access_token: str,
                          http_get: Callable | None = None) -> list[dict]:
        """Assigned Instagram accounts: GET /me/assigned_instagram_accounts.

        Paginated — follows ``paging.next`` (at most
        ``_MAX_DISCOVERY_PAGES`` pages). Each entry:
        {"ig_user_id", "username" | None}.
        """
        get = http_get or _graph.requests.get
        url = "/".join([self.graph_host, self.api_version,
                        "me", "assigned_instagram_accounts"])
        params: dict = {"fields": "id,username",
                        "access_token": access_token}
        accounts: list[dict] = []
        for _ in range(_MAX_DISCOVERY_PAGES):
            if params:
                data = _graph._json_or_error(
                    get(url, params=params, timeout=30),
                    "account discovery")
            else:
                # A paging.next URL already carries its own query string.
                data = _graph._json_or_error(
                    get(url, params={}, timeout=30), "account discovery")
            for item in data.get("data", []) or []:
                if item.get("id") is None:
                    continue
                accounts.append({"ig_user_id": str(item["id"]),
                                 "username": item.get("username")})
            nxt = (data.get("paging") or {}).get("next")
            if not nxt:
                break
            url = str(nxt)
            params = {}
        return accounts
