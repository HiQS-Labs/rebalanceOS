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

The outcome is decided by ``classify()`` from the recorded samples alone, never by the run.
It is strict: PASS needs a complete, well-formed trace and nothing it cannot explain.

  PASS          exactly these six records, in order; both controls succeeded; every request
                reports the resource ``core`` and the pre-control's reset as an integer; each
                repeat carried its own request's URL and ETag; both repeats are 304; and the
                counter rose by exactly one for each charged request and not at all across
                the two conditional ones.
  FAIL          GitHub offers no validator, or does not honour one: a charged request answered
                200 without an ETag, or a repeat answered 200.
  INCONCLUSIVE  anything else. In particular the counter moving anywhere it should not: a
                304 that is charged and a request from another client on the same token look
                identical in the numbers, so neither is called FAIL here. Also a missing or
                failed request, the window rolling, a header missing, records missing or out
                of order, a repeat that does not match the request it repeats, no credential.

A PASS settles the premise for these two URLs under these conditions; it does not measure
what a fleet saves. Usage (from a checkout of the candidate, with its virtualenv):

  PYTHONPATH=src .venv/bin/python spike.py --repo owner/name --out records.jsonl
  PYTHONPATH=src .venv/bin/python spike.py --classify records.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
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
REPEATS = {"repo_root_conditional": "repo_root", "labels_page_1_conditional": "labels_page_1"}
REQUESTS = CHARGED + tuple(REPEATS)
RESOURCE = "core"
REPO_ROOT_URL = re.compile(r"^/repos/[^/]+/[^/]+$")
LABELS_ROUTE = "/labels?per_page=100&page=1"
# The window as /rate_limit reports it and as a response header enforces it are two
# readings of one window; live, they differ by about a second (GH-59 saw the same).
RESET_TOLERANCE_SECONDS = 5


def _inconclusive(reason: str) -> tuple[str, list[str]]:
    return "INCONCLUSIVE", [reason]


def classify(records: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """Return ``(outcome, reasons)`` for one spike's records. Pure: no I/O, no clock."""
    names = [record.get("name") for record in records]
    if names != list(ORDER):
        return _inconclusive(f"records are {names}, not exactly {list(ORDER)} in that order")
    if any(
        type(record.get("schema_version")) is not int or record["schema_version"] != SCHEMA_VERSION
        for record in records
    ):
        return _inconclusive("a record carries another schema version")  # exact int: True == 1 in Python
    pre, *requests, post = records
    by_name = dict(zip(REQUESTS, requests))

    for control in (pre, post):
        if control.get("status") == "failed" or control.get("error"):
            return _inconclusive(f"{control['name']}: not read ({control.get('error')})")

    # The trace must be the frozen experiment, not merely six well-formed records.
    if pre.get("url") != "/rate_limit" or post.get("url") != "/rate_limit":
        return _inconclusive("the controls were not read from /rate_limit")
    # Recorded as a path by the runner; a fixture may carry the absolute form.
    root_url, labels_url = (str(by_name[name].get("url")).removeprefix("https://api.github.com") for name in CHARGED)
    if not isinstance(root_url, str) or not REPO_ROOT_URL.match(root_url):
        return _inconclusive(f"repo_root is not a repository root URL: {root_url!r}")
    if labels_url != root_url + LABELS_ROUTE:
        return _inconclusive(
            f"labels_page_1 is not that repository's first labels page at the frozen size: {labels_url!r}"
        )

    for control in (pre, post):
        if control.get("status") != 200 or control.get("resource") != RESOURCE:
            return _inconclusive(
                f"{control['name']}: the reported window was not read "
                f"(status {control.get('status')}, resource {control.get('resource')!r}, error {control.get('error')})"
            )
    if type(pre.get("reset")) is not int or type(pre.get("used")) is not int:
        return _inconclusive("the pre-control carries no integer reset and used")
    window = pre["reset"]

    for name in REQUESTS:
        record = by_name[name]
        if record.get("status") == "failed" or record.get("error"):
            return _inconclusive(f"{name}: the request failed ({record.get('error')})")
        if type(record.get("reset")) is not int or abs(record["reset"] - window) > RESET_TOLERANCE_SECONDS:
            return _inconclusive(
                f"{name}: enforced on the window {record.get('reset')!r} while the control reported {window!r}: "
                "the quota window rolled mid-spike"
            )
        if record.get("resource") != RESOURCE:
            return _inconclusive(f"{name}: enforced resource is {record.get('resource')!r}, not {RESOURCE!r}")
    if type(post.get("reset")) is not int or abs(post["reset"] - window) > RESET_TOLERANCE_SECONDS:
        return _inconclusive("the quota window rolled between the pre- and post-control")

    for name in CHARGED:
        record = by_name[name]
        if record.get("status") != 200:
            return _inconclusive(f"{name}: status {record.get('status')}, not a 200")
        if not record.get("etag"):
            return "FAIL", [f"{name}: a 200 with no ETag, so there is no validator to offer"]

    for repeat, original in REPEATS.items():
        record, source = by_name[repeat], by_name[original]
        if record.get("url") != source.get("url") or record.get("if_none_match") != source.get("etag"):
            return _inconclusive(f"{repeat}: does not repeat {original} with its ETag")
        if record.get("status") == 200:
            return "FAIL", [
                f"{repeat}: offered ETag {source['etag']!r} and GitHub answered 200: the validator is not stable"
            ]
        if record.get("status") != 304:
            return _inconclusive(f"{repeat}: status {record.get('status')}, not a 200 and not a 304")
        if record.get("etag") not in (None, source["etag"]):
            return _inconclusive(f"{repeat}: answered ETag {record.get('etag')!r}, offered {source['etag']!r}")

    used = {name: by_name[name].get("used") for name in REQUESTS}
    if any(type(value) is not int for value in used.values()) or type(post.get("used")) is not int:
        return _inconclusive("x-ratelimit-used is missing or not an integer on at least one sample")

    expected = {
        "repo_root": pre["used"] + 1,
        "labels_page_1": pre["used"] + 2,
        "repo_root_conditional": pre["used"] + 2,
        "labels_page_1_conditional": pre["used"] + 2,
        "post_control": pre["used"] + 2,
    }
    moved = {
        name: (post["used"] if name == "post_control" else used[name], want)
        for name, want in expected.items()
        if (post["used"] if name == "post_control" else used[name]) != want
    }
    if moved:
        return _inconclusive(
            f"the counter is not where two charged requests and two free 304s put it, name: (seen, expected) {moved}. "
            "Either another client on this token made requests during the spike, or a 304 was charged; "
            "the numbers cannot tell which. Rerun in a quieter minute."
        )
    return "PASS", []


def _record(name: str, url: str, offered: str | None, status: int, headers: dict[str, str]) -> dict[str, Any]:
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
    core = (client.get_json("/rate_limit").get("resources") or {}).get(RESOURCE) or {}
    return {
        "schema_version": SCHEMA_VERSION,
        "name": name,
        "url": "/rate_limit",
        "status": 200,
        "resource": RESOURCE,
        "reset": core.get("reset"),
        "used": core.get("used"),
        "remaining": core.get("remaining"),
    }


def _failed(name: str, error: str, url: str = "") -> dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "name": name, "url": url, "status": "failed", "error": error}


