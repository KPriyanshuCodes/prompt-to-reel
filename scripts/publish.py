#!/usr/bin/env python3
"""Publish an approved Reel to Instagram via the official Graph API.

Milestone 3 — Instagram Login (graph.instagram.com) only.

Approval gate (non-negotiable): this script publishes NOTHING unless the
job's manifest.json has a recorded approval linked to the EXACT video
version being published:

- manifest["status"] == "approved"
- manifest["approval"] is present with "video_sha256" equal to the SHA-256
  of the video file AND equal to the --video-sha argument.
- QC has passed for this exact video (manifest["qc"] record, or a
  content-QC re-run that passes and is recorded).
- the approval's caption_sha256, cover_sha256 and manifest_hash all
  still match the caption, cover and manifest on disk.

No approval, mismatched approval, or revoked approval -> exit 2, clear
message, no API call. A new video version has a new SHA and needs a new
approval (see scripts/approve.py, skills/instagram_approve_content/SKILL.md).

Usage:
  python scripts/publish.py --job 5-ai-tools-for-writing-better-essays \\
      --video-sha <sha256> --video-url https://example.com/video.mp4
  python scripts/publish.py --job <slug> --video-sha <sha> \\
      --b2-file 5-ai-tools-every-student-needs-2026-final.mp4 --dry-run
      # mint a B2 authorized URL, create a container, do NOT publish

The video must already be hosted at a publicly accessible HTTPS URL: Meta
fetches it, and Instagram Login has no direct upload. Two ways to supply
it (exactly one of --video-url / --b2-file):

- --video-url <https URL>: a plain public URL, used as-is.
- --b2-file <key>: a file in the private Backblaze B2 bucket
  (config/instagram.yaml: b2_bucket, or the B2_BUCKET_NAME env var,
  which wins; the literal placeholder "your-bucket-name" is
  rejected). The script UPLOADS the approved local video file to
  that key itself with providers/storage/b2.py upload_file() —
  verified by download-back SHA-256 against the approved video SHA
  — and then mints a time-limited authorized download URL for the
  uploaded object IMMEDIATELY before container creation (see
  providers/storage/b2.py) and never stores the URL — it expires
  (24 h by default, b2_url_valid_seconds) and carries a download
  token. Nobody uploads the video by hand: auto-upload needs a
  write-capable B2 key (the key on file is read-only, and that
  decision is still owed by the user — a 401/403 at upload time
  fails loudly with exactly that message). The B2 application key
  (B2_KEY_ID / B2_APPLICATION_KEY, or B2_AUTH_HEADER from the vault
  surrogate path) comes from the environment via the secure setup
  flow; with none configured, --b2-file fails loudly. No public
  bucket, no card on file.

Tokens come from .env (IG_ACCESS_TOKEN etc.) via the OAuth flow;
no token is requested or stored via chat, and no token is ever printed.

On success the manifest is updated: published=True, status="published",
and a "publish" record with the Instagram media id, permalink, container
id, video SHA and publish time.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from providers.instagram.graph import (  # noqa: E402
    GraphAPIError, InstagramGraphClient, MediaValidationError, load_config,
    validate_published_media, validate_reel_file)
from providers.instagram.tokens import (  # noqa: E402
    TokenError, TokenStore, ensure_fresh_token)
from providers.storage.b2 import (  # noqa: E402
    B2Error, credentials_from_env, mint_authorized_url, resolve_bucket,
    upload_file)
from scripts.approve import compute_manifest_hash  # noqa: E402
from scripts.qc.check_job import (  # noqa: E402
    check_content, qc_pass_valid, record_qc_pass)

ROOT = Path(__file__).resolve().parents[1]
JOBS_DIR = ROOT / "output" / "jobs"


class ApprovalRefused(Exception):
    """Publishing refused by the approval gate. No API call was made."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(job_slug: str) -> tuple[Path, dict]:
    job_dir = JOBS_DIR / job_slug
    manifest_path = job_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ApprovalRefused("No manifest found for job %r (looked in %s)."
                              % (job_slug, manifest_path))
    with open(manifest_path, encoding="utf-8") as fh:
        return job_dir, json.load(fh)


