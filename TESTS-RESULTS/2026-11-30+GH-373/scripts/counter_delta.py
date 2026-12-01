#!/usr/bin/env python3
"""GH-373 campaign: the shared counter's movement during each job run, from the job's own headers.

Each ``github_http_job_summary`` keeps GitHub's ``x-ratelimit-used`` at the job's first and
last request. Their difference, plus one for the first request itself, is how many requests
reached the shared counter while the job's HTTP phase ran. Set against the job's own
``attempts`` it shows what the job cannot account for: other devices' jobs in the same
minute, or calls its summary does not see.

Usage: counter_delta.py job-runs.jsonl   (primitive records from extract_job_runs.py)
"""

from __future__ import annotations

import json
import sys

SCHEMA_VERSION = 1


def counter_delta(run: dict) -> dict | None:
    headers = run.get("rate_limit_headers") or {}
    first, last = headers.get("first") or {}, headers.get("last") or {}
    if not first or not last or not first.get("reset") or str(first["reset"]) != str(last.get("reset")):
        return None
    if run.get("attempts") is None:
        return None
    # A run can span a window boundary yet end with first and last samples on the same epoch
    # only if the counter rolled and came back; any second epoch in the trace disqualifies it.
    if len(headers.get("reset_epochs") or []) > 1:
        return None
    moved = int(str(last["used"])) - int(str(first["used"])) + 1
    return {
        "schema_version": SCHEMA_VERSION,
        "run_index": run.get("run_index"),
        "started_local": run.get("started_local"),
        "attempts": run["attempts"],
        "counter_moved_during_run": moved,
        "not_this_jobs_count": moved - run["attempts"],
        "first_used": int(str(first["used"])),
        "last_used": int(str(last["used"])),
        "reset_epoch": int(str(first["reset"])),
        "attempts_are_a_floor": moved > run["attempts"],
    }


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    kept = dropped = 0
    for line in open(argv[0], encoding="utf-8"):
        if not line.strip():
            continue
        record = counter_delta(json.loads(line))
        if record is None:
            dropped += 1  # more than one quota window in the trace, or no attempts
            continue
        print(json.dumps(record, sort_keys=True))
        kept += 1
    print(f"# {kept} run(s) with both samples in one window; {dropped} skipped", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
