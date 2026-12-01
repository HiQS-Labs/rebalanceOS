"""GitHub's own quota picture, sampled on request (GH-373).

``GET /rate_limit`` is free: GitHub does not count it against any quota. That makes it the
right instrument for watching the shared counter, which several devices and every app token
on one account all draw from. One sample is one JSON line; a run of them is the timeline that
says when a burst started and how fast it went.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

from rebalance.ingest import auth_log
from rebalance.ingest._http import GitHubClient
from rebalance.lib import time_ops
from rebalance.lib.json_ops import _json_dumps

QUOTA_LOG_FILENAME = "github_quota.jsonl"
# The three windows GitHub reports that anyone budgets against.
QUOTA_RESOURCES = ("core", "graphql", "search")
_RESOURCE_FIELDS = ("limit", "remaining", "used", "reset")


def sample_github_quota(token: str) -> dict[str, Any]:
    """One sample: when it was taken, and the core/graphql/search windows at that moment.

    Raises :class:`GitHubHTTPError` when GitHub does not answer.
    """
    # Not counted in any job summary: the request is free and the command prints its own line.
    client = GitHubClient(token, job_label="github-quota-log", record_requests=False)
    payload = client.get_json("/rate_limit")
    resources = payload.get("resources") if isinstance(payload, dict) else None
    resources = resources if isinstance(resources, dict) else {}
    sample: dict[str, Any] = {"ts": time_ops.now_iso(), "resources": {}}
    for name in QUOTA_RESOURCES:
        block = resources.get(name)
        block = block if isinstance(block, dict) else {}
        sample["resources"][name] = {field: block.get(field) for field in _RESOURCE_FIELDS}
    return sample


def quota_log_path() -> Path:
    """Where samples land by default: beside the other per-device logs under temp/logs."""
    return auth_log._log_dir() / QUOTA_LOG_FILENAME


def record_quota_samples(
    token: str,
    *,
    log_path: Path,
    count: int = 1,
    interval: float = 60.0,
    sleep: Callable[[float], None] | None = None,
) -> list[dict[str, Any]]:
    """Append up to ``count`` samples to ``log_path``, ``interval`` seconds apart; return them.

    ``count=0`` samples until interrupted. The interval runs between samples, never before
    the first or after the last, so a single sample returns at once. Each line is flushed as
    it is written, so a timeline stays readable while the command is still running.
    """
    sleep = sleep or time.sleep  # resolved per call so a test can replace time.sleep
    samples: list[dict[str, Any]] = []
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with log_path.open("a", encoding="utf-8") as handle:
            while count <= 0 or len(samples) < count:
                if samples:
                    sleep(interval)
                sample = sample_github_quota(token)
                handle.write(_json_dumps(sample) + "\n")
                handle.flush()
                samples.append(sample)
    except KeyboardInterrupt:
        # The operator stopped an open-ended run: what was sampled is already on disk.
        pass
    return samples