def check_approval(manifest: dict, video_path: Path,
                   expected_sha: str) -> None:
    """Enforce the approval gate. Raises ApprovalRefused with a plain
    reason on any failure; returns silently only when approval is valid.

    Beyond the original checks (status approved, approval present,
    video SHA match, --video-sha match) the gate re-verifies every
    value the approval is bound to (publishing-policy points 3, 6,
    10): the QC-pass record for this exact video, the caption hash,
    the cover hash and the manifest hash. Any bound value that no
    longer matches voids the approval — re-approval is required.
    The job dir is derived from the video path's parent. No API call
    is made on any refusal.
    """
    approval = manifest.get("approval")
    status = manifest.get("status")
    if not approval:
        raise ApprovalRefused(
            "Refusing to publish: job %r has no recorded approval "
            "(manifest approval is null). Get Priyanshu's explicit approval "
            "for this exact video version first."
            % manifest.get("job", "?"))
    if status != "approved":
        raise ApprovalRefused(
            "Refusing to publish: job status is %r, not 'approved'."
            % status)
    approved_sha = approval.get("video_sha256")
    if not approved_sha:
        raise ApprovalRefused(
            "Refusing to publish: the approval record has no video_sha256.")
    actual_sha = sha256_file(video_path)
    if approved_sha != actual_sha:
        raise ApprovalRefused(
            "Refusing to publish: the approval is for video SHA %s but the "
            "video file now has SHA %s. A new video version needs a new "
            "approval." % (approved_sha, actual_sha))
    if expected_sha and expected_sha.lower() != actual_sha:
        raise ApprovalRefused(
            "Refusing to publish: --video-sha %s does not match the video "
            "file's SHA %s." % (expected_sha, actual_sha))
    job_dir = Path(video_path).parent
    # Approvals recorded before caption/manifest binding existed
    # carry neither hash: they predate the binding and are void.
    if "caption_sha256" not in approval or "manifest_hash" not in approval:
        raise ApprovalRefused(
            "Refusing to publish: approval predates caption/manifest "
            "binding — re-approval required (run scripts/approve.py).")
    # QC must have passed for this exact video. A missing record
    # triggers a content-QC re-run, which must pass (and is then
    # recorded); a failed re-run blocks publishing.
    if not qc_pass_valid(manifest, video_path):
        result = check_content(job_dir)
        if not result.get("passed"):
            raise ApprovalRefused(
                "QC has not passed for this exact video — publishing "
                "blocked")
        record_qc_pass(job_dir, result)
    # Caption binding.
    caption_path = job_dir / "caption.txt"
    if (not caption_path.is_file()
            or sha256_file(caption_path) != approval.get("caption_sha256")):
        raise ApprovalRefused(
            "approval invalidated — caption changed — re-approval required")
    # Cover binding (only when the approval recorded a cover hash,
    # or when a cover has appeared since an approval that recorded none).
    cover_path = job_dir / "cover.png"
    recorded_cover_sha = approval.get("cover_sha256")
    if recorded_cover_sha is not None:
        if (not cover_path.is_file()
                or sha256_file(cover_path) != recorded_cover_sha):
            raise ApprovalRefused(
                "approval invalidated — cover changed — re-approval required")
    elif cover_path.is_file():
        raise ApprovalRefused(
            "approval invalidated — cover changed — re-approval required")
    # Manifest binding.
    if approval.get("manifest_hash") != compute_manifest_hash(manifest):
        raise ApprovalRefused(
            "approval invalidated — manifest changed — re-approval required")


def _save_manifest(job_dir: Path, manifest: dict) -> None:
    """Atomic manifest write (temp file + rename)."""
    fd, tmp_name = tempfile.mkstemp(dir=str(job_dir), prefix="manifest.",
                                    suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(manifest, indent=2, ensure_ascii=False))
        os.replace(tmp_name, job_dir / "manifest.json")
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _record_publish_attempt(job_dir: Path, *, container_id: str | None = None,
                            media_id: str | None = None) -> dict:
    """Persist the in-flight container/media ids to
    manifest["publish_attempt"] atomically, as soon as each is
    returned — before success is printed, so a crash between the
    Meta call and the publish record still leaves the ids on disk
    for reconcile-on-retry. Returns the attempt record."""
    manifest_path = job_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    attempt = manifest.get("publish_attempt") or {}
    if container_id is not None:
        attempt["container_id"] = container_id
    if media_id is not None:
        attempt["media_id"] = media_id
    attempt["updated_at"] = datetime.now(timezone.utc).isoformat()
    manifest["publish_attempt"] = attempt
    _save_manifest(job_dir, manifest)
    return attempt


def _verify_published_media(client, media_id: str) -> dict:
    """Fetch a recorded media object and validate it (id match,
    Reel product type, non-empty Instagram permalink). Raises
    GraphAPIError on any failure — a failed verification is an
    ambiguity to surface, never a green light to publish again."""
    media = client.get_media(media_id)
    return validate_published_media(media, media_id)


def _build_login_client(token_store: TokenStore | None):
    """Build the Instagram Login client from the token store."""
    store = token_store or TokenStore()
    try:
        token = ensure_fresh_token(store)
    except TokenError as exc:
        raise ApprovalRefused(str(exc))
    record = store.load()
    ig_user_id = (record or {}).get("ig_user_id")
    if not ig_user_id:
        raise ApprovalRefused(
            "No Instagram user id is stored (IG_USER_ID). Complete the "
            "OAuth login flow first; no token is requested via chat.")
    return InstagramGraphClient(token, ig_user_id, sleep=time.sleep)


