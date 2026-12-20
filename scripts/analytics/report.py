"""Performance reports for Milestone 4 (Analytics).

Usage:
  python -m scripts.analytics.report --job <slug>
  python -m scripts.analytics.report --job <slug> --fetch
  python -m scripts.analytics.report --all
  python -m scripts.analytics.report --all --fetch

--job writes analytics-report.md into output/jobs/<slug>/.
--all writes a per-job report for every job with metrics plus a
cross-Reel comparison report at output/jobs/analytics-comparison.md.
--fetch collects fresh insights first (needs the M3 token loader and a
live Graph API; without them it fails loudly with a clear reason).

Rules (from ROADMAP.md + the M4 brief):
- Engagement rate is computed only from numbers Meta actually returned.
- Recommendations are rule-based, from this project's own data only.
  With no data, the report says so. No invented benchmarks, no claimed
  "best time to post" — posting-time data is not collected, so no such
  recommendation is ever made.
- A Reel with no metrics gets a report that says so — never zeros.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .insights import collect_and_save, http_request
from .metrics import (
    METRIC_FIELDS,
    engagement_rate,
    latest_snapshot,
    load_all_metrics,
    load_metrics,
    metric_age_seconds,
    published_media_id,
)

ROOT = Path(__file__).resolve().parents[2]
JOBS_ROOT = ROOT / "output" / "jobs"

METRIC_LABELS = {
    "views": "Views (plays)",
    "reach": "Reach",
    "likes": "Likes",
    "comments": "Comments",
    "shares": "Shares",
    "saves": "Saves",
}


def _fmt_value(entry):
    """'1,234' for a returned number; '— (reason)' for a missing one."""
    if entry is None:
        return "— (no data)"
    value = entry.get("value")
    if value is None:
        return f"— ({entry.get('reason') or 'not available'})"
    return f"{value:,}"


def _age_text(snapshot):
    age = metric_age_seconds(snapshot)
    if age is None:
        return "unknown age"
    hours = age / 3600
    if hours < 1:
        return f"{age / 60:.0f} minutes old"
    if hours < 48:
        return f"{hours:.1f} hours old"
    return f"{hours / 24:.1f} days old"


def _job_context(job_dir):
    """Topic, hook, style, duration from a job's manifest (best effort)."""
    manifest_path = Path(job_dir) / "manifest.json"
    if not manifest_path.exists():
        return {}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    hook = manifest.get("winning_hook")
    if not hook:
        scenes = manifest.get("scenes") or []
        if scenes:
            hook = (scenes[0].get("subtitle") or "").replace("\n", " ").strip()
    video = manifest.get("video") or {}
    return {
        "topic": manifest.get("topic") or Path(job_dir).name,
        "hook": hook or "—",
        "style": manifest.get("style") or "—",
        "duration_s": video.get("duration_s"),
        "published": manifest.get("published"),
    }


