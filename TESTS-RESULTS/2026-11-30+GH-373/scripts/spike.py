#!/usr/bin/env python3
"""GH-373 Phase 0 spike: does GitHub answer 304 to a conditional list request, and is it free?

Protocol (frozen in PROJECT/2-WORKING/GH-373-GITHUB-SYNC-QUOTA.md, "Phase 0 spike"). Six
requests through the candidate's own HTTP client, in this order:

  pre_control    GET /rate_limit                              free      -> core.used, core.reset
  request 1      GET /repos/<owner>/<repo>                    charged   -> 200 + ETag
  request 2      GET /repos/<owner>/<repo>/labels?per_page=100&page=1   charged -> 200 + ETag
  request 3      request 1's URL with If-None-Match           free?     -> 304
  request 4      request 2's URL with If-None-Match           free?     -> 304
  post_control   GET /rate_limit                              free      -> core.used

The outcome is decided by ``classify()`` from the recorded samples alone, never by the run:

  PASS          both repeats are 304; every response is on the pre-control's core window
                (``x-ratelimit-resource`` is "core" and ``x-ratelimit-reset`` equals the
                control's reset); the counter rose by exactly one for each of the two
                charged requests and not at all across the two conditional ones.
  FAIL          a 200 offered no ETag; a repeat came back 200 (the validator is not
                stable); or the counter rose after BOTH conditional requests (a charged 304).
  INCONCLUSIVE  anything else: the window rolled mid-spike, a header is missing, another
                client on the same token moved the counter between our requests, or a
                request failed. Rerun in a quieter minute; do not read it as either answer.

Usage (from a checkout of the candidate, with its virtualenv):
  PYTHONPATH=src .venv/bin/python spike.py --repo owner/name --out records.jsonl
  PYTHONPATH=src .venv/bin/python spike.py --classify records.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
ORDER = (
    "pre_control",
    "repo_root",
    "labels_page_1",
    "repo_root_conditional",
    "labels_page_1_conditional",
    "post_control",
)
CHARGED = ("repo_root", "labels_page_1")
CONDITIONAL = ("repo_root_conditional", "labels_page_1_conditional")
REQUESTS = CHARGED + CONDITIONAL


def _used(record: dict[str, Any]) -> int | None:
    value = record.get("used")
    return value if isinstance(value, int) else None


def classify(records: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """Return ``(outcome, reasons)`` for one spike's records. Pure: no I/O, no clock."""
    by_name = {record["name"]: record for record in records}
    missing = [name for name in ORDER if name not in by_name]
    if missing:
        return "INCONCLUSIVE", [f"missing samples: {', '.join(missing)}"]
    pre = by_name["pre_control"]
    post = by_name["post_control"]
    reasons: list[str] = []

    for name in CHARGED:
        record = by_name[name]
        if record.get("status") != 200 or not record.get("etag"):
            return "FAIL", [
                f"{name}: expected a 200 carrying an ETag, got {record.get('status')} with etag={record.get('etag')!r}"
            ]

    for name in CONDITIONAL:
        record = by_name[name]
        if record.get("status") == 200:
            return "FAIL", [
                f"{name}: offered ETag {record.get('if_none_match')!r} and GitHub answered 200: the validator is not stable"
            ]

    unstable = [name for name in CONDITIONAL if by_name[name].get("status") != 304]
    if unstable:
        return "INCONCLUSIVE", [f"{name}: status {by_name[name].get('status')} (not a 200 and not a 304)"]

    window = str(pre.get("reset"))
    for name in REQUESTS + ("post_control",):
        record = by_name[name]
        if record.get("resource", "core") != "core":
            reasons.append(f"{name}: enforced resource is {record.get('resource')!r}, not core")
        if str(record.get("reset")) != window:
            reasons.append(f"{name}: reset {record.get('reset')} is not the pre-control's {window}")
    if reasons:
        return "INCONCLUSIVE", reasons

    used = {name: _used(by_name[name]) for name in ORDER}
    if any(value is None for value in used.values()):
        return "INCONCLUSIVE", [f"x-ratelimit-used missing on: {', '.join(n for n, v in used.items() if v is None)}"]

    for name in CONDITIONAL:
        offered, answered = by_name[name].get("if_none_match"), by_name[name].get("etag")
        if offered and answered and offered != answered:
            reasons.append(f"{name}: answered ETag {answered!r} differs from the offered {offered!r}")

    charged_after = {
        name: used[name] - used[previous] for name, previous in zip(CONDITIONAL, ("labels_page_1",) + CONDITIONAL[:1])
    }
    if all(rise > 0 for rise in charged_after.values()):
        reasons.append(f"the counter rose after both conditional requests ({charged_after}): a 304 that is charged")
        return "FAIL", reasons

    expected = {
        "repo_root": used["pre_control"] + 1,
        "labels_page_1": used["pre_control"] + 2,
        "repo_root_conditional": used["pre_control"] + 2,
        "labels_page_1_conditional": used["pre_control"] + 2,
        "post_control": used["pre_control"] + 2,
    }
    moved = {name: (used[name], want) for name, want in expected.items() if used[name] != want}
    if moved:
        reasons.append(
            f"the counter is not where two charged requests and two free 304s put it, name: (seen, expected) {moved}"
        )
        reasons.append("another client on this token, or a charged 304; this run cannot tell which")
        return "INCONCLUSIVE", reasons
    return "PASS", reasons


