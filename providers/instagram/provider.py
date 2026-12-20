"""Configurable Instagram authentication provider — FROZEN INTERFACE v1.0.0.

Interface freeze, 2026-11-17 (M7, Day 1–2). See
docs/interfaces/auth-provider.md — the document is the contract; this
module is its executable form. Changing this module's public surface
requires a contract version bump and agreement from every workstream
that implements or calls it (WS-B, WS-C, WS-D).

One interface, three implementations. The publish path (container ->
poll -> publish), the approval gate, B2 hosting, QC, and analytics never
know which login is in use — they receive a provider, a token, and a
user id.

- "instagram" — Instagram Login (graph.instagram.com). Built in M3
  (providers/instagram/graph.py + tokens.py). NOT offered to new apps
  (live dashboard, 2026-11-17) — kept as a live path only for users
  whose older apps still have it.
- "unified" — Unified Login (graph.facebook.com, Facebook Login for
  Business, BISU/SUAT token). Primary for this app once portfolio
  creation unblocks. Implemented by WS-B behind this interface.
- "facebook" — Facebook Login (graph.facebook.com, Page token).
  Fallback, offered today. Implemented by WS-B behind this interface.

No behaviour of the existing M3 code is changed here: this module
wraps graph.py / tokens.py functions. The M1 stub in
providers/instagram/base.py (InstagramProvider, which raises on
instantiation) is deliberately left untouched — test_approval_gate.py
pins that behaviour.
"""
from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Callable, Protocol, runtime_checkable

from providers.instagram import graph as _graph
from providers.instagram import tokens as _tokens


class TokenRefreshNotSupported(_tokens.TokenError):
    """This login has no OAuth refresh grant (e.g. Unified Login's BISU
    token). Callers must use the provider's own token-management path
    instead of retrying a refresh."""


@runtime_checkable
class GraphClientProtocol(Protocol):
    """The publish-path surface every provider's client must expose.

    Signatures match providers.instagram.graph.InstagramGraphClient
    exactly. A client that satisfies this protocol can be passed to
    scripts/publish.py's publish_job() unchanged.
    """

    def get_publishing_quota(self) -> dict: ...
    def create_container(self, video_url: str, caption: str | None = None,
                         cover_url: str | None = None,
                         thumb_offset: int | None = None,
                         share_to_feed: bool | None = None,
                         is_ai_generated: bool | None = None) -> str: ...
    def get_container_status(self, container_id: str) -> str: ...
    def wait_for_container(self, container_id: str,
                           max_attempts: int = 5,
                           interval_s: float = 60) -> str: ...
    def publish_container(self, container_id: str) -> str: ...
    def get_media(self, media_id: str) -> dict: ...
    def publish_reel(self, video_url: str, caption: str | None = None,
                     cover_url: str | None = None,
                     **kwargs) -> dict: ...


