#!/usr/bin/env python3
"""GH-373 campaign: what does one connection-per-call cost?

The cache store opens the shared database gateway on every get and put and closes it on exit,
so it never holds a connection across a network request. That choice is only reasonable if an
open is cheap relative to the ~0.3 s a GitHub request takes. This measures it on a migrated
temporary database with the candidate's own store class.

Usage (from a checkout of the candidate, with its virtualenv):
  PYTHONPATH=src .venv/bin/python TESTS-RESULTS/2026-11-30+GH-373/scripts/store_cost.py [N]
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

from rebalance.ingest.db import db_connection, run_migrations
from rebalance.ingest.db.github_http_cache import GithubHttpCache


def main(argv: list[str]) -> int:
    n = int(argv[1]) if len(argv) > 1 else 400
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "rebalance.db"
        with db_connection(db_path) as conn:
            run_migrations(conn)
        store = GithubHttpCache(db_path)
        body = json.dumps(
            [{"name": f"label-{i}", "color": "ff0000", "description": "", "default": False} for i in range(40)]
        )
        url = "https://api.github.com/repos/example/widgets/labels?per_page=100&page=1"

        started = time.perf_counter()
        for i in range(n):
            store.put(url, f'"e{i}"', body, "2026-11-30T12:00:00+00:00")
        put_seconds = time.perf_counter() - started

        store.get(url)  # warm the filesystem cache once
        started = time.perf_counter()
        for _ in range(n):
            store.get(url)
        get_seconds = time.perf_counter() - started

    print(
        json.dumps(
            {
                "schema_version": 1,
                "operations_each": n,
                "put_us_per_call": round(put_seconds / n * 1e6, 1),
                "get_us_per_call": round(get_seconds / n * 1e6, 1),
                "body_bytes": len(body),
                "note": "one connection open+close per call, sqlite-vec loaded each time, on a local SSD; a GitHub list request takes ~0.3 s",
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
