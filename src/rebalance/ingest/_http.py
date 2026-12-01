"""
Shared GitHub HTTP client.

Replaces three near-duplicate helpers that grew up in parallel:

* ``github_scan._headers`` + ``github_scan._get``
  — used "Authorization: token X" (v3 syntax), returned ``(status, data | None)``.
* the GitHub knowledge sync's former header, GET, and pagination helpers
  — used "Authorization: Bearer X" (GitHub's current syntax), raised
    RuntimeError on HTTP error, and supported an optional updated-at cutoff.

The two header forms are interchangeable at the API level (GitHub accepts both),
but the duplication meant a fix to one path (rate-limit handling, retry logic,
new audit fields) never reached the other. ``GitHubClient`` is the single home.

Two response modes are offered so the existing call sites don't need behavior
changes during migration:

* :meth:`GitHubClient.get` — returns ``(status, data | None)``. Mirrors
  github_scan's contract. Use when the caller wants to branch on status (e.g.
  treat 422 as "no more pages").
* :meth:`GitHubClient.get_json` — raises :class:`GitHubHTTPError` on any
  non-2xx. Mirrors github_knowledge's contract.

Retries: 429 / 5xx are retried with exponential backoff up to ``retries``
attempts (jittered, honoring ``Retry-After`` when present). 4xx other than
429 are not retried. Default ``retries=3`` matches the CLAUDE.md "respect
GitHub 5000/hr PAT limits; sleep/retry" guidance. Tests pass ``retries=1``
to keep them deterministic.

Conditional requests (GH-373, finishing #62): a client handed an ``etag_cache``
stores the ETag of each cacheable list response and sends it back as
``If-None-Match`` next time. GitHub's 304 costs no quota, and the client replays
the stored body, so ``get_json`` returns exactly what a full response would have
and no caller changes. Only URLs whose bytes repeat from run to run qualify —
see :func:`is_conditional_cacheable`.
"""

from __future__ import annotations

import atexit
from collections import Counter, defaultdict
import json
import logging
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Protocol
from urllib.parse import SplitResult, parse_qsl, urlencode, urlsplit

from rebalance.lib import time_ops

GITHUB_API = "https://api.github.com"
USER_AGENT = "rebalance-os/0.30"
_API_VERSION = "2022-11-28"

logger = logging.getLogger(__name__)

_PROCESS_RUN_ID = f"pid-{os.getpid()}-{time.time_ns()}"
_ATTRIBUTION_LOCK = threading.Lock()

# How many individual slow requests the job summary keeps. Enough to show a pattern
# (one hung endpoint vs. uniform slowness) without the summary growing with the crawl.
_SLOWEST_KEPT = 5


def _endpoint_path(url: str) -> str:
    """Return a low-cardinality GitHub route name, without query parameters."""
    path = urlsplit(url).path or "/"
    parts = path.strip("/").split("/")
    if parts[:1] == ["repos"] and len(parts) >= 3:
        parts[1:3] = ["{owner}", "{repo}"]
    # GitHub endpoint identifiers (PR, issue, milestone, etc.) are numeric.
    # Normalising them makes the fan-out visible instead of producing one row
    # for every individual resource.
    parts = ["{id}" if part.isdigit() else part for part in parts]
    return "/" + "/".join(part for part in parts if part)


