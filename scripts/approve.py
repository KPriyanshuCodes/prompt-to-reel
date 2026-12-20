#!/usr/bin/env python3
"""Record the user's explicit approval for a finished Reel job.

Publishing-policy points 4-6 and 10. Approval is a deliberate human
decision, recorded only by this command — never by hand-editing
manifest.json, and never by automation:

  python scripts/approve.py --job <slug> --show-pack
      # print the approval pack (video + SHA, caption verbatim, cover,
      # target account, hosting) and exit 0 WITHOUT recording anything
  python scripts/approve.py --job <slug> --video-sha <sha256> \\
      --words "<the user's exact approval words>" [--by Priyanshu]
      # verify the video SHA, QC, caption and manifest itself, then
      # record the approval and set status "approved"

The approval record binds the approval to the exact version being
approved:

- video_sha256: SHA-256 of the actual video file on disk
- caption_sha256: SHA-256 of caption.txt bytes
- cover_sha256: SHA-256 of cover.png bytes (None when there is no cover)
- manifest_hash: SHA-256 of canonical JSON of the manifest EXCLUDING
  approval, publish, qc, status, published and publish_attempt
  (workflow-derived fields that change during approval/publishing
  and must not invalidate the hash; everything else — video metadata,
  scenes, files, topic, style — is bound)
- caption: the exact caption text
- by / date / approved_at (same timestamp) / words (exact words)

Refusals (exit code 2, no manifest change, no API call): the job
status is not "awaiting_approval" (except the re-approval case
below); the video file is missing or its SHA differs from
--video-sha; QC has not passed for this exact video (a missing QC
record triggers a content-QC re-run, which must pass); caption.txt
is missing.

Re-approval: if the job is already "approved" but the stored
approval no longer matches the current files (video SHA, caption
SHA or manifest hash differs), re-approval is allowed and
overwrites the record. If it still matches, approval is refused
with "already approved for this exact version".

There is deliberately NO --auto-approve flag: argparse rejects it
(exit code 2). Approval is never granted by automation.

The approval is also recorded in the state registry
(scripts.state.record_approval) when a DB is available — but the
registry is derived state, so a registry failure is logged to
stderr and never fails the approval.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.qc.check_job import (  # noqa: E402
    check_content, qc_pass_valid, record_qc_pass)

ROOT = Path(__file__).resolve().parents[1]
JOBS_DIR = ROOT / "output" / "jobs"

#: Manifest keys excluded from the approval's manifest hash. These
#: are workflow-derived fields that change during approval and
#: publishing (approval itself, the publish record, the QC record,
#: status, the published flag, the in-flight publish attempt) and
#: must not invalidate the hash. Everything else is bound.
MANIFEST_HASH_EXCLUDED_KEYS = frozenset({
    "approval", "publish", "qc", "status", "published", "publish_attempt",
})


class ApprovalError(Exception):
    """Approval refused. No manifest change was made."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compute_manifest_hash(manifest: dict) -> str:
    """SHA-256 of canonical JSON of the manifest, excluding
    MANIFEST_HASH_EXCLUDED_KEYS. The publish gate
    (scripts/publish.py check_approval) recomputes this with the
    same exclusion set; any bound value that changes invalidates
    the approval."""
    bound = {k: v for k, v in manifest.items()
             if k not in MANIFEST_HASH_EXCLUDED_KEYS}
    canonical = json.dumps(bound, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_job(job_slug: str) -> tuple[Path, dict]:
    job_dir = JOBS_DIR / job_slug
    manifest_path = job_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ApprovalError("No manifest found for job %r (looked in %s)."
                            % (job_slug, manifest_path))
    with open(manifest_path, encoding="utf-8") as fh:
        return job_dir, json.load(fh)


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


def approval_pack(job_slug: str) -> dict:
    """The approval pack for one job: exactly what is shown to the
    user before approval is requested. Records nothing.

    Target account is resolved live at publish time via account
    discovery, so the pack names that instead of a stored account.
    Hosting is B2: the approved video is uploaded automatically at
    publish time under its file key — no manual upload.
    """
    job_dir, manifest = load_job(job_slug)
    video_name = manifest.get("video", {}).get("file", "video.mp4")
    video_path = job_dir / video_name
    if not video_path.is_file():
        raise FileNotFoundError("Video file not found: %s" % video_path)
    caption_path = job_dir / "caption.txt"
    caption = (caption_path.read_text(encoding="utf-8")
               if caption_path.is_file() else None)
    cover_path = job_dir / "cover.png"
    return {
        "job": job_slug,
        "video_path": str(video_path),
        "video_sha256": sha256_file(video_path),
        "caption_path": str(caption_path),
        "caption": caption,
        "cover_path": str(cover_path) if cover_path.is_file() else None,
        "target_account": "resolved live at publish time via account discovery",
        "hosting": ("B2, file key %s, uploaded automatically at publish "
                    "time; no manual upload" % video_name),
    }


def _record_in_registry(job_slug: str, manifest: dict, manifest_path: Path,
                        approval: dict) -> None:
    """Best-effort registry write. The registry is derived state: a
    failure here is logged and never fails the approval."""
    try:
        from scripts import state as state_mod

        db_path = Path(os.environ.get("REEL_STATE_DB")
                       or state_mod.DEFAULT_DB)
        conn = state_mod.init_db(db_path)
        try:
            if state_mod.get_job(conn, job_slug) is None:
                state_mod.register_job(conn, manifest, manifest_path)
            state_mod.record_approval(conn, job_slug, approval)
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 - derived state, never fatal
        print("warning: could not record approval in state registry: %s"
              % exc, file=sys.stderr)


def approve_job(job_slug: str, video_sha: str, words: str,
                by: str = "Priyanshu") -> dict:
    """Verify the exact version and record the approval. Returns the
    approval record. Raises ApprovalError (no manifest change) on
    any refusal."""
    job_dir, manifest = load_job(job_slug)
    status = manifest.get("status")
    if status not in ("awaiting_approval", "approved"):
        raise ApprovalError(
            "Refusing to approve job %r: status is %r, not "
            "'awaiting_approval'. Only a finished job awaiting review "
            "can be approved." % (job_slug, status))
    video_name = manifest.get("video", {}).get("file", "video.mp4")
    video_path = job_dir / video_name
    if not video_path.is_file():
        raise ApprovalError("Video file not found: %s" % video_path)
    actual_sha = sha256_file(video_path)
    if actual_sha != video_sha.lower():
        raise ApprovalError(
            "Refusing to approve: --video-sha %s does not match the "
            "video file's SHA-256 %s. Approve the exact video version "
            "on disk." % (video_sha, actual_sha))

    # QC must have passed for this exact video. A missing QC record
    # triggers a content-QC re-run, which must pass (and is then
    # recorded); a failed re-run blocks approval.
    if not qc_pass_valid(manifest, video_path):
        result = check_content(job_dir)
        if not result.get("passed"):
            failing = [c["name"] for c in result.get("checks", [])
                       if c.get("status") == "FAIL"]
            raise ApprovalError(
                "Refusing to approve: QC has not passed for this exact "
                "video (failing checks: %s). Fix the job and re-run QC "
                "before approval." % ", ".join(failing))
        record_qc_pass(job_dir, result)
        # record_qc_pass re-wrote the manifest on disk; re-read so
        # the hash below is computed on the current manifest.
        _, manifest = load_job(job_slug)

    caption_path = job_dir / "caption.txt"
    if not caption_path.is_file():
        raise ApprovalError("Refusing to approve: caption.txt is missing "
                            "in %s." % job_dir)
    caption_bytes = caption_path.read_bytes()
    caption_text = caption_bytes.decode("utf-8")
    caption_sha = hashlib.sha256(caption_bytes).hexdigest()
    cover_path = job_dir / "cover.png"
    cover_sha = sha256_file(cover_path) if cover_path.is_file() else None
    manifest_hash = compute_manifest_hash(manifest)

    # Re-approval: an already-approved job may be approved again
    # only when the files changed; the same version twice is refused.
    if status == "approved":
        stored = manifest.get("approval") or {}
        if (stored.get("video_sha256") == actual_sha
                and stored.get("caption_sha256") == caption_sha
                and stored.get("manifest_hash") == manifest_hash):
            raise ApprovalError(
                "already approved for this exact version — job %r was "
                "approved for this video, caption and manifest. "
                "Change the video, caption or manifest to approve a "
                "new version." % job_slug)

    now = datetime.now(timezone.utc).isoformat()
    approval = {
        "by": by,
        "date": now,
        "approved_at": now,
        "words": words,
        "video_sha256": actual_sha,
        "caption_sha256": caption_sha,
        "cover_sha256": cover_sha,
        "manifest_hash": manifest_hash,
        "caption": caption_text,
    }
    manifest["approval"] = approval
    manifest["status"] = "approved"
    _save_manifest(job_dir, manifest)
    _record_in_registry(job_slug, manifest, job_dir / "manifest.json",
                        approval)
    return approval


def _print_pack(pack: dict) -> None:
    print("Approval pack — %s" % pack["job"])
    print("  Video: %s" % pack["video_path"])
    print("  Video SHA-256: %s" % pack["video_sha256"])
    print("  Caption (%s):" % pack["caption_path"])
    if pack["caption"] is None:
        print("    (caption.txt missing)")
    else:
        for line in pack["caption"].splitlines():
            print("    %s" % line)
    print("  Cover: %s" % (pack["cover_path"] or "(no cover.png)"))
    print("  Target account: %s" % pack["target_account"])
    print("  Hosting: %s" % pack["hosting"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Record the user's explicit approval for a finished "
                    "Reel. Verifies the video SHA, QC, caption and "
                    "manifest itself; never approve by automation.")
    parser.add_argument("--job", required=True, help="job slug in output/jobs/")
    parser.add_argument("--video-sha", default=None,
                        help="SHA-256 of the exact video version to approve")
    parser.add_argument("--words", default=None,
                        help="the user's exact approval words")
    parser.add_argument("--by", default="Priyanshu",
                        help="who approved (default: Priyanshu)")
    parser.add_argument("--show-pack", action="store_true",
                        help="print the approval pack and exit 0 without "
                             "recording anything")
    args = parser.parse_args(argv)
    if args.show_pack:
        try:
            pack = approval_pack(args.job)
        except (ApprovalError, FileNotFoundError, OSError) as exc:
            print("ERROR: %s" % exc, file=sys.stderr)
            return 1
        _print_pack(pack)
        return 0
    if not args.video_sha:
        parser.error("--video-sha is required (unless --show-pack).")
    if not args.words:
        parser.error("--words is required: the user's exact approval words.")
    if not args.words.strip():
        parser.error("--words must not be empty.")
    try:
        approval = approve_job(args.job, args.video_sha, args.words,
                               by=args.by)
    except ApprovalError as exc:
        print("REFUSED: %s" % exc, file=sys.stderr)
        return 2
    print("APPROVED — job %s, video SHA %s"
          % (args.job, approval["video_sha256"]))
    print("  by %s at %s; words: %r"
          % (approval["by"], approval["date"], approval["words"]))
    print("  caption SHA %s; manifest hash %s"
          % (approval["caption_sha256"], approval["manifest_hash"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