def _finalize_publish(job_dir: Path, record: dict) -> dict:
    """Write the publish record into the manifest (re-read from disk
    first, so a QC record or publish_attempt written during the gate
    is not clobbered) and return the record."""
    manifest_path = job_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["published"] = True
    manifest["status"] = "published"
    manifest["publish"] = record
    _save_manifest(job_dir, manifest)
    return record


def publish_job(job_slug: str, expected_sha: str, video_url: str | None = None,
                cover_url: str | None = None, dry_run: bool = False,
                client: InstagramGraphClient | None = None,
                token_store: TokenStore | None = None,
                config: dict | None = None,
                b2_file: str | None = None,
                b2_mint=None, b2_upload=None) -> dict:
    """Publish one approved job. Returns the publish record.

    ``client`` / ``token_store`` / ``config`` are injectable for tests; in
    real runs they are built from .env + config/instagram.yaml.

    Exactly one of ``video_url`` / ``b2_file`` must be given. With
    ``b2_file`` the approved video file is auto-uploaded to the
    private B2 bucket first (upload_file, download-back SHA-256
    verified against the approved video SHA) and the authorized B2
    URL is minted immediately before container creation — after the
    approval gate, after media validation, after the token is ready
    — and is never stored anywhere (the record notes only that B2
    hosting was used, not the URL, which expires and carries a
    download token). ``b2_mint`` / ``b2_upload`` are injectable for
    tests; in real runs they are providers/storage/b2.py's
    mint_authorized_url / upload_file.

    Duplicate prevention (policy point 9): before any container is
    created, a manifest that already records a completed publish is
    verified against Meta via get_media and the stored record is
    returned without publishing again; a publish_attempt with a
    media_id (publish_container succeeded but the result was never
    recorded) is reconciled the same way instead of publishing a
    second Reel. A retry with only a container_id recorded creates a
    new container — an abandoned container expires in 24 h.
    Container/media ids are persisted to manifest["publish_attempt"]
    as soon as each is returned.
    """
    if bool(video_url) == bool(b2_file):
        raise ApprovalRefused("Give exactly one of --video-url / --b2-file.")
    config = config or load_config()
    job_dir, manifest = load_manifest(job_slug)
    video_name = manifest.get("video", {}).get("file", "video.mp4")
    video_path = job_dir / video_name
    if not video_path.is_file():
        raise ApprovalRefused("Video file not found: %s" % video_path)

    # 0. Duplicate reconciliation — BEFORE the approval gate: a job
    #    that already records a completed publish is answered from
    #    the stored record (verified against Meta), never published
    #    again. The gate below still runs for every other job.
    if manifest.get("published") is True:
        stored = manifest.get("publish") or {}
        media_id = stored.get("media_id")
        if not media_id:
            raise ApprovalRefused(
                "Refusing to publish job %r: the manifest says published "
                "but records no media_id (corrupt record). Nothing was "
                "published again; reconcile the record by hand."
                % job_slug)
        if client is None:
            client = _build_login_client(token_store)
        _verify_published_media(client, media_id)
        record = dict(stored)
        record["already_published"] = True
        return record

    # 1. Approval gate — before any token use, before any API call,
    #    and before minting any B2 URL.
    check_approval(manifest, video_path, expected_sha)

    # 2. Media validation — before any upload attempt.
    validate_reel_file(video_path)

    # 3. Caption from the job (default: caption.txt), validated by the client.
    caption = None
    caption_path = job_dir / "caption.txt"
    if caption_path.is_file():
        caption = caption_path.read_text(encoding="utf-8").strip()

    # 4. Token (refresh if due; loud failure on missing/expired).
    if client is None:
        client = _build_login_client(token_store)

    # 4b. Reconcile an interrupted publish: a publish_attempt with a
    #     media_id means publish_container already succeeded once but
    #     the result was never verified/recorded — verify it against
    #     Meta and finalize it instead of publishing a second Reel.
    #     Verification failure raises: the ambiguity is surfaced,
    #     never papered over with a duplicate.
    attempt = manifest.get("publish_attempt") or {}
    attempt_media_id = attempt.get("media_id")
    if attempt_media_id:
        media = _verify_published_media(client, attempt_media_id)
        record = {
            "media_id": attempt_media_id,
            "permalink": media.get("permalink"),
            "container_id": attempt.get("container_id"),
            "media_product_type": media.get("media_product_type"),
            "video_sha256": sha256_file(video_path),
            "video_hosting": ("backblaze_b2_authorized_url" if b2_file
                              else "public_url"),
            "video_url_valid_seconds": None,
            "published_at": datetime.now(timezone.utc).isoformat(),
            "login": config.get("login") or "instagram",
            "api_version": config.get("api_version"),
            "ig_user_id": getattr(client, "ig_user_id", None),
            "b2_file_key": b2_file,
            "reconciled_from_attempt": True,
        }
        return _finalize_publish(job_dir, record)

    # 5. Resolve the video URL last, immediately before container
    #    creation — so a B2 authorized URL is fresh when Meta fetches it.
    video_hosting = "public_url"
    valid_seconds = None
    b2_upload_result = None
    if b2_file:
        # Bucket: B2_BUCKET_NAME env var wins over config; the
        # literal placeholder is rejected. Then auto-upload the
        # approved video file itself (verified download-back SHA-256)
        # BEFORE minting — the bytes Meta fetches are proven to be
        # the approved bytes.
        bucket = resolve_bucket(config.get("b2_bucket"))
        upload = b2_upload or upload_file
        try:
            b2_upload_result = upload(bucket, b2_file, video_path,
                                      **credentials_from_env())
        except B2Error as exc:
            msg = str(exc)
            if ("401" in msg or "403" in msg
                    or "unauthor" in msg.lower()):
                raise B2Error(
                    "B2 auto-upload failed (authorization — HTTP 401/403): "
                    "the B2 key on file lacks write permission. "
                    "Auto-upload needs a write-capable B2 key (a decision "
                    "the user still owes); the key on file is read-only. "
                    "No file was uploaded by hand and nothing was "
                    "published.") from exc
            raise
        if (not b2_upload_result.get("verified")
                or b2_upload_result.get("sha256") != sha256_file(video_path)):
            raise B2Error(
                "B2 auto-upload verification failed for %r: the bytes "
                "stored under the key do not match the approved video "
                "(SHA-256 mismatch). Nothing was published." % b2_file)
        valid_seconds = int(config.get("b2_url_valid_seconds")
                            or 86400)
        mint = b2_mint or mint_authorized_url
        video_url = mint(bucket, b2_file, valid_seconds)
        video_hosting = "backblaze_b2_authorized_url"

    if dry_run:
        container_id = client.create_container(video_url, caption=caption,
                                               cover_url=cover_url)
        _record_publish_attempt(job_dir, container_id=container_id)
        status = client.wait_for_container(container_id)
        return {"dry_run": True, "container_id": container_id,
                "container_status": status, "media_id": None,
                "permalink": None,
                "video_sha256": sha256_file(video_path),
                "video_hosting": video_hosting,
                "video_url_valid_seconds": valid_seconds}

    def _on_progress(kind: str, value: str) -> None:
        # Persist each id durably the moment it is returned — before
        # the fetch-back verification and before success is printed.
        if kind == "container":
            _record_publish_attempt(job_dir, container_id=value)
        elif kind == "media":
            _record_publish_attempt(job_dir, media_id=value)

    result = client.publish_reel(video_url, caption=caption,
                                 cover_url=cover_url,
                                 on_progress=_on_progress)
    record = {
        "media_id": result["media_id"],
        "permalink": result.get("permalink"),
        "container_id": result["container_id"],
        "media_product_type": result.get("media_product_type"),
        "video_sha256": sha256_file(video_path),
        "video_hosting": video_hosting,
        "video_url_valid_seconds": valid_seconds,
        "published_at": datetime.now(timezone.utc).isoformat(),
        "login": config.get("login") or "instagram",
        "api_version": config.get("api_version"),
        "ig_user_id": getattr(client, "ig_user_id", None),
        "b2_file_key": b2_file,
    }
    if b2_upload_result is not None:
        record["b2_sha256"] = b2_upload_result.get("sha256")
        record["b2_verified"] = b2_upload_result.get("verified")

    # 6. Record the publish in the manifest (source of truth for the job).
    #     _finalize_publish re-reads the manifest from disk first, so
    #     the QC record and publish_attempt written above survive.
    return _finalize_publish(job_dir, record)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Publish an APPROVED Reel via Instagram Login. "
                    "Refuses without a recorded approval for the exact "
                    "video version.")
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
    args = parser.parse_args(argv)
    try:
        record = publish_job(args.job, args.video_sha, args.video_url,
                             cover_url=args.cover_url, dry_run=args.dry_run,
                             b2_file=args.b2_file)
    except ApprovalRefused as exc:
        print("REFUSED: %s" % exc, file=sys.stderr)
        return 2
    except B2Error as exc:
        print("B2 ERROR: %s" % exc, file=sys.stderr)
        return 1
    except MediaValidationError as exc:
        print("INVALID MEDIA: %s" % exc, file=sys.stderr)
        return 3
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
