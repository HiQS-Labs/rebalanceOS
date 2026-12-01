#!/usr/bin/env python3
"""GH-373 campaign: mutation witnesses.

Each mutation breaks one guard the new tests claim to pin. A mutation that leaves its tests
green would mean the test is decorative. Every mutated file is restored from a copy of its
own bytes taken before the mutation, and the restore is verified.

Usage (from a checkout of the candidate, with its virtualenv):
  .venv/bin/python TESTS-RESULTS/2026-11-30+GH-373/scripts/mutate.py
"""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PYTEST = [str(ROOT / ".venv" / "bin" / "python"), "-m", "pytest", "-q", "-p", "no:cacheprovider", "--no-header"]
HTTP = "src/rebalance/ingest/_http.py"
SPIKE = "TESTS-2026-11-30+GH-373/scripts/spike.py".replace("TESTS-2026", "TESTS-RESULTS/2026")

MUTATIONS = [
    (
        "M1 the 304 replay is removed (a 304 falls through to a plain GET)",
        HTTP,
        "            if replayed is not _UNUSABLE:\n                self._attribution.record_cache_hit()",
        "            if False:  # MUTANT: never replay\n                self._attribution.record_cache_hit()",
        ["tests/test_github_http_cache.py"],
    ),
    (
        "M2 every young slow-metadata entry is served from the cache, multi-page or not",
        HTTP,
        '    query = dict(parse_qsl(_split(url).query, keep_blank_values=True))\n    if query.get("page", "1") != "1":',
        '    return True  # MUTANT: page coherence ignored\n    query = dict(parse_qsl(_split(url).query, keep_blank_values=True))\n    if query.get("page", "1") != "1":',
        ["tests/test_github_http_cache.py"],
    ),
    (
        "M3 slow metadata is matched by suffix again (a repo named labels has a stale root)",
        HTTP,
        '    return _SLOW_METADATA_PATH.match(_split(url).path.rstrip("/")) is not None',
        '    return _split(url).path.rstrip("/").endswith("/labels")  # MUTANT',
        ["tests/test_github_http_cache.py"],
    ),
    (
        "M4 the hourly refresh no longer waits",
        "src/rebalance/ingest/index_ops.py",
        "                time.sleep(device_delay)",
        "                pass  # MUTANT: no wait",
        ["tests/test_github_sync_quota.py"],
    ),
    (
        "M5 the quota sampler's requests join the job summary again",
        "src/rebalance/ingest/github_quota.py",
        "record_requests=False)",
        "record_requests=True)  # MUTANT",
        ["tests/test_github_sync_quota.py"],
    ),
    (
        "M6 a setter reads the shared settings file non-strictly again",
        "src/rebalance/ingest/config.py",
        '    config = _read_config(strict=True)\n    config["github_sync_conditional_requests_enabled"] = bool(enabled)',
        '    config = _read_config()  # MUTANT\n    config["github_sync_conditional_requests_enabled"] = bool(enabled)',
        ["tests/test_github_sync_quota.py"],
    ),
    (
        "M7 a 304 refreshes any entry for the URL, whatever ETag it validated",
        "src/rebalance/ingest/db/github_http_cache.py",
        'SET fetched_at = ? WHERE url = ? AND etag = ?",\n                (fetched_at, url, etag),',
        'SET fetched_at = ? WHERE url = ?",  # MUTANT\n                (fetched_at, url),',
        ["tests/test_github_http_cache.py"],
    ),
    (
        "M8 the strict spike classifier stops checking where the counter ended up",
        SPIKE,
        "    if moved:\n",
        "    if False:  # MUTANT\n",
        ["tests/test_gh373_spike_classifier.py"],
    ),
    (
        "M9 the cache store replaces a newer observation with a response GitHub generated earlier",
        "src/rebalance/ingest/db/github_http_cache.py",
        "                WHERE excluded.observed_at IS NULL\n                   OR {HTTP_CACHE_TABLE}.observed_at IS NULL\n                   OR excluded.observed_at >= {HTTP_CACHE_TABLE}.observed_at\n",
        "                WHERE 1 = 1 -- MUTANT: ordering guard removed\n",
        ["tests/test_github_http_cache.py"],
    ),
    (
        "M10 every young labels entry is served from the cache again, whatever its page size or body",
        HTTP,
        "    return per_page.isdecimal() and 0 < int(per_page) <= GITHUB_MAX_PAGE_SIZE and len(cached_body) < int(per_page)\n",
        "    return True  # MUTANT\n",
        ["tests/test_github_http_cache.py"],
    ),
    (
        "M11 the rollback settings command stops translating the damaged-file error",
        "src/rebalance/cli/config_cmds.py",
        "    try:\n        set_github_sync_conditional_requests_enabled(enabled)\n    except ValueError as exc:\n        raise typer.BadParameter(str(exc)) from exc\n",
        "    set_github_sync_conditional_requests_enabled(enabled)  # MUTANT\n",
        ["tests/test_github_sync_quota.py"],
    ),
    (
        "M12 the spike classifier stops checking that the records are complete and in order",
        SPIKE,
        "    if names != list(ORDER):",
        "    if False:  # MUTANT",
        ["tests/test_gh373_spike_classifier.py"],
    ),
    (
        "M13 the counter delta subtracts across two quota resources, or an unknown one, again",
        HTTP,
        '    if not first.get("resource") or first.get("resource") != last.get("resource"):\n        return None  # different or unknown windows are not comparable\n',
        "    pass  # MUTANT\n",
        ["tests/test_github_http_cache.py"],
    ),
]


def main() -> int:
    survived = []
    for name, rel, old, new, tests in MUTATIONS:
        path = ROOT / rel
        original = path.read_bytes()
        text = original.decode("utf-8")
        if text.count(old) != 1:
            print(f"ANCHOR ERROR  {name}: anchor found {text.count(old)} times in {rel}")
            return 3
        path.write_bytes(text.replace(old, new).encode("utf-8"))
        try:
            run = subprocess.run([*PYTEST, *tests], cwd=ROOT, capture_output=True, text=True, timeout=600)
        finally:
            path.write_bytes(original)
        assert path.read_bytes() == original, f"restore failed for {rel}"
        failed = sorted(
            line.split("::", 1)[1].split(" ", 1)[0] for line in run.stdout.splitlines() if line.startswith("FAILED")
        )
        verdict = "KILLED" if run.returncode != 0 and failed else "SURVIVED"
        if verdict == "SURVIVED":
            survived.append(name)
        summary = next((line for line in run.stdout.splitlines() if " passed" in line or " failed" in line), "")
        print(f"{verdict}  {name}")
        print(f"        {summary}")
        for test in failed[:6]:
            print(f"        red: {test}")
        if len(failed) > 6:
            print(f"        ... and {len(failed) - 6} more")
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", *(m[1] for m in MUTATIONS)], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    print()
    print(f"tracked files changed after restoring: {dirty or 'none'}")
    print(f"{len(MUTATIONS) - len(survived)} of {len(MUTATIONS)} mutations killed")
    return 1 if survived or dirty else 0


if __name__ == "__main__":
    raise SystemExit(main())