# --- Conditional requests (GH-373, finishing #62) ---------------------------------
#
# Only URLs whose bytes repeat from run to run can ever earn a 304. The per-repo lists do.
# The issues list carries `since=<now>` at second precision and never repeats, and per-item
# paths are asked once per change, so neither belongs in a cache keyed by exact URL: admitting
# them would grow the table without ever producing a hit.
_CACHEABLE_REPO_PATH = re.compile(r"^/repos/[^/]+/[^/]+(?:/(?:branches|labels|milestones|releases|pulls|issues))?$")
# The one list eligible for max-age serving: a repo's labels. Nothing in this repository
# reads the label dictionary hourly, and it changes rarely. The path is matched in full so a
# repo that is itself named "labels" has its repo root treated as a repo root, not as a list.
# Milestones are deliberately absent: release readiness reads them, and conditional
# revalidation already makes an unchanged one nearly free.
_SLOW_METADATA_PATH = re.compile(r"^/repos/[^/]+/[^/]+/labels$")
# A body larger than this is fetched every time. List pages are tens of KB; the cap only
# exists so one pathological response cannot bloat the cache.
MAX_CACHEABLE_BODY_BYTES = 2 * 1024 * 1024
# The most items GitHub returns on one page, whatever a request asks for.
GITHUB_MAX_PAGE_SIZE = 100

_UNUSABLE = object()  # a cached body that cannot be replayed


def _split(url: str) -> "SplitResult":
    return urlsplit(url if url.startswith("http") else f"{GITHUB_API}{url}")


def is_conditional_cacheable(url: str) -> bool:
    """True for the GitHub API's repo root and its list endpoints, when the URL has no ``since``."""
    parts = _split(url)
    if parts.netloc != urlsplit(GITHUB_API).netloc:
        return False
    if _CACHEABLE_REPO_PATH.match(parts.path.rstrip("/")) is None:
        return False
    return not any(key == "since" for key, _ in parse_qsl(parts.query, keep_blank_values=True))


def is_slow_metadata(url: str) -> bool:
    """True for the one list eligible for max-age serving: a repo's labels."""
    return _SLOW_METADATA_PATH.match(_split(url).path.rstrip("/")) is not None


def is_cache_only_eligible(url: str, cached_body: Any) -> bool:
    """Whether a young slow-metadata entry may be answered with no request at all.

    Only a labels list that is provably a single page: the first page, requested with an
    explicit page size, whose cached body is a list shorter than that size. Anything else
    belongs to a list that may have more pages. Its pages are requested one after another,
    so under a max age page 1 could be refreshed while page 2 was still a day old, and an
    entry deleted upstream would then shift page 2's first row onto page 1. Stitched
    together, the list would hold that row twice and lose its last. Without a page size in
    the URL the client cannot tell a complete list from a full page, so that too revalidates.
    """
    if not is_slow_metadata(url) or not isinstance(cached_body, list):
        return False
    query = dict(parse_qsl(_split(url).query, keep_blank_values=True))
    if query.get("page", "1") != "1":
        return False
    per_page = query.get("per_page", "")
    # isdecimal, not isdigit: "²" is a digit to Python and not a number to int().
    return per_page.isdecimal() and 0 < int(per_page) <= GITHUB_MAX_PAGE_SIZE and len(cached_body) < int(per_page)


class HttpCacheStore(Protocol):
    """What the client needs from a conditional-request store.

    ``get`` returns ``(etag, body, fetched_at)`` for a URL or None. ``put`` stores or replaces
    the response for a URL and returns whether it did; with ``observed_at`` (when GitHub
    generated the response) it leaves a row that was generated later alone. ``touch`` records
    that GitHub reconfirmed *etag* at *fetched_at* and returns whether a matching entry
    existed. The SQLite implementation is ``ingest/db/github_http_cache.py``.
    """

    def get(self, url: str) -> tuple[str, str, str] | None: ...

    def put(self, url: str, etag: str, body: str, fetched_at: str, observed_at: float | None = None) -> bool: ...

    def touch(self, url: str, etag: str, fetched_at: str) -> bool: ...


def _replayable(body: str) -> Any:
    """Parse a cached body, or ``_UNUSABLE`` if it cannot be replayed as a response."""
    try:
        parsed = json.loads(body)
    except ValueError:
        return _UNUSABLE
    # GitHub's list and repo endpoints answer with an object or a list, never a bare null.
    return _UNUSABLE if parsed is None else parsed


def _age_seconds(fetched_at: str, now: Any) -> float:
    fetched = time_ops.parse_utc_iso(fetched_at)
    if fetched is None or now is None:
        return float("inf")
    return max(0.0, (now - fetched).total_seconds())


