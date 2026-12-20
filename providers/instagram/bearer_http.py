"""Bearer-header HTTP adapter for Meta Graph calls (M8 / WS-D).

The Graph client in providers/instagram/graph.py sends the token as an
``access_token`` query parameter / form field. A Business Integration
System User (BISU) token obtained through Unified Login must instead be
sent as an ``Authorization: Bearer <token>`` header — the surrogate
swap that authenticates against graph.facebook.com only works for the
Bearer header placement (verified live, 2026-11-17).

This adapter wraps any HTTP object (default: the ``requests`` module)
and, on every call:

- removes ``access_token`` from ``params`` / ``data`` (and from the URL
  query string, if present),
- sets ``Authorization: Bearer <token>``,
- passes everything else (other params, data, headers, kwargs such as
  ``timeout``) through unchanged.

It is portable: stdlib + ``requests`` only. It NEVER imports the
Muse-runtime ``dynamic_credentials`` path — the token is passed to the
constructor as a plain string (a vault surrogate string is fine; the
swap happens outside this module). It never logs or prints the token.

Use it as the ``http`` argument to ``InstagramGraphClient`` /
``_FacebookHostGraphClient`` and as the ``http_get`` argument to
``UnifiedLoginProvider.discover_accounts`` (whose ``.get`` is called as
``get(url, params=params, timeout=30)``).
"""
from __future__ import annotations

import urllib.parse

import requests


class BearerHttpAdapter:
    """Wrap an HTTP object so Meta calls authenticate via Bearer header.

    ``token`` is the bearer token (or vault surrogate) as a plain
    string. ``http`` is any object with ``.get`` / ``.post`` matching
    the ``requests`` signatures; defaults to the ``requests`` module.
    """

    def __init__(self, token: str, http=None):
        if not token:
            raise ValueError("A bearer token is required.")
        self._token = token
        self._http = http if http is not None else requests

    # -- internals ---------------------------------------------------------
    def _headers(self, kwargs: dict) -> dict:
        """Merge the caller's headers with the Bearer header.

        The caller's dict is copied, never mutated. Any existing
        Authorization header (any casing) is replaced — the adapter's
        token is authoritative for this call.
        """
        headers = dict(kwargs.pop("headers", None) or {})
        for key in list(headers):
            if key.lower() == "authorization":
                del headers[key]
        headers["Authorization"] = "Bearer " + self._token
        return headers

    @staticmethod
    def _strip_params(params):
        """Return a copy of ``params`` without ``access_token``."""
        if params is None:
            return None
        if isinstance(params, dict):
            return {k: v for k, v in params.items() if k != "access_token"}
        # Sequence of (key, value) pairs.
        return [(k, v) for k, v in params if k != "access_token"]

    @staticmethod
    def _strip_data(data):
        """Return a copy of ``data`` without ``access_token``."""
        if data is None:
            return None
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if k != "access_token"}
        if isinstance(data, (list, tuple)):
            return [(k, v) for k, v in data if k != "access_token"]
        return data

    @staticmethod
    def _strip_url(url: str) -> str:
        """Remove an ``access_token`` query parameter from ``url``."""
        parsed = urllib.parse.urlparse(url)
        if "access_token" not in parsed.query:
            return url
        query = [(k, v) for k, v in
                 urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
                 if k != "access_token"]
        return urllib.parse.urlunparse(
            parsed._replace(query=urllib.parse.urlencode(query)))

    # -- HTTP surface ------------------------------------------------------
    def get(self, url, params=None, **kwargs):
        kwargs["headers"] = self._headers(kwargs)
        return self._http.get(self._strip_url(url),
                              params=self._strip_params(params), **kwargs)

    def post(self, url, data=None, **kwargs):
        if "params" in kwargs:
            kwargs["params"] = self._strip_params(kwargs["params"])
        kwargs["headers"] = self._headers(kwargs)
        return self._http.post(self._strip_url(url),
                               data=self._strip_data(data), **kwargs)
