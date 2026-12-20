"""Job registry: state/jobs.sqlite.

The per-job manifest.json stays the source of truth for each job. This
module is only an *index across jobs* (PROPOSAL.md section 3.3): it lets
code list jobs, check a job's status/approval/publish record, and compare
the index against the manifests without opening every job folder.

Schema
------
jobs: one row per job slug.
  slug TEXT PRIMARY KEY, topic, style, status, video_sha, video_duration_s,
  video_file, manifest_path, approval_json, publish_json, created_at,
  updated_at
job_steps: one row per (job, step) run.
  job_slug, step, status, started_at, finished_at, duration_s, detail
job_metrics: one row per (job, media_id, metric, retrieved_at).
  job_slug, media_id, metric, value, unit, retrieved_at, note

Rules
-----
- Registering a job never modifies its manifest. Backfill only reads.
- Approval and publish records are stored as JSON blobs copied from the
  manifest (or written by the M3 publisher / M4 analytics code later);
  a missing record is NULL, never an invented value.
- The registry is derived state: state/jobs.sqlite is NOT committed to
  git (see .gitignore). It can always be rebuilt from the manifests with
  `python -m scripts.state backfill`.

Usage
-----
    python -m scripts.state backfill [--jobs-dir output/jobs]
    python -m scripts.state list
    python -m scripts.state check [--jobs-dir output/jobs]
    python -m scripts.state show <slug>
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

# Project root is the parent of scripts/.
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "state" / "jobs.sqlite"
DEFAULT_JOBS_DIR = ROOT / "output" / "jobs"

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    slug TEXT PRIMARY KEY,
    topic TEXT,
    style TEXT,
    status TEXT,
    video_sha TEXT,
    video_duration_s REAL,
    video_file TEXT,
    manifest_path TEXT,
    approval_json TEXT,
    publish_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_slug TEXT NOT NULL REFERENCES jobs(slug),
    step TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    duration_s REAL,
    detail TEXT,
    UNIQUE (job_slug, step)
);
CREATE TABLE IF NOT EXISTS job_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_slug TEXT NOT NULL REFERENCES jobs(slug),
    media_id TEXT,
    metric TEXT NOT NULL,
    value REAL,
    unit TEXT,
    retrieved_at TEXT NOT NULL,
    note TEXT,
    UNIQUE (job_slug, media_id, metric, retrieved_at)
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init_db(db_path: Path = DEFAULT_DB) -> sqlite3.Connection:
    """Create the database file and tables if they do not exist."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def manifest_to_row(manifest: dict, manifest_path: Path) -> dict:
    """Normalise a manifest.json (M1 or M2 shape) into a jobs-table row.

    M2 manifests have job/topic/style/status/approval and
    video.sha256/duration_s. The M1 manifest uses job_id instead of job,
    has no style, and stores the video SHA under files['video.mp4'].
    Unknown fields stay NULL rather than invented.
    """
    video = manifest.get("video") or {}
    files = manifest.get("files") or {}
    video_sha = video.get("sha256")
    if not video_sha and isinstance(files.get("video.mp4"), dict):
        video_sha = files["video.mp4"].get("sha256")
    return {
        "slug": manifest.get("job") or manifest.get("job_id"),
        "topic": manifest.get("topic"),
        "style": manifest.get("style"),
        "status": manifest.get("status"),
        "video_sha": video_sha,
        "video_duration_s": video.get("duration_s"),
        "video_file": video.get("file"),
        "manifest_path": str(manifest_path),
        "approval_json": (
            json.dumps(manifest.get("approval")) if manifest.get("approval") is not None else None
        ),
        "publish_json": (
            json.dumps(manifest.get("publish")) if manifest.get("publish") is not None else None
        ),
    }


