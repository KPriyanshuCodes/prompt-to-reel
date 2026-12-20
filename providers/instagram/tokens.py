"""Secure storage and refresh for Instagram Login access tokens.

Milestone 3 — Instagram API with Instagram Login (graph.instagram.com).

Tokens are NEVER stored in code, NEVER in git, and NEVER logged. The only
storage is the project's ``.env`` file (or the Secure Vault flow that
writes it) plus environment variables. This module never prints or logs a
token value — errors name the token only as "the stored token".

Token model (Meta Business Login docs, verified 2026-11-17):
- Authorization code: 1 hour, single-use (handled by graph.py, not here).
- Short-lived token: 1 hour.
- Long-lived token: 60 days, refreshable without re-login as long as it is
  at least 24 hours old, unexpired, and ``instagram_business_basic`` is
  still granted.
- A long-lived token unrefreshed for 60 days expires and CANNOT be
  refreshed — then the user must log in again. This module fails loudly
  on an expired token; it never silently falls back to anything.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

REFRESH_URL = "https://graph.instagram.com/refresh_access_token"

# Minimum age before Meta allows a refresh, and how early we refresh.
MIN_REFRESH_AGE = timedelta(hours=24)
TOKEN_LIFETIME = timedelta(days=60)

ENV_TOKEN = "IG_ACCESS_TOKEN"
ENV_EXPIRES_AT = "IG_TOKEN_EXPIRES_AT"
ENV_OBTAINED_AT = "IG_TOKEN_OBTAINED_AT"
ENV_USER_ID = "IG_USER_ID"


class TokenError(RuntimeError):
    """Base class for token problems. Never carries a token value."""


class TokenMissingError(TokenError):
    """No token is stored. The user must complete the OAuth login flow."""


class TokenExpiredError(TokenError):
    """The stored token expired and cannot be refreshed. Re-login required."""


class TokenRefreshError(TokenError):
    """The refresh call failed. The stored token is unchanged."""


def _default_env_path() -> Path:
    return Path(__file__).resolve().parents[2] / ".env"


def _parse_env_file(path: Path) -> list[tuple[str, str | None]]:
    """Parse a .env file into (key, value) pairs, preserving other lines.

    Returns a list of (line, key) where key is None for non KEY=VALUE lines
    (comments, blanks) so the file can be rewritten without clobbering
    unrelated entries.
    """
    lines: list[tuple[str, str | None]] = []
    if not path.is_file():
        return lines
    for raw in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", raw.strip())
        if m:
            lines.append((raw, m.group(1)))
        else:
            lines.append((raw, None))
    return lines


def _env_value(lines: list[tuple[str, str | None]], key: str) -> str | None:
    for raw, k in lines:
        if k == key:
            value = raw.split("=", 1)[1].strip()
            # Strip surrounding quotes, if any.
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            return value or None
    return None


class TokenStore:
    """Load/save the Instagram long-lived token in .env (mode 0600).

    Environment variables take precedence for reads (useful in CI and for
    the Secure Vault flow), but writes always go to the .env file so the
    refreshed token survives the process.
    """

    def __init__(self, env_path: str | Path | None = None):
        self.env_path = Path(env_path) if env_path else _default_env_path()

    def load(self) -> dict | None:
        """Return the stored token record, or None if no token is stored.

        Record: {"access_token", "expires_at" (datetime), "obtained_at"
        (datetime), "ig_user_id" (str|None)}. Environment variables win
        over the .env file.
        """
        lines = _parse_env_file(self.env_path)
        token = os.environ.get(ENV_TOKEN) or _env_value(lines, ENV_TOKEN)
        if not token:
            return None
        expires_raw = os.environ.get(ENV_EXPIRES_AT) or _env_value(lines, ENV_EXPIRES_AT)
        obtained_raw = os.environ.get(ENV_OBTAINED_AT) or _env_value(lines, ENV_OBTAINED_AT)
        user_id = os.environ.get(ENV_USER_ID) or _env_value(lines, ENV_USER_ID)
        expires_at = _parse_time(expires_raw) if expires_raw else None
        obtained_at = _parse_time(obtained_raw) if obtained_raw else None
        return {
            "access_token": token,
            "expires_at": expires_at,
            "obtained_at": obtained_at,
            "ig_user_id": user_id,
        }

    def save(self, access_token: str, expires_at: datetime,
             ig_user_id: str | None = None,
             obtained_at: datetime | None = None) -> None:
        """Write the token record to .env (mode 0600), preserving other keys."""
        if not access_token:
            raise ValueError("Refusing to save an empty access token.")
        obtained_at = obtained_at or datetime.now(timezone.utc)
        values = {
            ENV_TOKEN: access_token,
            ENV_EXPIRES_AT: expires_at.astimezone(timezone.utc).isoformat(),
            ENV_OBTAINED_AT: obtained_at.astimezone(timezone.utc).isoformat(),
        }
        if ig_user_id:
            values[ENV_USER_ID] = ig_user_id
        lines = _parse_env_file(self.env_path)
        seen: set[str] = set()
        out: list[str] = []
        for raw, key in lines:
            if key in values:
                out.append(f"{key}={values[key]}")
                seen.add(key)
            else:
                out.append(raw)
        for key, value in values.items():
            if key not in seen:
                out.append(f"{key}={value}")
        self.env_path.parent.mkdir(parents=True, exist_ok=True)
        self.env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
        try:
            os.chmod(self.env_path, 0o600)
        except OSError:
            pass  # Windows has no POSIX modes; the file is still .env-only.

    def clear(self) -> None:
        """Remove the stored token (e.g. after a revoke). Other keys stay."""
        lines = _parse_env_file(self.env_path)
        out = [raw for raw, key in lines
               if key not in (ENV_TOKEN, ENV_EXPIRES_AT, ENV_OBTAINED_AT, ENV_USER_ID)]
        self.env_path.write_text("\n".join(out) + "\n", encoding="utf-8")


def _parse_time(raw: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def token_age(record: dict, now: datetime | None = None) -> timedelta | None:
    """How old the stored token is, or None if the obtained time is unknown."""
    obtained = record.get("obtained_at")
    if obtained is None:
        return None
    return (now or datetime.now(timezone.utc)) - obtained


def is_expired(record: dict, now: datetime | None = None) -> bool:
    """True if the token's expiry has passed (or expiry is unknown and the
    token is older than the 60-day lifetime)."""
    now = now or datetime.now(timezone.utc)
    expires_at = record.get("expires_at")
    if expires_at is not None:
        return now >= expires_at
    age = token_age(record, now)
    return age is not None and age >= TOKEN_LIFETIME


def refresh_long_lived_token(access_token: str,
                             http_get=requests.get) -> tuple[str, int]:
    """Refresh a long-lived token via Meta's refresh endpoint.

    Returns (new_token, expires_in_seconds). Raises TokenRefreshError on
    any failure. The token value is never logged or included in the error.
    """
    try:
        resp = http_get(
            REFRESH_URL,
            params={"grant_type": "ig_refresh_token",
                    "access_token": access_token},
            timeout=30,
        )
    except Exception as exc:  # noqa: BLE001 - network failure is a refresh failure
        raise TokenRefreshError(
            "Token refresh failed: could not reach Meta (%s)." % type(exc).__name__)
    if resp.status_code != 200:
        raise TokenRefreshError(
            "Token refresh failed (HTTP %d). The stored token is unchanged; "
            "re-login may be required." % resp.status_code)
    data = resp.json()
    new_token = data.get("access_token")
    expires_in = data.get("expires_in")
    if not new_token or not isinstance(expires_in, int):
        raise TokenRefreshError(
            "Token refresh returned an unexpected response (no access_token "
            "or expires_in). The stored token is unchanged.")
    return new_token, expires_in


def ensure_fresh_token(store: TokenStore, http_get=requests.get,
                       now: datetime | None = None) -> str:
    """Return a usable long-lived token, refreshing it when due.

    - No stored token -> TokenMissingError (OAuth login required).
    - Expired token -> TokenExpiredError (re-login required; refresh cannot
      revive it).
    - Token younger than 24h -> returned as-is (Meta rejects refreshing a
      token that young).
    - Otherwise -> refreshed via Meta, the new token saved, and returned.

    Never silently substitutes another credential.
    """
    now = now or datetime.now(timezone.utc)
    record = store.load()
    if record is None:
        raise TokenMissingError(
            "No Instagram access token is stored. Complete the OAuth login "
            "flow first (see MILESTONE-3-PLAN.md §4); no token is requested "
            "or stored via chat.")
    if is_expired(record, now):
        raise TokenExpiredError(
            "The stored Instagram token has expired and cannot be refreshed. "
            "The user must log in again (OAuth flow); no token is requested "
            "or stored via chat.")
    age = token_age(record, now)
    if age is not None and age < MIN_REFRESH_AGE:
        return record["access_token"]
    new_token, expires_in = refresh_long_lived_token(record["access_token"], http_get)
    store.save(new_token,
               now + timedelta(seconds=expires_in),
               ig_user_id=record.get("ig_user_id"),
               obtained_at=now)
    return new_token
