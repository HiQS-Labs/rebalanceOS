#!/usr/bin/env python3
"""GH-373 campaign: the numbers in SUMMARY.md's headline table, recomputed from the primitives.

Reads the campaign's own primitive records and prints one JSON line per family. SUMMARY.md
cites this output; a number there that no line here carries is unsupported. Nothing is
measured: a change in a primitive file changes the output.

Usage: summarize.py [campaign-dir]   (default: the folder above this script)
"""

from __future__ import annotations

import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1


def records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def spread(values: list[float]) -> dict:
    return {"min": min(values), "median": statistics.median(values), "max": max(values)}


def job_runs(rows: list[dict]) -> dict:
    return {
        "runs": len(rows),
        "attempts": spread([r["attempts"] for r in rows]),
        "attempts_total": sum(r["attempts"] for r in rows),
        "not_modified_requests_total": sum(r["not_modified_requests"] for r in rows),
        "skipped_ignored_total": sum(r["skipped_ignored"] for r in rows),
        "repo_root_calls": sorted({r["repo_root_calls"] for r in rows}),
        "http_seconds": spread([r["http_seconds"] for r in rows]),
        "limit": sorted({str((r["rate_limit_headers"]["first"] or {}).get("limit")) for r in rows}),
    }


def counter_delta(rows: list[dict]) -> dict:
    moved = [r["counter_moved_during_run"] for r in rows]
    elsewhere = [r["not_this_jobs_count"] for r in rows]
    return {
        "runs": len(rows),
        "attempts": spread([r["attempts"] for r in rows]),
        "counter_moved_during_run": spread(moved),
        "not_this_jobs_count": spread(elsewhere),
        "not_this_jobs_share_of_counter": round(sum(elsewhere) / sum(moved), 3),
    }


def quota_samples(rows: list[dict]) -> dict:
    """Intake samples of the free /rate_limit. Reports the steepest fall inside any 60 s."""
    stamp = "%Y-%m-%dT%H:%M:%SZ"
    # Hand-recorded times vary in precision (``20:57Z``, ``20:50:30Z``) and a leading ``~`` marks
    # one approximate to the minute; ISO parsing takes both and either still orders.
    points = sorted(
        (datetime.fromisoformat(str(r["at"]).lstrip("~")).timestamp(), r["core_remaining"])
        for r in rows
        if r.get("core_remaining") is not None
    )
    if not points:
        raise ValueError("no sample carries core_remaining")
    steepest = 0
    for i, (at_i, remaining_i) in enumerate(points):
        for at_j, remaining_j in points[: i + 1]:
            if at_i - at_j <= 60:
                steepest = max(steepest, remaining_j - remaining_i)
    core = [remaining for _, remaining in points]
    return {
        "samples": len(points),
        "first_at": datetime.fromtimestamp(points[0][0], tz=timezone.utc).strftime(stamp),
        "last_at": datetime.fromtimestamp(points[-1][0], tz=timezone.utc).strftime(stamp),
        "core_remaining": {"min": min(core), "max": max(core)},
        "steepest_fall_in_60s": steepest,
        "approximate_times": sum(1 for r in rows if str(r.get("at", "")).startswith("~")),
        "source": sorted({r.get("source", "") for r in rows}),
    }


def main(argv: list[str]) -> int:
    campaign = Path(argv[1]).resolve() if len(argv) > 1 else Path(__file__).resolve().parent.parent
    families = {
        "job_runs": (campaign / "job-runs.jsonl", job_runs),
        "counter_delta": (campaign / "counter-delta.jsonl", counter_delta),
        "quota_samples": (campaign / "quota-samples.jsonl", quota_samples),
    }
    for name, (path, derive) in families.items():
        rows = records(path)
        if not rows:
            print(f"{path.name}: no records", file=sys.stderr)
            return 1
        print(json.dumps({"family": name, "schema_version": SCHEMA_VERSION, **derive(rows)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
