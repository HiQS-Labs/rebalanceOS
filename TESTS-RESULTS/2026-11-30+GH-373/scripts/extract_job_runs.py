#!/usr/bin/env python3
"""GH-373 campaign: primitive records from the hourly GitHub job's own log.

Reads one device's ``github_sync_<date>.log`` (written by the scheduled job; a machine-local
file, passed as an argument and never committed) and emits one JSON line per run with the
fields the job's own ``github_http_job_summary`` reports. Those summaries are the job's
self-report; they are what this campaign takes as the baseline, not an independent count.

Usage: extract_job_runs.py <github_sync_YYYY-MM-DD.log> [--endpoints]
  --endpoints  also print the endpoint mix of the last run (path -> attempts, % of run)
"""

from __future__ import annotations

import json
import re
import sys

SCHEMA_VERSION = 1
RUN_RE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] === rebalance hourly github sync (\w+)")


def runs(lines: list[str]) -> list[dict]:
    out: list[dict] = []
    current: dict | None = None
    for line in lines:
        match = RUN_RE.match(line)
        if match and match.group(2) == "starting":
            current = {"started_local": match.group(1)}
            continue
        if match and match.group(2) == "complete" and current is not None:
            current["completed_local"] = match.group(1)
            out.append(current)
            current = None
            continue
        if current is not None and "skipped_ignored" in line:
            value = re.search(r'"skipped_ignored":\s*(\d+)', line)
            if value:
                current["skipped_ignored"] = int(value.group(1))
        if current is not None and "github_http_job_summary" in line:
            try:
                current["summary"] = json.loads(line[line.index("{") :])
            except ValueError:
                current["summary_error"] = "unparseable summary line"
    return out


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    lines = open(argv[1], encoding="utf-8", errors="replace").read().splitlines()
    all_runs = runs(lines)
    last_summary: dict = {}
    for index, run in enumerate(all_runs, 1):
        summary = run.get("summary") or {}
        endpoints = summary.get("endpoint_attempt_counts") or {}
        last_summary = summary or last_summary
        record = {
            "schema_version": SCHEMA_VERSION,
            "run_index": index,
            "started_local": run["started_local"],
            "completed_local": run.get("completed_local"),
            "attempts": summary.get("attempts"),
            "logical_requests": summary.get("logical_requests"),
            "not_modified_requests": summary.get("not_modified_requests"),
            "http_seconds": summary.get("total_seconds"),
            "repo_root_calls": endpoints.get("/repos/{owner}/{repo}"),
            "skipped_ignored": run.get("skipped_ignored"),
            "rate_limit_headers": summary.get("rate_limit_headers"),
        }
        print(json.dumps(record, sort_keys=True))
    if "--endpoints" in argv:
        groups: dict[str, int] = {}
        for key, value in (last_summary.get("endpoint_attempt_counts") or {}).items():
            label = re.sub(r"[0-9a-f]{40}", "<sha>", key).replace("/repos/{owner}/{repo}", "") or "(repo root)"
            groups[label] = groups.get(label, 0) + value
        total = sum(groups.values()) or 1
        print("# endpoint mix of the last run", file=sys.stderr)
        for label, value in sorted(groups.items(), key=lambda item: -item[1]):
            print(f"# {value:>5}  {100 * value / total:5.1f}%  {label}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