def run(repo: str, run_id: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Make the six requests with the candidate client. Returns (records, context).

    A failed request is recorded as a failed sample instead of raised, so the record file is
    always written and the classifier can name what went wrong.
    """
    from rebalance.ingest import config
    from rebalance.ingest._http import GitHubClient, GitHubHTTPError

    token, source = config.get_github_token_with_source()
    context = {"run_id": run_id, "repo": repo, "token_source": source}  # never the token itself
    if not (token or "").strip():
        return [_failed(name, "no GitHub credential available") for name in ORDER], context
    client = GitHubClient(token, job_label="gh373-spike", run_id=run_id, record_requests=False, retries=1)
    records: list[dict[str, Any]] = []

    def control(name: str) -> None:
        try:
            records.append(_control(name, client))
        except GitHubHTTPError as exc:
            records.append(_failed(name, f"HTTP {exc.status}"))
        except OSError as exc:
            records.append(_failed(name, type(exc).__name__))

    def request(name: str, url: str, etag: str | None) -> str:
        try:
            status, _, headers = client.get_with_headers(url, etag=etag)
        except GitHubHTTPError as exc:
            status, headers = exc.status, {k.lower(): v for k, v in (getattr(exc, "headers", None) or {}).items()}
            if status != 304:  # the client returns a 304 itself; anything else here failed
                records.append(_failed(name, f"HTTP {status}", url))
                return ""
        except OSError as exc:
            records.append(_failed(name, type(exc).__name__, url))
            return ""
        records.append(_record(name, url, etag, status, headers))
        return headers.get("etag") or ""

    urls = {"repo_root": f"/repos/{repo}", "labels_page_1": f"/repos/{repo}/labels?per_page=100&page=1"}
    control("pre_control")
    etags = {name: request(name, url, None) for name, url in urls.items()}
    for repeat, original in REPEATS.items():
        request(repeat, urls[original], etags[original] or None)
    control("post_control")
    return records, context


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", help="owner/name of a public repo to probe")
    parser.add_argument("--out", type=Path, help="write the primitive records here, one JSON per line")
    parser.add_argument("--classify", type=Path, help="classify an existing record file instead of running")
    args = parser.parse_args(argv)
    context: dict[str, Any] = {}
    if args.classify:
        records = [json.loads(line) for line in args.classify.read_text(encoding="utf-8").splitlines() if line.strip()]
    elif args.repo and args.out:
        records, context = run(args.repo, args.out.stem)
        args.out.write_text(
            "".join(json.dumps({**record, "run_id": context["run_id"]}, sort_keys=True) + "\n" for record in records),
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