def render_job_report(job_dir):
    """Markdown report for one job. Always renderable, even with no data."""
    job_dir = Path(job_dir)
    slug = job_dir.name
    ctx = _job_context(job_dir)
    data = load_metrics(job_dir)
    snapshot = latest_snapshot(job_dir)
    lines = [f"# Performance report — {ctx.get('topic') or slug}", ""]
    lines.append(f"Job: `{slug}`  |  Style: {ctx.get('style')}  |  "
                 f"Duration: {ctx.get('duration_s') or '—'} s")
    lines.append(f"Hook: {ctx.get('hook')}")
    lines.append("")

    if snapshot is None:
        lines.append("## Metrics")
        lines.append("")
        lines.append("No metrics have been collected for this Reel yet.")
        lines.append("")
        lines.append("This usually means the Reel has not been published "
                     "through the Instagram API, or insights have not been "
                     "fetched since publishing. A Reel with no published "
                     "Instagram media ID has no metrics — not zeros.")
        lines.append("")
        lines.append("Run `python -m scripts.analytics.report --job "
                     f"{slug} --fetch` after publishing (needs the M3 "
                     "Graph client and the insights permission).")
        return "\n".join(lines)

    media_id = snapshot.get("media_id")
    lines.append("## Metrics")
    lines.append("")
    lines.append(f"Instagram media ID: `{media_id or '—'}`")
    lines.append(f"Retrieved: {snapshot.get('retrieved_at')} "
                 f"({_age_text(snapshot)})")
    if snapshot.get("unavailable_reason"):
        lines.append(f"Availability: {snapshot['unavailable_reason']}")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("|---|---|")
    for field in METRIC_FIELDS:
        lines.append(f"| {METRIC_LABELS[field]} | "
                     f"{_fmt_value(snapshot['metrics'].get(field))} |")
    lines.append("")
    rate = engagement_rate(snapshot)
    if rate is not None:
        lines.append(f"Engagement rate: **{rate * 100:.2f}%** "
                     "(likes + comments + shares + saves) / views, "
                     "computed only from numbers Meta returned.")
    else:
        lines.append("Engagement rate: **not computable** — views or an "
                     "engagement component was not returned by the API, "
                     "so no rate is invented.")
    lines.append("")
    snapshots = (data or {}).get("snapshots", [])
    if len(snapshots) > 1:
        lines.append(f"History: {len(snapshots)} snapshots recorded in "
                     "metrics.json (append-only).")
        lines.append("")
    account = snapshot.get("account")
    if account:
        lines.append("## Account insights (same retrieval)")
        lines.append("")
        for name, entry in sorted(account.items()):
            lines.append(f"- {name}: {_fmt_value(entry)}")
        lines.append("")
    lines.append("## Recommendations")
    lines.append("")
    lines.append("No recommendations from a single Reel on its own. "
                 "Recommendations need at least two published Reels with "
                 "metrics — see the comparison report "
                 "(`--all`) once more Reels are published.")
    return "\n".join(lines)


def _rows_with_metrics(jobs_root=JOBS_ROOT):
    """[(slug, ctx, snapshot)] for jobs whose latest snapshot has any value."""
    rows = []
    for slug, data in load_all_metrics(jobs_root):
        snapshot = (data.get("snapshots") or [None])[-1]
        if snapshot is None:
            continue
        if all(snapshot["metrics"][f]["value"] is None for f in METRIC_FIELDS):
            continue
        ctx = _job_context(Path(jobs_root) / slug)
        rows.append((slug, ctx, snapshot))
    return rows


def recommendations(rows):
    """Rule-based recommendations from the project's own data only.

    Returns a list of Markdown bullet lines. With fewer than two Reels
    with metrics, says so. Never invents benchmarks or a best posting time.
    """
    if len(rows) < 2:
        return ["- Not enough data yet: recommendations need at least two "
                "published Reels with metrics. Publish another Reel and "
                "fetch its insights first."]
    ranked = sorted(
        rows,
        key=lambda r: (r[2]["metrics"]["views"]["value"] or 0),
        reverse=True,
    )
    top_slug, top_ctx, top = ranked[0]
    bottom_slug, bottom_ctx, bottom = ranked[-1]
    top_views = top["metrics"]["views"]["value"]
    bottom_views = bottom["metrics"]["views"]["value"]
    lines = [
        f"- Most viewed so far: **{top_ctx.get('topic')}** "
        f"({top_views:,} views). Its hook was: "
        f"\"{top_ctx.get('hook')}\".",
    ]
    if bottom_views is not None and top_views:
        lines.append(
            f"- Least viewed so far: **{bottom_ctx.get('topic')}** "
            f"({bottom_views:,} views). Its hook was: "
            f"\"{bottom_ctx.get('hook')}\"."
        )
        if top_views > bottom_views:
            lines.append(
                "- The higher-viewed Reel's hook is the one to study for "
                "the next Reel — same topic area, same format, different "
                "hook. This is a comparison of two data points, not a "
                "proven rule."
            )
    rates = [(engagement_rate(s), slug, ctx)
             for slug, ctx, s in rows]
    rates = [r for r in rates if r[0] is not None]
    if rates:
        best_rate, best_slug, best_ctx = max(rates, key=lambda r: r[0])
        lines.append(
            f"- Highest engagement rate: **{best_ctx.get('topic')}** "
            f"({best_rate * 100:.2f}%)."
        )
    else:
        lines.append("- Engagement rate could not be computed for any Reel "
                     "yet (views or an engagement component was not "
                     "returned).")
    styles = {}
    for slug, ctx, snap in rows:
        styles.setdefault(ctx.get("style"), []).append(slug)
    if len(styles) > 1:
        lines.append(
            "- Styles compared so far: " +
            ", ".join(f"{s} ({len(v)} Reel(s))" for s, v in styles.items()) +
            ". Too few Reels to conclude one style performs better."
        )
    return lines