def _used_delta_same_window(first: dict[str, str | int] | None, last: dict[str, str | int] | None) -> int | None:
    """Change in GitHub's own ``x-ratelimit-used`` from a run's first response to its last.

    None when either sample is missing, the two fall in different windows or on different
    quota resources (GH-59: a response can be enforced on another window that shares the
    reset epoch) or the resource is unknown, or a value is not numeric. This is the shared
    counter's movement, every client on the token, measured from the first response on. Read it
    against ``own_charged_after_first_response`` in the same summary: on a quiet token the two
    are equal, and a gap is another client or calls this summary cannot see.
    """
    if not first or not last:
        return None
    if not first.get("reset") or str(first["reset"]) != str(last.get("reset")):
        return None
    if not first.get("resource") or first.get("resource") != last.get("resource"):
        return None  # different or unknown windows are not comparable
    try:
        return int(str(last["used"])) - int(str(first["used"]))
    except (KeyError, TypeError, ValueError):
        return None


class _RequestAttribution:
    """Thread-safe, process-local attribution shared by clients in one job."""

    def __init__(self, job_label: str, run_id: str, *, emits: bool = True) -> None:
        self.job_label = job_label
        self.run_id = run_id
        self._emits = emits
        self.endpoint_counts: Counter[str] = Counter()
        self.endpoint_attempt_counts: Counter[str] = Counter()
        self.logical_requests = 0
        self.attempts = 0
        self.not_modified_count = 0
        # GH-373: charged responses after the first one. The companion of
        # `used_delta_same_window`, which starts at the first response.
        self.charged_after_first_response = 0
        self.rate_limit_first: dict[str, str | int] | None = None
        self.rate_limit_last: dict[str, str | int] | None = None
        self.rate_limit_reset_epochs: set[str] = set()
        self._emitted_attempts = 0
        # GH-59 follow-up. This class counted requests and never timed them, and the cost of
        # the failing job lives in the untimed dimension: the process was observed blocked in
        # a single SSL read for tens of minutes. Few, very slow calls are invisible in a count
        # and obvious in a duration, so counts alone actively misled — they made the job look
        # near-idle while it overran its hour.
        # A plain dict rather than a Counter: Counter is typed to integer values, and these
        # are seconds. The count-shaped containers above are genuinely Counters.
        self.endpoint_seconds: dict[str, float] = defaultdict(float)
        self.endpoint_seconds_max: dict[str, float] = {}
        self.total_seconds = 0.0
        self.slowest: list[dict[str, Any]] = []
        # Attribution for exhaustion, as opposed to a first/last pair that can easily miss it:
        # the lowest `remaining` ever seen and the endpoint that saw it. When a run reports
        # remaining=0 this is what names the spender.
        self.remaining_min: int | None = None
        self.remaining_min_endpoint = ""
        # Conditional requests (GH-373). `conditional_requests` is how many requests offered
        # an ETag; `cache_hits` how many of those GitHub answered 304 (so the stored body was
        # replayed); `cache_served_without_request` how many were answered from the cache
        # with no request at all (slow metadata under its max age).
        self.conditional_requests = 0
        self.cache_hits = 0
        self.cache_served_without_request = 0

    def record_conditional(self) -> None:
        with _ATTRIBUTION_LOCK:
            self.conditional_requests += 1

    def record_cache_hit(self) -> None:
        with _ATTRIBUTION_LOCK:
            self.cache_hits += 1

    def record_cache_served(self) -> None:
        with _ATTRIBUTION_LOCK:
            self.cache_served_without_request += 1

    def record_request(self, url: str) -> None:
        with _ATTRIBUTION_LOCK:
            self.logical_requests += 1
            self.endpoint_counts[_endpoint_path(url)] += 1

    def record_attempt(self, url: str) -> None:
        with _ATTRIBUTION_LOCK:
            self.attempts += 1
            self.endpoint_attempt_counts[_endpoint_path(url)] += 1

    def record_latency(self, url: str, seconds: float) -> None:
        """Record one attempt's wall time, including attempts that ended in an error.

        Timed per ATTEMPT rather than per logical request, and outside the retry backoff, so
        the number means "how long did GitHub take to answer" rather than "how long did we
        wait, sleeps included" — a retried call would otherwise report its own backoff as
        server latency and hide the real shape.
        """
        endpoint = _endpoint_path(url)
        with _ATTRIBUTION_LOCK:
            self.total_seconds += seconds
            self.endpoint_seconds[endpoint] += seconds
            if seconds > self.endpoint_seconds_max.get(endpoint, 0.0):
                self.endpoint_seconds_max[endpoint] = seconds
            # A bounded top-N rather than every sample: a full crawl makes thousands of
            # requests, and the summary has to stay readable in a log line.
            self.slowest.append({"endpoint": endpoint, "seconds": round(seconds, 3)})
            self.slowest.sort(key=lambda row: row["seconds"], reverse=True)
            del self.slowest[_SLOWEST_KEPT:]

    def record_headers(self, status: int, attempt: int, headers: dict[str, str], url: str = "") -> None:
        if status == 304:
            with _ATTRIBUTION_LOCK:
                self.not_modified_count += 1
        if not any(key.startswith("x-ratelimit-") for key in headers):
            return
        # Do not derive a per-job quota delta: this PAT can be shared and a
        # run can cross an hourly reset. Every retained sample carries reset.
        sample: dict[str, str | int] = {
            "status": status,
            "attempt": attempt,
            "limit": headers.get("x-ratelimit-limit", ""),
            "remaining": headers.get("x-ratelimit-remaining", ""),
            "used": headers.get("x-ratelimit-used", ""),
            "reset": headers.get("x-ratelimit-reset", ""),
            "resource": headers.get("x-ratelimit-resource", ""),
        }
        with _ATTRIBUTION_LOCK:
            if self.rate_limit_first is None:
                self.rate_limit_first = sample
            elif status != 304:
                self.charged_after_first_response += 1
            self.rate_limit_last = sample
            if reset := str(sample["reset"]):
                self.rate_limit_reset_epochs.add(reset)
            remaining = str(sample["remaining"])
            if remaining.isdigit() and (self.remaining_min is None or int(remaining) < self.remaining_min):
                self.remaining_min = int(remaining)
                self.remaining_min_endpoint = _endpoint_path(url) if url else ""

    def snapshot(self) -> dict[str, Any]:
        with _ATTRIBUTION_LOCK:
            return {
                "job_label": self.job_label,
                "run_id": self.run_id,
                "logical_requests": self.logical_requests,
                "attempts": self.attempts,
                "not_modified_requests": self.not_modified_count,
                "conditional_requests": self.conditional_requests,
                "cache_hits": self.cache_hits,
                "cache_served_without_request": self.cache_served_without_request,
                "endpoint_counts": dict(sorted(self.endpoint_counts.items())),
                "endpoint_attempt_counts": dict(sorted(self.endpoint_attempt_counts.items())),
                "total_seconds": round(self.total_seconds, 3),
                "endpoint_seconds": {k: round(v, 3) for k, v in sorted(self.endpoint_seconds.items())},
                "endpoint_seconds_max": {k: round(v, 3) for k, v in sorted(self.endpoint_seconds_max.items())},
                "slowest_requests": list(self.slowest),
                "rate_limit_headers": {
                    "first": self.rate_limit_first,
                    "last": self.rate_limit_last,
                    "reset_epochs": sorted(self.rate_limit_reset_epochs),
                    "remaining_min": self.remaining_min,
                    "remaining_min_endpoint": self.remaining_min_endpoint,
                    # GitHub's own counter moved this much between the first and last request
                    # of the run, when both fell in one quota window. Every client on the
                    # token contributes, so it is not this job's spend; it is what shows
                    # whether `attempts` undercounts.
                    "used_delta_same_window": _used_delta_same_window(self.rate_limit_first, self.rate_limit_last),
                    "own_charged_after_first_response": self.charged_after_first_response,
                },
                "rate_limit_note": "Header values are samples, not a per-job quota delta.",
                "used_delta_note": (
                    "Shared counter from the run's first response to its last (all clients on this token), "
                    "not this job's spend. On a quiet token it equals own_charged_after_first_response."
                ),
            }

    def emit_summary(self) -> None:
        if not self._emits:
            return
        with _ATTRIBUTION_LOCK:
            if not self.attempts or self._emitted_attempts == self.attempts:
                return
            self._emitted_attempts = self.attempts
        payload = json.dumps(self.snapshot(), sort_keys=True)
        logger.info("github_http_job_summary %s", payload)
        # The summary is diagnostic output whose whole purpose is to be read after an unattended
        # run, and going only through logger.info meant it never was: the launchd wrappers
        # configure no logging, so the effective level is WARNING and every one of these was
        # discarded in-process. A 46-minute github-sync completed with a full summary computed
        # and not one line of it on disk. stderr is where the wrappers already point (they run
        # the job with `>> "$LOG_FILE" 2>&1`), so this reaches the log without asking every
        # caller to remember to configure logging first.
        if not logger.isEnabledFor(logging.INFO):
            print(f"github_http_job_summary {payload}", file=sys.stderr, flush=True)