def register_job(conn: sqlite3.Connection, manifest: dict, manifest_path: Path) -> str:
    """Insert or update one job from its manifest. Returns the slug.

    Idempotent: re-registering the same manifest updates the row in place.
    """
    row = manifest_to_row(manifest, manifest_path)
    if not row["slug"]:
        raise ValueError(f"manifest has no job/job_id: {manifest_path}")
    now = _now()
    existing = conn.execute("SELECT slug FROM jobs WHERE slug = ?", (row["slug"],)).fetchone()
    if existing:
        conn.execute(
            """UPDATE jobs SET topic=?, style=?, status=?, video_sha=?,
               video_duration_s=?, video_file=?, manifest_path=?,
               approval_json=?, publish_json=?, updated_at=?
               WHERE slug=?""",
            (
                row["topic"], row["style"], row["status"], row["video_sha"],
                row["video_duration_s"], row["video_file"], row["manifest_path"],
                row["approval_json"], row["publish_json"], now, row["slug"],
            ),
        )
    else:
        conn.execute(
            """INSERT INTO jobs (slug, topic, style, status, video_sha,
               video_duration_s, video_file, manifest_path, approval_json,
               publish_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                row["slug"], row["topic"], row["style"], row["status"],
                row["video_sha"], row["video_duration_s"], row["video_file"],
                row["manifest_path"], row["approval_json"], row["publish_json"],
                now, now,
            ),
        )
    conn.commit()
    return row["slug"]


def get_job(conn: sqlite3.Connection, slug: str) -> dict | None:
    row = conn.execute("SELECT * FROM jobs WHERE slug = ?", (slug,)).fetchone()
    return dict(row) if row else None


def list_jobs(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT * FROM jobs ORDER BY slug").fetchall()
    return [dict(r) for r in rows]


def _require_registered(conn: sqlite3.Connection, slug: str) -> None:
    """Raise ValueError unless the slug is registered in the jobs table.

    A blind UPDATE on a missing slug silently affects 0 rows and
    leaves a false impression that a record was written; every
    writer below refuses instead (publishing-policy defect g).
    """
    row = conn.execute("SELECT slug FROM jobs WHERE slug = ?",
                       (slug,)).fetchone()
    if row is None:
        raise ValueError(f"job {slug!r} is not registered in the jobs table")


def update_status(conn: sqlite3.Connection, slug: str, status: str) -> None:
    _require_registered(conn, slug)
    conn.execute(
        "UPDATE jobs SET status = ?, updated_at = ? WHERE slug = ?",
        (status, _now(), slug),
    )
    conn.commit()


def record_approval(conn: sqlite3.Connection, slug: str, approval: dict) -> None:
    """Store an approval record (must come from the approve-content flow).

    Raises ValueError for an unregistered slug or an incomplete
    approval: a valid approval always carries video_sha256,
    caption_sha256, manifest_hash, approved_at, words and by.
    """
    _require_registered(conn, slug)
    if not isinstance(approval, dict):
        raise ValueError("approval record must be a dict")
    missing = [f for f in ("video_sha256", "caption_sha256", "manifest_hash",
                          "approved_at", "words", "by")
               if not approval.get(f)]
    if missing:
        raise ValueError(
            "approval record for job %r is missing required field(s): %s"
            % (slug, ", ".join(missing)))
    conn.execute(
        "UPDATE jobs SET approval_json = ?, updated_at = ? WHERE slug = ?",
        (json.dumps(approval), _now(), slug),
    )
    conn.commit()


def record_publish(conn: sqlite3.Connection, slug: str, publish: dict) -> None:
    """Store a publish record (media id, permalink, published_at).

    Raises ValueError for an unregistered slug or an incomplete
    publish record: a valid publish always carries media_id and
    permalink (both validated by the fetch-back check before the
    job is recorded as published).
    """
    _require_registered(conn, slug)
    if not isinstance(publish, dict):
        raise ValueError("publish record must be a dict")
    missing = [f for f in ("media_id", "permalink")
               if not publish.get(f)]
    if missing:
        raise ValueError(
            "publish record for job %r is missing required field(s): %s"
            % (slug, ", ".join(missing)))
    conn.execute(
        "UPDATE jobs SET publish_json = ?, status = ?, updated_at = ? WHERE slug = ?",
        (json.dumps(publish), "published", _now(), slug),
    )
    conn.commit()


def record_step(
    conn: sqlite3.Connection,
    slug: str,
    step: str,
    status: str,
    started_at: str | None = None,
    finished_at: str | None = None,
    duration_s: float | None = None,
    detail: str | None = None,
) -> None:
    _require_registered(conn, slug)
    conn.execute(
        """INSERT INTO job_steps
           (job_slug, step, status, started_at, finished_at, duration_s, detail)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(job_slug, step) DO UPDATE SET
           status=excluded.status, started_at=excluded.started_at,
           finished_at=excluded.finished_at, duration_s=excluded.duration_s,
           detail=excluded.detail""",
        (slug, step, status, started_at, finished_at, duration_s, detail),
    )
    conn.commit()


def record_metrics(
    conn: sqlite3.Connection,
    slug: str,
    media_id: str | None,
    metrics: dict,
    retrieved_at: str | None = None,
    unit: str | None = None,
    note: str | None = None,
) -> None:
    """Store one retrieval of metrics. Unknown metrics are never stored
    as zeros — only metrics actually returned by the API are recorded."""
    retrieved_at = retrieved_at or _now()
    for metric, value in metrics.items():
        if value is None:
            continue
        conn.execute(
            """INSERT INTO job_metrics
               (job_slug, media_id, metric, value, unit, retrieved_at, note)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(job_slug, media_id, metric, retrieved_at)
               DO UPDATE SET value=excluded.value, unit=excluded.unit,
               note=excluded.note""",
            (slug, media_id, metric, float(value), unit, retrieved_at, note),
        )
    conn.commit()


def find_manifests(jobs_dir: Path = DEFAULT_JOBS_DIR) -> list[Path]:
    """All manifest.json files under the jobs dir, sorted for determinism."""
    return sorted(Path(jobs_dir).rglob("manifest.json"))


def backfill(
    conn: sqlite3.Connection, jobs_dir: Path = DEFAULT_JOBS_DIR
) -> list[str]:
    """Register every job found under jobs_dir from its manifest.

    Two manifests for the same job (e.g. m2 full/ and final/ share a slug
    and SHA) register as one row; the later file wins for manifest_path.
    Returns the list of slugs registered, in order.
    """
    slugs: list[str] = []
    for path in find_manifests(jobs_dir):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"backfill: skipping unreadable manifest {path}: {exc}", file=sys.stderr)
            continue
        slug = register_job(conn, manifest, path)
        slugs.append(slug)
    return slugs


def check_consistency(
    conn: sqlite3.Connection, jobs_dir: Path = DEFAULT_JOBS_DIR
) -> list[str]:
    """Compare the registry against the manifests on disk.

    Returns a list of human-readable mismatches (empty = consistent).
    Checks: every manifest slug is registered; registered status, video
    SHA and topic match the manifest; the stored approval and publish
    records match the manifest's approval/publish records (a stale or
    fabricated registry approval/publish is detectable); every
    registered job still has a manifest file on disk.
    """
    problems: list[str] = []
    seen: set[str] = set()
    for path in find_manifests(jobs_dir):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            problems.append(f"{path}: unreadable manifest ({exc})")
            continue
        row = manifest_to_row(manifest, path)
        slug = row["slug"]
        if not slug:
            problems.append(f"{path}: manifest has no job/job_id")
            continue
        seen.add(slug)
        stored = get_job(conn, slug)
        if stored is None:
            problems.append(f"{slug}: in manifest {path} but not registered")
            continue
        for field in ("topic", "style", "status", "video_sha"):
            if stored.get(field) != row[field]:
                problems.append(
                    f"{slug}: {field} differs — registry={stored.get(field)!r} "
                    f"manifest={row[field]!r} ({path})"
                )
        for field in ("approval_json", "publish_json"):
            stored_value = (json.loads(stored[field])
                            if stored.get(field) is not None else None)
            manifest_value = (json.loads(row[field])
                              if row.get(field) is not None else None)
            if stored_value != manifest_value:
                problems.append(
                    f"{slug}: {field} differs — registry={stored_value!r} "
                    f"manifest={manifest_value!r} ({path})"
                )
    for job in list_jobs(conn):
        if job["slug"] not in seen:
            problems.append(
                f"{job['slug']}: registered but no manifest found under {jobs_dir}"
            )
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Job registry (state/jobs.sqlite)")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite path")
    sub = parser.add_subparsers(dest="command", required=True)
    p_backfill = sub.add_parser("backfill", help="register all jobs from manifests")
    p_backfill.add_argument("--jobs-dir", default=str(DEFAULT_JOBS_DIR))
    sub.add_parser("list", help="list registered jobs")
    p_check = sub.add_parser("check", help="check registry vs manifests")
    p_check.add_argument("--jobs-dir", default=str(DEFAULT_JOBS_DIR))
    p_show = sub.add_parser("show", help="show one job")
    p_show.add_argument("slug")
    args = parser.parse_args(argv)

    conn = init_db(Path(args.db))
    if args.command == "backfill":
        slugs = backfill(conn, Path(args.jobs_dir))
        print(f"registered {len(slugs)} job(s): {', '.join(slugs)}")
        return 0
    if args.command == "list":
        for job in list_jobs(conn):
            print(
                f"{job['slug']:45s} {str(job['status']):18s} "
                f"{str(job['topic'])[:60]}"
            )
        return 0
    if args.command == "check":
        problems = check_consistency(conn, Path(args.jobs_dir))
        if problems:
            print(f"{len(problems)} mismatch(es):")
            for p in problems:
                print(f"  - {p}")
            return 1
        print("registry matches manifests")
        return 0
    if args.command == "show":
        job = get_job(conn, args.slug)
        if job is None:
            print(f"no such job: {args.slug}", file=sys.stderr)
            return 1
        print(json.dumps(job, indent=2, default=str))
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