def render_comparison_report(jobs_root=JOBS_ROOT):
    """Markdown comparison across all jobs that have metrics."""
    rows = _rows_with_metrics(jobs_root)
    lines = ["# Cross-Reel performance comparison", "",
             f"Generated: {datetime.now(timezone.utc).isoformat(timespec='seconds')} UTC",
             ""]
    if not rows:
        lines.append("No published Reels with metrics yet.")
        lines.append("")
        lines.append("Publish a Reel through the Instagram API (M3), then "
                     "fetch its insights. A Reel with no published media ID "
                     "has no metrics — not zeros — and is excluded here.")
        return "\n".join(lines)
    lines.append("| Reel | Views | Reach | Likes | Comments | Shares | Saves | Engagement |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for slug, ctx, snap in sorted(
            rows, key=lambda r: (r[2]["metrics"]["views"]["value"] or 0),
            reverse=True):
        rate = engagement_rate(snap)
        rate_text = f"{rate * 100:.2f}%" if rate is not None else "—"
        cells = [ctx.get("topic") or slug]
        for field in METRIC_FIELDS:
            entry = snap["metrics"].get(field) or {}
            cells.append(f"{entry.get('value'):,}" if entry.get("value") is not None else "—")
        cells.append(rate_text)
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")
    lines.append("## Recommendations")
    lines.append("")
    lines.extend(recommendations(rows))
    lines.append("")
    lines.append("Caveat: these recommendations compare only the Reels in "
                 "this project that have metrics. With few Reels, any "
                 "pattern may be noise. No benchmark from outside this "
                 "project is used, and no best time to post is claimed — "
                 "posting-time data is not collected.")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Instagram Reel analytics reports")
    parser.add_argument("--job", help="Job slug under output/jobs/")
    parser.add_argument("--all", action="store_true",
                        help="Report on every job with metrics + comparison")
    parser.add_argument("--fetch", action="store_true",
                        help="Fetch fresh insights first (needs M3 token loader + live API)")
    args = parser.parse_args(argv)
    if not args.job and not args.all:
        parser.error("give --job <slug> or --all")

    if args.fetch:
        if args.job:
            collect_and_save(JOBS_ROOT / args.job, http_request)
            print(f"Fetched fresh insights for {args.job}.")
        else:
            for job_dir in sorted(JOBS_ROOT.iterdir()):
                if not job_dir.is_dir():
                    continue
                manifest = job_dir / "manifest.json"
                if not manifest.exists():
                    continue
                if published_media_id(json.loads(manifest.read_text(encoding="utf-8"))) is None:
                    continue
                collect_and_save(job_dir, http_request)
                print(f"Fetched fresh insights for {job_dir.name}.")

    if args.job:
        job_dir = JOBS_ROOT / args.job
        if not job_dir.is_dir():
            print(f"error: no such job: {job_dir}", file=sys.stderr)
            return 2
        text = render_job_report(job_dir)
        out = job_dir / "analytics-report.md"
        out.write_text(text, encoding="utf-8")
        print(f"Wrote {out}")
    if args.all:
        for slug, _data in load_all_metrics(JOBS_ROOT):
            text = render_job_report(JOBS_ROOT / slug)
            out = JOBS_ROOT / slug / "analytics-report.md"
            out.write_text(text, encoding="utf-8")
            print(f"Wrote {out}")
        text = render_comparison_report(JOBS_ROOT)
        out = JOBS_ROOT / "analytics-comparison.md"
        out.write_text(text, encoding="utf-8")
        print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
