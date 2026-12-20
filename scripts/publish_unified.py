#!/usr/bin/env python3
"""Publish an approved Reel via Unified Login (graph.facebook.com).

M8 / WS-D — the Unified Login publish path. This script is the portable
half of the wiring: it reads the bearer token from the environment
(``UNI_ACCESS_TOKEN`` by default), resolves the Instagram account live
via ``UnifiedLoginProvider.discover_accounts``, builds a
``_FacebookHostGraphClient`` whose HTTP layer is a ``BearerHttpAdapter``
(Bearer header, never an ``access_token`` query parameter / form field),
and delegates everything else to ``scripts/publish.py``'s ``publish_job``
— the approval gate, media validation, B2 minting, container creation
and (outside --dry-run) publishing are all unchanged from M3.

The token itself comes from the Secure Vault via the connector wrapper
(``~/workspace/custom-connectors/custom.meta-graph/bin/publish_unified.py``),
which sets ``UNI_ACCESS_TOKEN`` to the vault surrogate for this child
process. This script never imports the Muse-runtime
``dynamic_credentials`` path and never imports the IG ``TokenStore``:
the Unified path never falls back to the Instagram Login token store.

Token model (frozen contract): a BISU token has NO OAuth refresh grant.
On HTTP 401 this script says so loudly, attempts no refresh, and exits
1 — the token must be re-issued in Meta and re-entered via the secure
flow.

Usage (dry-run in M8 — container only, nothing published):
  python scripts/publish_unified.py --job <slug> --video-sha <sha256> \\
      --video-url https://example.com/video.mp4 --dry-run
  python scripts/publish_unified.py --job <slug> --video-sha <sha> \\
      --b2-file <file-key> --dry-run

Requires config/instagram.yaml ``login: unified`` (the coordinator
switches that at integration; this script refuses any other value).
No token is ever printed.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from providers.instagram.bearer_http import BearerHttpAdapter  # noqa: E402
from providers.instagram.graph import (  # noqa: E402
    GraphAPIError, MediaValidationError, load_config)
from providers.instagram import provider as _provider  # noqa: E402,F401
# Import the provider registry BEFORE unified: provider.py defines the
# ABC and then imports unified at its foot, which imports the ABC back
# from provider — importing unified first hits that cycle while
# UnifiedLoginProvider is still undefined.
from providers.instagram.unified import UnifiedLoginProvider  # noqa: E402
from providers.storage.b2 import B2Error, mint_authorized_url  # noqa: E402
from scripts.publish import (  # noqa: E402
    ApprovalRefused, check_approval, load_manifest, publish_job)

#: Printed on HTTP 401 from Meta. States the no-refresh rule in full:
#: a BISU token has no OAuth refresh grant, so no refresh was attempted
#: and none will be.
NO_REFRESH_MESSAGE = (
    "Unified Login token rejected by Meta (HTTP 401). "
    "A BISU token has no OAuth refresh grant, so no refresh was "
    "attempted and none will be. The token must be re-issued in Meta "
    "and re-entered via the secure flow. No fallback to the Instagram "
    "Login token store was made."
)

#: Printed on HTTP 403 from Meta. The token itself was accepted, so
#: the likely cause is a missing permission — the app/account lacks
#: instagram_content_publish for this Instagram account. The
#: underlying Meta error is printed just above this hint.
PERMISSION_403_MESSAGE = (
    "Meta refused the request (HTTP 403). The token was accepted, "
    "so the likely cause is a missing permission: the app/account "
    "probably lacks instagram_content_publish for this Instagram "
    "account. Check the dashboard (Use cases -> Manage messaging & "
    "content on Instagram -> API setup with Unified login) and the "
    "Business Portfolio assignment, then retry."
)


def _make_b2_mint():
    """Return a ``b2_mint`` closure for ``publish_job`` (``--b2-file``).

    With no vault B2 credential (``B2_AUTH_HEADER`` unset) the closure
    mints via the standard ``mint_authorized_url`` (``B2_KEY_ID`` /
    ``B2_APPLICATION_KEY`` from the environment).

    With ``B2_AUTH_HEADER`` set, mint via
    ``mint_authorized_url(bucket, key, seconds, auth_header=<value>)``:
    ``providers/storage/b2.py`` accepts ``auth_header`` — a complete
    pre-built Authorization header value, used verbatim for
    b2_authorize_account — and the connector wrapper sets
    ``B2_AUTH_HEADER`` to the vault surrogate for exactly that. The
    ``TypeError`` fallback below stays for an older ``b2.py`` without
    that parameter: it fails loudly instead of silently ignoring the
    vault credential or falling back to env keys.
    """
    auth_header = os.environ.get("B2_AUTH_HEADER", "").strip()
    if auth_header:
        def _mint_with_vault(bucket, key, seconds):
            try:
                return mint_authorized_url(bucket, key, seconds,
                                           auth_header=auth_header)
            except TypeError as exc:
                if "auth_header" not in str(exc):
                    raise
                raise B2Error(
                    "B2_AUTH_HEADER is set, but providers/storage/b2.py "
                    "mint_authorized_url does not accept an auth_header "
                    "parameter, so the vault B2 credential cannot be used "
                    "for minting yet. Unset B2_AUTH_HEADER to mint with "
                    "B2_KEY_ID / B2_APPLICATION_KEY instead.") from exc

        return _mint_with_vault

    def _mint_standard(bucket, key, seconds):
        return mint_authorized_url(bucket, key, seconds)

    return _mint_standard


def _resolve_account(provider: UnifiedLoginProvider, token: str,
                     adapter: BearerHttpAdapter,
                     ig_user_id: str | None) -> dict:
    """Resolve the Instagram account live. Returns one account dict.

    Exactly one assigned account -> it is used. Multiple -> ``--ig-user-id``
    is required and must match one of them (the usernames found are named).
    Zero -> loud failure.
    """
    accounts = provider.discover_accounts(token, http_get=adapter.get)
    if not accounts:
        raise ValueError(
            "No Instagram accounts are assigned to this Unified Login "
            "token (GET /me/assigned_instagram_accounts returned none). "
            "Check the token and the Business Portfolio assignment in "
            "Meta; nothing was published.")
    if len(accounts) == 1:
        account = accounts[0]
        if ig_user_id and str(ig_user_id) != account["ig_user_id"]:
            raise ValueError(
                "--ig-user-id %s does not match the single assigned "
                "account %s (%s)."
                % (ig_user_id, account["ig_user_id"],
                   account.get("username") or "?"))
        return account
    names = ", ".join("%s (%s)" % (a.get("username") or "?",
                                   a["ig_user_id"]) for a in accounts)
    if not ig_user_id:
        raise ValueError(
            "Multiple Instagram accounts are assigned to this Unified "
            "Login token: %s. Pass --ig-user-id to choose one."
            % names)
    for account in accounts:
        if account["ig_user_id"] == str(ig_user_id):
            return account
    raise ValueError(
        "--ig-user-id %s is not among the assigned accounts: %s."
        % (ig_user_id, names))


def main(argv: list[str] | None = None, *, http=None,
         provider: UnifiedLoginProvider | None = None,
         config: dict | None = None) -> int:
    """CLI entry point. Returns a process exit code.

    ``http`` / ``provider`` / ``config`` are test seams (default: the
    real ``requests`` layer, a real ``UnifiedLoginProvider``, and
    ``load_config()``); the CLI never passes them.
    """
    parser = argparse.ArgumentParser(
        description="Publish an APPROVED Reel via Unified Login "
                    "(graph.facebook.com). Refuses without a recorded "
                    "approval for the exact video version.")
    parser.add_argument("--job", required=True, help="job slug in output/jobs/")
    parser.add_argument("--video-sha", required=True,
                        help="SHA-256 of the exact video version to publish")
    hosting = parser.add_mutually_exclusive_group(required=True)
    hosting.add_argument("--video-url", default=None,
                         help="publicly accessible HTTPS URL of the video file")
    hosting.add_argument("--b2-file", default=None,
                         help="file key in the private B2 bucket "
                              "(config b2_bucket): mints a time-limited "
                              "authorized download URL immediately before "
                              "container creation")
    parser.add_argument("--cover-url", default=None,
                        help="optional public URL of the cover image")
    parser.add_argument("--dry-run", action="store_true",
                        help="create a container and poll it, but do NOT publish")
    parser.add_argument("--ig-user-id", default=None,
                        help="Instagram user id to publish to (required "
                             "when the token has multiple assigned accounts)")
    parser.add_argument("--bearer-token-env", default="UNI_ACCESS_TOKEN",
                        help="env var holding the Unified Login bearer "
                             "token (default: UNI_ACCESS_TOKEN)")
    args = parser.parse_args(argv)

    token = os.environ.get(args.bearer_token_env, "").strip()
    if not token:
        print("%s is not set or empty. The Unified Login bearer token "
              "must be provided via that environment variable (via the "
              "secure flow / connector wrapper); no token is requested "
              "via chat." % args.bearer_token_env, file=sys.stderr)
        return 1

    cfg = config if config is not None else load_config()
    if cfg.get("login") != "unified":
        print("Refusing: config login is %r, not 'unified'. "
              "scripts/publish_unified.py only runs on the Unified Login "
              "path; switch config/instagram.yaml `login:` to 'unified' "
              "first." % (cfg.get("login"),), file=sys.stderr)
        return 1

    try:
        # Approval gate FIRST, before any Meta call (including account
        # discovery): publish_job re-checks it, but discovery already
        # uses the token, so the gate must run before discovery too.
        job_dir, manifest = load_manifest(args.job)
        video_name = manifest.get("video", {}).get("file", "video.mp4")
        check_approval(manifest, job_dir / video_name, args.video_sha)
        provider = provider or UnifiedLoginProvider()
        adapter = BearerHttpAdapter(token, http=http)
        account = _resolve_account(provider, token, adapter,
                                   args.ig_user_id)
        client = provider.make_client(token, account["ig_user_id"],
                                      http=adapter)
        record = publish_job(
            args.job, args.video_sha, args.video_url,
            cover_url=args.cover_url, dry_run=args.dry_run,
            client=client, config=cfg, b2_file=args.b2_file,
            b2_mint=_make_b2_mint() if args.b2_file else None)
    except ApprovalRefused as exc:
        print("REFUSED: %s" % exc, file=sys.stderr)
        return 2
    except B2Error as exc:
        print("B2 ERROR: %s" % exc, file=sys.stderr)
        return 1
    except MediaValidationError as exc:
        print("INVALID MEDIA: %s" % exc, file=sys.stderr)
        return 3
    except GraphAPIError as exc:
        if getattr(exc, "status", None) == 401:
            print(NO_REFRESH_MESSAGE, file=sys.stderr)
            return 1
        if getattr(exc, "status", None) == 403:
            print("FAILED: %s" % exc, file=sys.stderr)
            print(PERMISSION_403_MESSAGE, file=sys.stderr)
            return 1
        print("FAILED: %s" % exc, file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - top-level: report, don't crash
        print("FAILED: %s" % exc, file=sys.stderr)
        return 1
    if record.get("dry_run"):
        print("DRY RUN OK — container %s is %s; nothing published."
              % (record["container_id"], record["container_status"]))
    elif record.get("already_published"):
        print("ALREADY PUBLISHED — media id %s (verified against Meta; "
              "no new container was created, nothing was published again)."
              % record["media_id"])
        if record.get("permalink"):
            print("Permalink: %s" % record["permalink"])
    else:
        print("PUBLISHED — media id %s" % record["media_id"])
        if record.get("permalink"):
            print("Permalink: %s" % record["permalink"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