class AuthProvider(ABC):
    """One Instagram login method. Implementations differ in host, token
    model, and account discovery; the publish path is identical."""

    #: Registry key, also the value of config/instagram.yaml `login:`.
    name: str = ""
    #: API host, e.g. "https://graph.instagram.com".
    graph_host: str = ""
    #: Pinned API version, e.g. "v27.0".
    api_version: str = ""
    #: Scopes requested at authorize time (publish path).
    scopes: list[str] = []
    #: Insights scope, or None if the provider has no insights scope.
    insights_scope: str | None = None
    #: Short prefix for this provider's token env vars (IG_, UNI_, FB_).
    token_prefix: str = ""

    def __init__(self, app_id: str | None = None,
                 app_secret: str | None = None,
                 redirect_uri: str | None = None):
        # Credentials come from constructor args or the environment —
        # never hardcoded, never logged. Missing credentials fail loudly
        # at the point of use, never silently.
        self.app_id = app_id or os.environ.get(self._env_app_id())
        self.app_secret = app_secret or os.environ.get(self._env_app_secret())
        self.redirect_uri = (redirect_uri
                             or os.environ.get(self._env_redirect_uri()))

    # -- environment variable names (per provider, no collisions) -------
    def _env_app_id(self) -> str:
        return "%s_APP_ID" % (self.token_prefix or self.name.upper())

    def _env_app_secret(self) -> str:
        return "%s_APP_SECRET" % (self.token_prefix or self.name.upper())

    def _env_redirect_uri(self) -> str:
        return "%s_REDIRECT_URI" % (self.token_prefix or self.name.upper())

    def token_env_keys(self) -> dict:
        """Env var names for this provider's stored token record.

        Keys: access_token, expires_at, obtained_at, user_id. The
        Instagram Login names (IG_ACCESS_TOKEN, ...) are the historical
        ones from providers/instagram/tokens.py; other providers use
        their own prefix so two providers can share one .env without
        colliding.
        """
        prefix = self.token_prefix or self.name.upper()
        return {"access_token": "%s_ACCESS_TOKEN" % prefix,
                "expires_at": "%s_TOKEN_EXPIRES_AT" % prefix,
                "obtained_at": "%s_TOKEN_OBTAINED_AT" % prefix,
                "user_id": "%s_USER_ID" % prefix}

    # -- OAuth ------------------------------------------------------------
    @abstractmethod
    def build_authorize_url(self, redirect_uri: str | None = None,
                            scopes: list[str] | None = None,
                            state: str | None = None) -> str:
        """Return the URL the user opens to authorize the app."""

    @abstractmethod
    def exchange_code(self, code: str, redirect_uri: str | None = None,
                      http_post: Callable | None = None) -> dict:
        """Exchange a 1-hour, single-use authorization code.

        Returns {"access_token", "user_id", "permissions"}. The code's
        trailing "#_" (Meta appends it) is stripped by the
        implementation. Raises GraphAPIError on failure."""

    @abstractmethod
    def exchange_for_long_lived(self, short_token: str,
                                http_get: Callable | None = None) -> dict:
        """Exchange a short-lived token for a long-lived one.

        Returns {"access_token", "expires_in"} (seconds). Raises
        TokenRefreshNotSupported when the provider has no long-lived
        exchange (Unified Login's BISU token)."""

    @abstractmethod
    def refresh_token(self, access_token: str,
                      http_get: Callable | None = None) -> tuple[str, int]:
        """Refresh a long-lived token. Returns (new_token, expires_in_s).

        Raises TokenRefreshNotSupported when the provider has no OAuth
        refresh grant; TokenRefreshError when the refresh call fails
        (the stored token is unchanged)."""

    # -- client + discovery ----------------------------------------------
    @abstractmethod
    def make_client(self, access_token: str, user_id: str,
                    http=None, sleep: Callable[[float], None] | None = None,
                    ) -> GraphClientProtocol:
        """Return a GraphClientProtocol bound to this token and user."""

    @abstractmethod
    def discover_accounts(self, access_token: str,
                          http_get: Callable | None = None) -> list[dict]:
        """List the Instagram Professional accounts this token can
        publish to. Each entry: {"ig_user_id", "username" | None}.
        Instagram Login returns the single token owner; Unified Login
        returns /me/assigned_instagram_accounts; Facebook Login
        returns the Page-linked accounts."""


def _get_json(http_get: Callable, url: str, params: dict,
              action: str) -> dict:
    """GET + JSON with the same error contract as graph._json_or_error."""
    resp = http_get(url, params=params, timeout=30)
    return _graph._json_or_error(resp, action)


