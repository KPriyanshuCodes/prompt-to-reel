"""Metrics storage + schema for Milestone 4 (Analytics).

Milestone 4 preparatory build: the storage and parsing layer for Instagram
Reels insights, written against the M3 interface contract (MILESTONE-3-PLAN.md
§1/§4) so it is ready the moment M3's Graph client exists.

Rules (from ROADMAP.md + the M4 brief):
- Only metrics Meta actually returns for Reels. Every metric field supports
  null with a reason — unknown metrics stay null, never zero, never invented.
- No invented numbers, no invented benchmarks.
- Storage is a JSON metrics file per job (output/jobs/<slug>/metrics.json)
  with an append-only list of snapshots; the report reads that file. The
  SQLite state store is NOT created here (another agent owns state/).
- A Reel with no published Instagram media ID has NO metrics (not zeros).
"""
import json
from datetime import datetime, timezone
from pathlib import Path

# Reels media-insights metrics Meta returns (IG Media Insights).
# Meta's metric names in the API response: "views" (Reels), "reach",
# "likes", "comments", "shares", "saved". Older responses may use "plays"
# for Reels views; that is accepted as an alias for views.
METRIC_FIELDS = ("views", "reach", "likes", "comments", "shares", "saves")

# API metric name -> our field name.
API_NAME_MAP = {
    "views": "views",
    "plays": "views",
    "reach": "reach",
    "likes": "likes",
    "comments": "comments",
    "shares": "shares",
    "saved": "saves",
    "saves": "saves",
}

REASON_NOT_RETURNED = "not returned by API"
REASON_NO_MEDIA = "not published — no Instagram media ID"
REASON_NO_PERMISSION = (
    "instagram_business_manage_insights not granted "
    "or not offered in the dashboard"
)
REASON_NOT_FETCHED = "not fetched yet"


def empty_metric_values(reason=REASON_NOT_FETCHED):
    """All metric fields, each null with the same reason."""
    return {field: {"value": None, "reason": reason} for field in METRIC_FIELDS}


def empty_snapshot(job, media_id=None, reason=REASON_NOT_FETCHED,
                   retrieved_at=None):
    """A snapshot with every metric null, carrying its reason."""
    return {
        "job": job,
        "media_id": media_id,
        "retrieved_at": retrieved_at or _utcnow(),
        "source": "instagram_graph_api",
        "permission": "instagram_business_manage_insights",
        "unavailable_reason": reason,
        "metrics": empty_metric_values(reason),
    }


def _utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_media_insights(payload, job, media_id, retrieved_at=None):
    """Parse a GET /{ig-media-id}/insights response into a snapshot.

    Meta's shape: {"data": [{"name": "views", "values": [{"value": 123}]},
    ...]}. Unknown metric names are ignored (but listed in
    "unrecognised_names" so a new Meta metric is visible, not silently
    dropped). A metric absent from the response stays null with reason
    "not returned by API" — never zero.
    """
    values = empty_metric_values(REASON_NOT_RETURNED)
    unrecognised = []
    data = payload.get("data", []) if isinstance(payload, dict) else []
    for entry in data:
        name = entry.get("name")
        field = API_NAME_MAP.get(name)
        if field is None:
            unrecognised.append(name)
            continue
        vals = entry.get("values") or []
        if vals and isinstance(vals[0], dict) and "value" in vals[0]:
            raw = vals[0]["value"]
            try:
                values[field] = {"value": int(raw), "reason": None}
            except (TypeError, ValueError):
                values[field] = {
                    "value": None,
                    "reason": f"non-numeric value returned by API: {raw!r}",
                }
    snapshot = {
        "job": job,
        "media_id": media_id,
        "retrieved_at": retrieved_at or _utcnow(),
        "source": "instagram_graph_api",
        "permission": "instagram_business_manage_insights",
        "unavailable_reason": None,
        "metrics": values,
        "unrecognised_names": unrecognised,
    }
    return snapshot