def _sample(name: str, url: str, offered: str | None, status: int, headers: dict[str, str]) -> dict[str, Any]:
    def integer(key: str) -> int | None:
        value = headers.get(key, "")
        return int(value) if value.isdigit() else None

    return {
        "schema_version": SCHEMA_VERSION,
        "name": name,
        "url": url,
        "if_none_match": offered,
        "status": status,
        "etag": headers.get("etag") or None,
        "resource": headers.get("x-ratelimit-resource"),
        "reset": integer("x-ratelimit-reset"),
        "used": integer("x-ratelimit-used"),
        "remaining": integer("x-ratelimit-remaining"),
    }


def _control(name: str, client: Any) -> dict[str, Any]:
    core = (client.get_json("/rate_limit").get("resources") or {}).get("core") or {}
    return {
        "schema_version": SCHEMA_VERSION,
        "name": name,
        "url": "/rate_limit",
        "status": 200,
        "reset": core.get("reset"),
        "used": core.get("used"),
        "remaining": core.get("remaining"),
        "resource": "core",
    }


def run(repo: str, run_id: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Make the six requests with the candidate client. Returns (records, context)."""
    from rebalance.ingest import config
    from rebalance.ingest._http import GitHubClient

    token, source = config.get_github_token_with_source()
    context = {"run_id": run_id, "repo": repo, "token_source": source}  # never the token itself
    client = GitHubClient(token or "", job_label="gh373-spike", run_id=run_id, record_requests=False, retries=1)
    records = [_control("pre_control", client)]
    urls = {"repo_root": f"/repos/{repo}", "labels_page_1": f"/repos/{repo}/labels?per_page=100&page=1"}
    etags: dict[str, str] = {}
    for name, url in urls.items():
        status, _, headers = client.get_with_headers(url)
        records.append(_sample(name, url, None, status, headers))
        etags[name] = headers.get("etag") or ""
    for name, url in urls.items():
        status, _, headers = client.get_with_headers(url, etag=etags[name] or None)
        records.append(_sample(f"{name}_conditional", url, etags[name] or None, status, headers))
    records.append(_control("post_control", client))
    return records, context


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", help="owner/name of a public repo to probe")
    parser.add_argument("--out", type=Path, help="write the primitive records here, one JSON per line")
    parser.add_argument("--classify", type=Path, help="classify an existing record file instead of running")
    args = parser.parse_args(argv)
    if args.classify:
        records = [json.loads(line) for line in args.classify.read_text(encoding="utf-8").splitlines() if line.strip()]
    elif args.repo and args.out:
        records, context = run(args.repo, args.out.stem)
        args.out.write_text(
            "".join(json.dumps({**r, "run_id": context["run_id"]}, sort_keys=True) + "\n" for r in records),
            encoding="utf-8",
        )
        print(json.dumps(context, sort_keys=True))
    else:
        parser.error("give --repo and --out, or --classify")
    outcome, reasons = classify(records)
    print(outcome)
    for reason in reasons:
        print(f"  - {reason}")
    return {"PASS": 0, "FAIL": 1}.get(outcome, 2)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