_JOB_ATTRIBUTION: dict[tuple[str, str], _RequestAttribution] = {}


def _job_attribution(job_label: str, run_id: str) -> _RequestAttribution:
    key = (job_label, run_id)
    with _ATTRIBUTION_LOCK:
        attribution = _JOB_ATTRIBUTION.get(key)
        if attribution is None:
            attribution = _RequestAttribution(job_label, run_id)
            _JOB_ATTRIBUTION[key] = attribution
        return attribution


def _emit_job_summaries() -> None:
    """Emit one structured summary for each process/run job at shutdown."""
    with _ATTRIBUTION_LOCK:
        attributions = list(_JOB_ATTRIBUTION.values())
    for attribution in attributions:
        attribution.emit_summary()


atexit.register(_emit_job_summaries)


class GitHubHTTPError(RuntimeError):
    """Raised by :meth:`GitHubClient.get_json` on non-2xx responses.

    Carries the HTTP status, URL, and body excerpt so callers can build
    structured diagnostics. ``is_rate_limit`` is True for 429 and 403
    rate-limit responses (which GitHub returns interchangeably for PAT
    quota exhaustion).
    """

    def __init__(self, message: str, status: int, *, url: str = "", body: str = "", is_rate_limit: bool = False):
        super().__init__(message)
        self.status = status
        self.url = url
        self.body = body
        self.is_rate_limit = is_rate_limit