def parse_account_insights(payload):
    """Parse a GET /{ig-user-id}/insights response (account-level).

    Returns a dict of field -> {"value", "reason"} for whatever the API
    returned (typically "reach" for period=day). Absent fields are not
    invented; the caller stores only what was returned.
    """
    out = {}
    data = payload.get("data", []) if isinstance(payload, dict) else []
    for entry in data:
        name = entry.get("name")
        vals = entry.get("values") or []
        if vals and isinstance(vals[0], dict) and "value" in vals[0]:
            try:
                out[name] = {"value": int(vals[0]["value"]), "reason": None}
            except (TypeError, ValueError):
                out[name] = {
                    "value": None,
                    "reason": f"non-numeric value returned by API: {vals[0]['value']!r}",
                }
    return out


def engagement_rate(snapshot):
    """Engagement rate = (likes + comments + shares + saves) / views.

    Computed ONLY from numbers Meta actually returned. Returns None when
    views is missing/zero or any engagement component is missing — never
    a rate built on invented or zero-filled numbers.
    """
    metrics = snapshot.get("metrics", {})
    views = metrics.get("views", {}).get("value")
    if not views:
        return None
    total = 0
    for field in ("likes", "comments", "shares", "saves"):
        value = metrics.get(field, {}).get("value")
        if value is None:
            return None
        total += value
    return total / views


def metric_age_seconds(snapshot, now=None):
    """Age of a snapshot in seconds (None if no retrieval timestamp)."""
    retrieved = snapshot.get("retrieved_at")
    if not retrieved:
        return None
    try:
        then = datetime.fromisoformat(retrieved)
    except ValueError:
        return None
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    ref = now or datetime.now(timezone.utc)
    return max(0.0, (ref - then).total_seconds())


def metrics_path(job_dir):
    return Path(job_dir) / "metrics.json"


def load_metrics(job_dir):
    """Load a job's metrics file; None when the job has never been measured."""
    path = metrics_path(job_dir)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def latest_snapshot(job_dir):
    """Most recent snapshot for a job, or None."""
    data = load_metrics(job_dir)
    if not data:
        return None
    snapshots = data.get("snapshots", [])
    return snapshots[-1] if snapshots else None


def save_metrics(job_dir, snapshot):
    """Append a snapshot to the job's metrics file (append-only history).

    The file keeps every snapshot ever recorded plus a "latest" pointer.
    It never overwrites history. Returns the path written.
    """
    job_dir = Path(job_dir)
    job_dir.mkdir(parents=True, exist_ok=True)
    path = metrics_path(job_dir)
    data = load_metrics(job_dir) or {
        "job": snapshot.get("job"),
        "media_id": snapshot.get("media_id"),
        "snapshots": [],
    }
    data["job"] = snapshot.get("job", data.get("job"))
    data["media_id"] = snapshot.get("media_id", data.get("media_id"))
    data["snapshots"].append(snapshot)
    data["latest"] = snapshot
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def load_all_metrics(jobs_root):
    """All jobs under jobs_root that have a metrics.json, as (slug, data)."""
    jobs_root = Path(jobs_root)
    out = []
    if not jobs_root.exists():
        return out
    for job_dir in sorted(jobs_root.iterdir()):
        if not job_dir.is_dir():
            continue
        data = load_metrics(job_dir)
        if data is not None:
            out.append((job_dir.name, data))
    return out


def published_media_id(manifest):
    """Instagram media ID from a job manifest, or None.

    M3 records publishing as manifest["published"] = {"media_id": ...,
    "permalink": ...}. Until then it is False/None. A Reel with no media
    ID has NO metrics — this function is the single place that decides
    whether a job is fetchable at all.
    """
    published = manifest.get("published") if isinstance(manifest, dict) else None
    if not isinstance(published, dict):
        return None
    media_id = published.get("media_id")
    return media_id or None