class InstagramLoginProvider(AuthProvider):
    """Instagram Login (graph.instagram.com, API v27.0).

    Thin adapter over the M3 implementation — no behaviour change.
    Kept as a live path only for users whose older apps still offer
    Instagram Login; it is NOT offered to new apps.
    """

    name = "instagram"
    graph_host = _graph.GRAPH_HOST
    api_version = _graph.API_VERSION
    scopes = list(_graph.SCOPES)
    insights_scope = _graph.INSIGHTS_SCOPE
    token_prefix = "IG"

    def _require(self, value: str | None, what: str) -> str:
        if not value:
            raise ValueError(
                "%s is required for Instagram Login (env %s or constructor "
                "argument)." % (what, self._env_app_id()
                                if what == "Instagram App ID"
                                else self._env_app_secret()))
        return value

    def build_authorize_url(self, redirect_uri: str | None = None,
                            scopes: list[str] | None = None,
                            state: str | None = None) -> str:
        app_id = self._require(self.app_id, "Instagram App ID")
        uri = redirect_uri or self.redirect_uri
        if not uri:
            raise ValueError(
                "redirect_uri is required for Instagram Login (argument or "
                "env %s)." % self._env_redirect_uri())
        return _graph.build_authorize_url(app_id, uri, scopes=scopes,
                                          state=state)

    def exchange_code(self, code: str, redirect_uri: str | None = None,
                      http_post: Callable | None = None) -> dict:
        app_id = self._require(self.app_id, "Instagram App ID")
        app_secret = self._require(self.app_secret, "Instagram App Secret")
        uri = redirect_uri or self.redirect_uri
        if not uri:
            raise ValueError(
                "redirect_uri is required for Instagram Login (argument or "
                "env %s)." % self._env_redirect_uri())
        return _graph.exchange_code_for_short_token(
            code, app_id, app_secret, uri,
            http_post=http_post or _graph.requests.post)

    def exchange_for_long_lived(self, short_token: str,
                                http_get: Callable | None = None) -> dict:
        app_secret = self._require(self.app_secret, "Instagram App Secret")
        return _graph.exchange_for_long_lived_token(
            short_token, app_secret,
            http_get=http_get or _graph.requests.get)

    def refresh_token(self, access_token: str,
                      http_get: Callable | None = None) -> tuple[str, int]:
        return _tokens.refresh_long_lived_token(
            access_token, http_get or _tokens.requests.get)

    def make_client(self, access_token: str, user_id: str,
                    http=None, sleep: Callable[[float], None] | None = None,
                    ) -> GraphClientProtocol:
        return _graph.InstagramGraphClient(access_token, user_id,
                                           http=http, sleep=sleep)

    def discover_accounts(self, access_token: str,
                          http_get: Callable | None = None) -> list[dict]:
        """The token belongs to exactly one Instagram user: GET /me."""
        url = "/".join([self.graph_host, self.api_version, "me"])
        data = _get_json(http_get or _graph.requests.get, url,
                         {"fields": "id,username",
                          "access_token": access_token},
                         "account discovery")
        return [{"ig_user_id": str(data["id"]),
                 "username": data.get("username")}]


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------
# Imported here (not at the top of the file) because unified.py and
# facebook.py import AuthProvider / TokenRefreshNotSupported from this
# module — a top-level import would be circular (provider -> unified ->
# provider, before AuthProvider exists). By this point the ABC and
# InstagramLoginProvider are defined, so the subclass imports succeed.
from providers.instagram.facebook import FacebookLoginProvider  # noqa: E402
from providers.instagram.unified import UnifiedLoginProvider  # noqa: E402

_PROVIDERS: dict[str, type[AuthProvider]] = {
    "instagram": InstagramLoginProvider,
    # WS-B, M7: Unified Login (primary, once portfolio creation
    # unblocks) and Facebook Login (fallback, offered today) are
    # registered here. The registry raises on unknown names — it
    # never silently falls back.
    "unified": UnifiedLoginProvider,
    "facebook": FacebookLoginProvider,
}


def get_provider(name: str, **kwargs) -> AuthProvider:
    """Return the provider implementation for `name`.

    Raises ValueError for an unknown name. `kwargs` are passed to the
    provider constructor (app_id, app_secret, redirect_uri)."""
    cls = _PROVIDERS.get(name)
    if cls is None:
        raise ValueError(
            "Unknown Instagram auth provider %r (known: %s). Check "
            "config/instagram.yaml `login:`."
            % (name, ", ".join(sorted(_PROVIDERS))))
    return cls(**kwargs)


def get_provider_from_config(config: dict | None = None) -> AuthProvider:
    """Return the provider selected by config/instagram.yaml `login:`.

    Defaults to "instagram" when the key is absent. Raises ValueError
    for an unknown login value."""
    cfg = config if config is not None else _graph.load_config()
    return get_provider(str(cfg.get("login") or "instagram"))


def register_provider(name: str, cls: type[AuthProvider]) -> None:
    """Register a provider implementation (used by WS-B when Unified /
    Facebook Login land, and by tests). Overwriting an existing name is
    a programming error."""
    if name in _PROVIDERS:
        raise ValueError("Auth provider %r is already registered." % name)
    _PROVIDERS[name] = cls