def _is_rate_limit(status: int, response_headers: dict[str, str] | None = None) -> bool:
    if status == 429:
        return True
    if status == 403 and response_headers:
        # GitHub signals primary rate limit with x-ratelimit-remaining: 0 and
        # secondary rate limit with retry-after present.
        remaining = response_headers.get("x-ratelimit-remaining")
        if remaining == "0":
            return True
        if "retry-after" in response_headers:
            return True
    return False


def _retry_after_seconds(headers: dict[str, str], attempt: int) -> float:
    """Compute backoff: honor Retry-After header, else exponential w/ jitter."""
    retry_after = headers.get("retry-after")
    if retry_after:
        try:
            return float(retry_after)
        except ValueError:
            pass
    # Exponential backoff: 1s, 2s, 4s, capped at 16s; +/- 25% jitter.
    base = min(2.0**attempt, 16.0)
    jitter = base * 0.25 * (random.random() * 2 - 1)
    return max(0.5, base + jitter)


class GitHubClient:
    """Thin wrapper over ``urllib`` with retries, pagination, and shared headers.

    Parameters
    ----------
    token:
        GitHub PAT or app-installation token. Sent as ``Authorization: Bearer``.
    timeout:
        Per-request timeout in seconds.
    retries:
        Max attempts on 429/5xx (including the first attempt). ``1`` = no retry.
    sleep:
        Test seam for the backoff sleep call.
    job_label:
        Human-readable job name for request attribution. Defaults to
        ``REBALANCE_GITHUB_JOB_LABEL`` or ``github-api``.
    run_id:
        Correlation id for the job. Defaults to ``REBALANCE_GITHUB_RUN_ID`` or
        a process-scoped id. Clients sharing these values share one counter.
    etag_cache:
        Optional :class:`HttpCacheStore`. When set, ``get_json`` sends stored
        ETags as ``If-None-Match`` for cacheable URLs and replays the stored body
        on a 304 (GH-373). ``get`` and ``get_with_headers`` never use it: their
        callers branch on the status code and read live headers.
    slow_metadata_max_age_seconds:
        When positive, a cached single-page labels list younger than this is served
        with no request at all; see :func:`is_cache_only_eligible`. Default 0: always
        revalidate.
    record_requests:
        Set False for a client whose requests should not appear in any job summary
        (a command whose only call is the free ``/rate_limit`` endpoint). The client
        then keeps its own private counters, outside the registry the exit hook walks.
    """

    def __init__(
        self,
        token: str,
        *,
        timeout: int = 30,
        retries: int = 3,
        sleep=time.sleep,
        user_agent: str = USER_AGENT,
        job_label: str | None = None,
        run_id: str | None = None,
        etag_cache: HttpCacheStore | None = None,
        slow_metadata_max_age_seconds: float = 0.0,
        record_requests: bool = True,
    ) -> None:
        self.token = token
        self.timeout = timeout
        self.retries = max(1, retries)
        self._sleep = sleep
        self._user_agent = user_agent
        self.job_label = job_label or os.environ.get("REBALANCE_GITHUB_JOB_LABEL", "github-api")
        self.run_id = run_id or os.environ.get("REBALANCE_GITHUB_RUN_ID", _PROCESS_RUN_ID)
        self._etag_cache = etag_cache
        self._slow_metadata_max_age_seconds = max(0.0, float(slow_metadata_max_age_seconds))
        # This is deliberately run-scoped rather than client-scoped: legacy
        # github_scan._get() creates a client per request, and must still be
        # represented in one job total.
        if record_requests:
            self._attribution = _job_attribution(self.job_label, self.run_id)
        else:
            # Counted nowhere and never emitted: an unregistered attribution is never
            # reached by the atexit summary, which walks the registry, and it refuses
            # to emit on request too.
            self._attribution = _RequestAttribution(self.job_label, self.run_id, emits=False)

    def headers(self, etag: str | None = None) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": self._user_agent,
            "X-GitHub-Api-Version": _API_VERSION,
        }
        if self.token.strip():
            headers["Authorization"] = f"Bearer {self.token}"
        if etag:
            headers["If-None-Match"] = etag
        return headers

    def _request(self, url: str, etag: str | None = None) -> tuple[int, Any, dict[str, str], str]:
        last_status = 0
        last_body = ""
        last_headers: dict[str, str] = {}
        self._attribution.record_request(url)
        if etag:
            # Counted once per logical request, not per retry: it describes what was
            # offered to GitHub, and a retried offer is the same offer.
            self._attribution.record_conditional()
        for attempt in range(self.retries):
            self._attribution.record_attempt(url)
            req = urllib.request.Request(url, headers=self.headers(etag=etag))
            # Spans the body read as well as the connect: the observed stall was inside
            # resp.read(), not in establishing the connection, so timing only urlopen()
            # would have measured the fast half of a slow request.
            started = time.monotonic()
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    body = resp.read().decode()
                    parsed = json.loads(body) if body else None
                    response_headers = {k.lower(): v for k, v in resp.headers.items()}
                    self._attribution.record_latency(url, time.monotonic() - started)
                    self._attribution.record_headers(resp.status, attempt + 1, response_headers, url)
                    # The raw body rides along so a caller with a cache can store the exact
                    # bytes the ETag was issued for.
                    return resp.status, parsed, response_headers, body
            except urllib.error.HTTPError as exc:
                self._attribution.record_latency(url, time.monotonic() - started)
                last_status = exc.code
                last_headers = {k.lower(): v for k, v in (exc.headers or {}).items()}
                self._attribution.record_headers(last_status, attempt + 1, last_headers, url)
                if last_status == 304:
                    exc.close()
                    return 304, None, last_headers, ""
                try:
                    last_body = exc.read().decode() if exc.fp else ""
                except Exception:  # noqa: BLE001 — body read can fail mid-stream
                    last_body = ""

                retryable = last_status >= 500 or _is_rate_limit(last_status, last_headers)
                if not retryable or attempt + 1 >= self.retries:
                    return last_status, None, last_headers, last_body

                delay = _retry_after_seconds(last_headers, attempt)
                logger.info(
                    "GitHub %s -> %s, retrying in %.1fs (attempt %d/%d)",
                    url,
                    last_status,
                    delay,
                    attempt + 1,
                    self.retries,
                )
                self._sleep(delay)
            except Exception:
                # A socket timeout or connection reset is not an HTTPError, so it would
                # otherwise escape untimed — and a read that hangs until the timeout fires is
                # the single most interesting sample this instrumentation can take. Timed,
                # then re-raised unchanged: this clause observes, it does not handle.
                self._attribution.record_latency(url, time.monotonic() - started)
                raise
        return last_status, None, last_headers, last_body

    def request_summary(self) -> dict[str, Any]:
        """Return the current structured attribution for this client job."""
        return self._attribution.snapshot()

    def emit_request_summary(self) -> None:
        """Emit the current job summary now; process exit emits any pending one."""
        self._attribution.emit_summary()

    def get(self, path_or_url: str, *, etag: str | None = None) -> tuple[int, Any]:
        """Return ``(status, parsed_json_or_None)``. Mirrors github_scan._get."""
        url = path_or_url if path_or_url.startswith("http") else f"{GITHUB_API}{path_or_url}"
        status, data, _, _body = self._request(url, etag=etag)
        return status, data

    def get_with_headers(self, path_or_url: str, *, etag: str | None = None) -> tuple[int, Any, dict[str, str]]:
        """Return ``(status, parsed_json_or_None, response_headers)``.

        Use when the caller needs to read response headers (e.g.
        ``X-OAuth-Scopes`` on ``/user``, ``ETag``). Headers are lowercased.
        """
        url = path_or_url if path_or_url.startswith("http") else f"{GITHUB_API}{path_or_url}"
        status, data, headers, _body = self._request(url, etag=etag)
        return status, data, headers

    def get_json(self, path_or_url: str) -> Any:
        """Return parsed JSON or raise :class:`GitHubHTTPError`.

        Provides the GitHub knowledge sync's former JSON GET behavior. With an
        ``etag_cache`` and a cacheable URL this is a conditional request whose
        304 replays the stored body, so the result is the same either way.
        """
        url = path_or_url if path_or_url.startswith("http") else f"{GITHUB_API}{path_or_url}"
        if self._etag_cache is not None and is_conditional_cacheable(url):
            return self._get_json_cached(url, self._etag_cache)
        status, data, headers, body = self._request(url)
        return self._json_or_raise(url, status, data, headers, body)

    def _get_json_cached(self, url: str, cache: HttpCacheStore) -> Any:
        """:meth:`get_json` for a cacheable URL: offer the stored ETag, replay on 304."""
        entry = self._cache_call(cache.get, url)
        slow = self._slow_metadata_max_age_seconds > 0 and is_slow_metadata(url)
        if (
            entry is not None
            and slow
            and _age_seconds(entry[2], time_ops.now_utc()) < self._slow_metadata_max_age_seconds
        ):
            served = _replayable(entry[1])
            if served is not _UNUSABLE and is_cache_only_eligible(url, served):
                self._attribution.record_cache_served()
                return served
            # A young multi-page list falls through: every page revalidates together.

        status, data, headers, body = self._request(url, etag=entry[0] if entry is not None else None)
        if status == 304:
            replayed = _replayable(entry[1]) if entry is not None else _UNUSABLE
            if replayed is not _UNUSABLE:
                self._attribution.record_cache_hit()
                if slow:
                    # Keyed by the ETag this 304 validated: a later entry that replaced it
                    # in the meantime was confirmed by its own response, not by this one.
                    self._cache_call(cache.touch, url, entry[0], time_ops.now_iso())
                return replayed
            # GitHub confirmed an ETag for a body we cannot replay. Never surface the
            # 304: ask once more, plainly, and store what comes back.
            status, data, headers, body = self._request(url)
        if 200 <= status < 300:
            etag = headers.get("etag") or ""
            # Characters never outnumber bytes, so the cheap check comes first.
            if etag and len(body) <= MAX_CACHEABLE_BODY_BYTES and len(body.encode()) <= MAX_CACHEABLE_BODY_BYTES:
                # observed_at is when GitHub generated this response. Two refreshes can
                # share one database and answer out of turn; the store keeps whichever
                # response was generated later, so a late older one cannot win.
                self._cache_call(
                    cache.put,
                    url,
                    etag,
                    body,
                    time_ops.now_iso(),
                    time_ops.http_date_epoch(headers.get("date")),
                )
        return self._json_or_raise(url, status, data, headers, body)

    def _json_or_raise(self, url: str, status: int, data: Any, headers: dict[str, str], body: str) -> Any:
        if 200 <= status < 300:
            return data
        raise GitHubHTTPError(
            f"GitHub API request failed: {status} {url}",
            status=status,
            url=url,
            body=body,
            is_rate_limit=_is_rate_limit(status, headers),
        )

    @staticmethod
    def _cache_call(fn: Callable[..., Any], *args: Any) -> Any:
        """Call the cache and swallow any failure: the cache is an optimisation, never a dependency."""
        try:
            return fn(*args)
        except Exception:  # noqa: BLE001 — a broken cache must degrade to a plain request
            logger.warning(
                "GitHub HTTP cache %s failed; carrying on without the cache", getattr(fn, "__name__", "call")
            )
            return None

    @staticmethod
    def build_url(base_url: str, **params: Any) -> str:
        cleaned = {key: value for key, value in params.items() if value not in ("", None)}
        if not cleaned:
            return base_url
        return f"{base_url}?{urlencode(cleaned, doseq=True)}"

    def paginate(
        self,
        base_url: str,
        *,
        stop_updated_before: str = "",
        per_page: int = 100,
        fetch_json: Callable[[str], Any] | None = None,
        **params: Any,
    ) -> list[dict[str, Any]]:
        """Walk a paginated list endpoint, accumulating items.

        Stops at the first page with
        ``updated_at < stop_updated_before`` (per row, when the param is set)
        or when a page is short of ``per_page`` items. ``fetch_json`` is an
        injectable test seam; production callers use this client's
        :meth:`get_json` path.
        """
        page = 1
        results: list[dict[str, Any]] = []
        while True:
            url = self.build_url(base_url, per_page=per_page, page=page, **params)
            data = (fetch_json or self.get_json)(url)
            if not isinstance(data, list) or not data:
                break
            stop = False
            for row in data:
                updated_at = str(row.get("updated_at") or "")
                if stop_updated_before and updated_at and updated_at < stop_updated_before:
                    stop = True
                    break
                results.append(row)
            if stop or len(data) < per_page:
                break
            page += 1
        return results
