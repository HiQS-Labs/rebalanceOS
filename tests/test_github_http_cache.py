"""Conditional requests and cached-body replay for the GitHub sync (GH-373; finishes #62's ETag half).

Every test drives the real client through a scripted ``urlopen`` that answers ``If-None-Match``
the way GitHub does: same ETag -> 304, changed body -> 200 with a new ETag. The scripted server
never counts a 304 against ``x-ratelimit-used``, which is the property the change relies on.
"""

from __future__ import annotations

import json
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest

from rebalance.ingest import _http, config as config_module
from rebalance.ingest._http import GitHubClient, GitHubHTTPError, is_conditional_cacheable
from rebalance.ingest.db import db_connection, ensure_schema, run_migrations
from rebalance.ingest.db import migrate
from rebalance.ingest.db.github_http_cache import GithubHttpCache, HttpCacheEntry
from rebalance.ingest.github_knowledge import purge_github_repo_data, sync_github_repo
from rebalance.lib import time_ops

API = "https://api.github.com"
REPO = f"{API}/repos/AcmeOrg/widgets"
LABELS_PAGE_1 = f"{REPO}/labels?per_page=100&page=1"
MILESTONES = f"{REPO}/milestones?per_page=100&page=1&state=all&sort=due_on&direction=asc"
RESET = "1900000000"
DAY = 24 * 3600


class _Response:
    status = 200

    def __init__(self, headers: dict[str, str], body: bytes) -> None:
        self.headers = headers
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def read(self):
        return self._body


class _ScriptedGitHub:
    """A GitHub stand-in keyed by request path. ``calls`` records ``(url, if_none_match)``."""

    def __init__(self) -> None:
        self.payloads: dict[str, bytes] = {}
        self.etags: dict[str, str] = {}
        self.calls: list[tuple[str, str | None]] = []
        self.used = 100
        self.reset = RESET
        self.headers_date = None  # the response's Date header, when a test sets one
        self.resource = "core"  # the window a response is enforced on (x-ratelimit-resource)

    def _rate_headers(self) -> dict[str, str]:
        headers = {"x-ratelimit-used": str(self.used), "x-ratelimit-reset": self.reset}
        if self.resource:
            headers["x-ratelimit-resource"] = self.resource
        if self.headers_date:
            headers["date"] = self.headers_date
        return headers

    def serve(self, url: str, payload: object, etag: str) -> None:
        """Serve *payload* for a URL. A URL with a query string is matched exactly, so pages
        of one list can differ; a bare path matches every query on that path."""
        key = url if "?" in url else urlsplit(url).path
        self.payloads[key] = json.dumps(payload).encode()
        self.etags[key] = etag

    def __call__(self, req, timeout=None):
        url = req.full_url
        path = urlsplit(url).path
        inm = req.get_header("If-none-match")
        self.calls.append((url, inm))
        key = url if url in self.payloads else path
        assert key in self.payloads, f"scripted GitHub has no payload for {url}"
        etag = self.etags.get(key, "")
        if inm is not None and etag and inm == etag:
            raise urllib.error.HTTPError(
                url,
                304,
                "Not Modified",
                hdrs={"etag": etag, **self._rate_headers()},
                fp=None,
            )
        self.used += 1  # GitHub counts a 200 and does not count a 304
        return _Response(
            {"etag": etag, **self._rate_headers()},
            self.payloads[key],
        )


class _MemoryStore:
    def __init__(self) -> None:
        self.rows: dict[str, HttpCacheEntry] = {}
        self.puts = 0
        self.touches = 0
        self.observed: dict[str, float | None] = {}  # when GitHub generated the held response

    def get(self, url: str) -> HttpCacheEntry | None:
        return self.rows.get(url)

    def put(self, url: str, etag: str, body: str, fetched_at: str, observed_at: float | None = None) -> bool:
        self.puts += 1
        held = self.observed.get(url)
        if observed_at is not None and held is not None and observed_at < held:
            return False  # GitHub generated this response before the one already held
        self.rows[url] = HttpCacheEntry(etag, body, fetched_at)
        if observed_at is not None:
            self.observed[url] = observed_at
        return True

    def touch(self, url: str, etag: str, fetched_at: str) -> None:
        self.touches += 1
        old = self.rows[url]
        if old.etag == etag:  # only the entry the 304 actually validated
            self.rows[url] = HttpCacheEntry(old.etag, old.body, fetched_at)


class _Clock:
    """Patched onto ``time_ops._current_time`` so "now" is a dial."""

    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self, tz=None):
        return self.now.astimezone(tz or timezone.utc)

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock(monkeypatch) -> _Clock:
    dial = _Clock(datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(time_ops, "_current_time", dial)
    return dial


@pytest.fixture
def github():
    gh = _ScriptedGitHub()
    gh.serve(REPO, {"default_branch": "main", "open_issues_count": 0}, '"repo-1"')
    gh.serve(f"{REPO}/branches", [{"name": "main", "commit": {"sha": "abc"}}], '"branches-1"')
    gh.serve(f"{REPO}/labels", [{"name": "bug", "color": "ff0000"}], '"labels-1"')
    gh.serve(f"{REPO}/milestones", [], '"milestones-1"')
    gh.serve(f"{REPO}/releases", [], '"releases-1"')
    gh.serve(f"{REPO}/pulls", [], '"pulls-1"')
    gh.serve(f"{REPO}/issues", [], '"issues-1"')
    gh.serve(f"{REPO}/issues/7/comments", [], '"comments-1"')
    with patch("urllib.request.urlopen", gh):
        yield gh


_RUN_COUNTER = iter(range(1, 10_000))


def _fresh_run_id() -> str:
    """A per-test run id so the process-wide attribution never bleeds between tests."""
    return f"http-cache-test-{next(_RUN_COUNTER)}"


def _client(store=None, **kwargs) -> GitHubClient:
    return GitHubClient("ghp_test", retries=1, run_id=_fresh_run_id(), etag_cache=store, **kwargs)


# ---------------------------------------------------------------- A4: what is cacheable


@pytest.mark.parametrize(
    "url",
    [
        REPO,
        f"{REPO}/branches?per_page=100&page=1",
        f"{REPO}/labels?per_page=100&page=2",
        MILESTONES,
        f"{REPO}/releases?per_page=100&page=1",
        f"{REPO}/pulls?per_page=100&page=1&state=all&sort=updated&direction=desc",
        f"{REPO}/issues?per_page=100&page=1&state=all",
        f"{REPO}/",
    ],
)
def test_only_stable_list_urls_are_cacheable(url: str) -> None:
    assert is_conditional_cacheable(url)


@pytest.mark.parametrize(
    "url",
    [
        f"{REPO}/issues?per_page=100&page=1&state=all&sort=updated&direction=desc&since=2026-11-23T12%3A00%3A00Z",
        f"{REPO}/commits?per_page=100&since=2026-11-23T12%3A00%3A00Z",
        f"{API}/user",
        f"{API}/users/noelsaw1/events?per_page=100&page=1",
        f"{REPO}/issues/7/comments?per_page=100&page=1",
        f"{REPO}/pulls/7",
        f"{REPO}/commits/abc/check-runs?per_page=100",
        f"{REPO}/branches/main/protection",
        "https://example.invalid/repos/a/b/labels",
    ],
)
def test_time_varying_per_item_and_foreign_urls_are_not_cacheable(url: str) -> None:
    assert not is_conditional_cacheable(url)


def test_paginate_urls_inherit_cacheability() -> None:
    client = _client()
    assert is_conditional_cacheable(client.build_url(f"{REPO}/labels", per_page=100, page=1))
    assert not is_conditional_cacheable(
        client.build_url(f"{REPO}/issues", per_page=100, page=1, since="2026-11-23T12:00:00Z")
    )


# ---------------------------------------------------------------- A1/A2: store, revalidate, replay


def test_first_fetch_stores_etag_and_body(github, clock) -> None:
    store = _MemoryStore()
    data = _client(store).get_json(REPO)

    assert data == {"default_branch": "main", "open_issues_count": 0}
    assert github.calls == [(REPO, None)]
    entry = store.rows[REPO]
    assert entry.etag == '"repo-1"'
    assert json.loads(entry.body) == data
    assert entry.fetched_at == "2026-11-30T12:00:00+00:00"


def test_second_fetch_sends_if_none_match_and_replays_the_cached_body(github, clock) -> None:
    store = _MemoryStore()
    client = _client(store)
    client.get_json(REPO)
    data = client.get_json(REPO)

    assert data == {"default_branch": "main", "open_issues_count": 0}
    assert github.calls == [(REPO, None), (REPO, '"repo-1"')]  # exactly one request each time
    assert store.puts == 1  # a 304 writes nothing
    assert github.used == 101  # one counted request, the 304 was free
    assert client.request_summary()["rate_limit_headers"]["used_delta_same_window"] == 0


def test_changed_list_is_refetched_and_restored(github, clock) -> None:
    store = _MemoryStore()
    client = _client(store)
    client.get_json(REPO)
    github.serve(REPO, {"default_branch": "development", "open_issues_count": 3}, '"repo-2"')
    data = client.get_json(REPO)

    assert data["default_branch"] == "development"
    assert github.calls[1] == (REPO, '"repo-1"')
    assert store.rows[REPO].etag == '"repo-2"'


def test_paginate_replays_every_page(github, clock) -> None:
    page_1, page_2 = f"{REPO}/labels?per_page=100&page=1", f"{REPO}/labels?per_page=100&page=2"
    github.serve(page_1, [{"name": f"label-{n}"} for n in range(100)], '"labels-p1"')
    github.serve(page_2, [{"name": "label-100"}], '"labels-p2"')
    store = _MemoryStore()
    client = _client(store)
    first = client.paginate(f"{REPO}/labels")
    second = client.paginate(f"{REPO}/labels")

    assert len(first) == len(second) == 101
    assert [label["name"] for label in first] == [label["name"] for label in second]
    assert [inm for _, inm in github.calls] == [None, None, '"labels-p1"', '"labels-p2"']
    assert store.rows[page_1].etag == '"labels-p1"'
    assert store.rows[page_2].etag == '"labels-p2"'


def test_real_errors_still_raise(github, clock) -> None:
    store = _MemoryStore()
    client = _client(store)
    client.get_json(REPO)

    def _limited(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", hdrs={"x-ratelimit-remaining": "0"}, fp=None)

    with patch("urllib.request.urlopen", _limited), pytest.raises(GitHubHTTPError) as excinfo:
        client.get_json(REPO)
    assert excinfo.value.status == 403
    assert excinfo.value.is_rate_limit
    # The stored body is kept: a failed revalidation must not evict a good copy.
    assert store.rows[REPO].etag == '"repo-1"'


# ---------------------------------------------------------------- A3: a 304 must never surface


@pytest.mark.parametrize("corrupt", ["", "{not json", "null"])
def test_304_with_an_unusable_cached_body_falls_back_to_one_plain_get(github, clock, corrupt) -> None:
    store = _MemoryStore()
    store.rows[REPO] = HttpCacheEntry('"repo-1"', corrupt, "2026-11-30T12:00:00+00:00")
    data = _client(store).get_json(REPO)

    assert data == {"default_branch": "main", "open_issues_count": 0}
    assert github.calls == [(REPO, '"repo-1"'), (REPO, None)]
    assert json.loads(store.rows[REPO].body) == data


def test_an_entry_evicted_while_the_request_is_in_flight_still_answers_its_304(github, clock, monkeypatch) -> None:
    store = _MemoryStore()
    client = _client(store)
    client.get_json(REPO)
    live_request = client._request

    def _evicting_request(url, etag=None):
        store.rows.clear()  # something else removed the row while GitHub was answering
        return live_request(url, etag=etag)

    monkeypatch.setattr(client, "_request", _evicting_request)
    data = client.get_json(REPO)

    assert data == {"default_branch": "main", "open_issues_count": 0}
    assert len(github.calls) == 2  # the snapshot taken at lookup is replayed; no third request


def test_a_blank_since_parameter_is_still_time_varying() -> None:
    assert not is_conditional_cacheable(f"{REPO}/issues?per_page=100&page=1&state=all&since=")


def test_cache_errors_degrade_to_a_plain_request(github, clock) -> None:
    class _Broken:
        def get(self, url):
            raise RuntimeError("cache is locked")

        def put(self, *args):
            raise RuntimeError("cache is locked")

        def touch(self, *args):
            raise RuntimeError("cache is locked")

    data = _client(_Broken()).get_json(REPO)
    assert data["default_branch"] == "main"
    assert github.calls == [(REPO, None)]


def test_get_and_get_with_headers_do_not_use_the_cache(github, clock) -> None:
    store = _MemoryStore()
    client = _client(store)
    client.get(REPO)
    client.get_with_headers(REPO)

    assert store.rows == {}
    assert [inm for _, inm in github.calls] == [None, None]


# ---------------------------------------------------------------- A2: what is never stored


def test_uncacheable_urls_never_carry_an_etag_and_are_never_stored(github, clock) -> None:
    store = _MemoryStore()
    client = _client(store)
    since = client.build_url(f"{REPO}/issues", per_page=100, page=1, since="2026-11-23T12:00:00Z")

    client.get_json(since)
    client.get_json(since)
    client.get_json(f"{REPO}/issues/7/comments?per_page=100&page=1")

    assert [inm for _, inm in github.calls] == [None, None, None]
    assert store.rows == {}


def test_body_without_an_etag_or_over_the_cap_is_not_stored(github, clock) -> None:
    store = _MemoryStore()
    client = _client(store)
    github.etags[urlsplit(REPO).path] = ""
    client.get_json(REPO)
    assert store.rows == {}

    github.etags[urlsplit(REPO).path] = '"big"'
    github.payloads[urlsplit(REPO).path] = json.dumps({"pad": "x" * (_http.MAX_CACHEABLE_BODY_BYTES + 1)}).encode()
    client.get_json(REPO)
    assert store.rows == {}


# ---------------------------------------------------------------- A5: labels off the hourly wire
#
# Labels only. Milestones have a production reader (release readiness) that would see a
# renamed or closed milestone a day late, and they are rare enough that plain conditional
# revalidation already makes them nearly free.


def test_labels_under_max_age_are_served_without_any_request_while_milestones_revalidate(github, clock) -> None:
    store = _MemoryStore()
    client = _client(store, slow_metadata_max_age_seconds=DAY)
    client.get_json(LABELS_PAGE_1)
    client.get_json(MILESTONES)
    client.get_json(REPO)
    clock.advance(3600)
    before = list(github.calls)

    labels = client.get_json(LABELS_PAGE_1)
    milestones = client.get_json(MILESTONES)
    repo = client.get_json(REPO)

    assert labels == [{"name": "bug", "color": "ff0000"}]
    assert milestones == []
    assert repo["default_branch"] == "main"
    new_calls = github.calls[len(before) :]
    assert [url for url, _ in new_calls] == [MILESTONES, REPO]  # labels: no request at all
    assert [inm for _, inm in new_calls] == ['"milestones-1"', '"repo-1"']  # the rest always revalidates


@pytest.mark.parametrize(
    ("url", "slow"),
    [
        (f"{REPO}/labels?per_page=100&page=1", True),
        (f"{REPO}/labels", True),
        (f"{API}/repos/acme/labels", False),  # a repo named "labels": this is its repo root
        (f"{API}/repos/acme/labels?per_page=100&page=1", False),
        (f"{API}/repos/acme/labels/labels?per_page=100&page=1", True),  # ...and this is its labels list
        (f"{API}/repos/acme/milestones", False),
        (MILESTONES, False),  # milestones revalidate
        (f"{REPO}/releases?per_page=100&page=1", False),
        (f"{REPO}/branches?per_page=100&page=1", False),
        (f"{REPO}/issues?per_page=100&page=1&state=all", False),
        (f"{REPO}/issues/7/labels", False),  # not a repo list
        (f"{API}/user/labels", False),
    ],
)
def test_slow_metadata_is_exactly_the_labels_list_of_a_repo(url: str, slow: bool) -> None:
    assert _http.is_slow_metadata(url) is slow


def test_the_repo_root_of_a_repo_named_labels_revalidates_under_max_age(github, clock) -> None:
    root = f"{API}/repos/acme/labels"
    github.serve(root, {"default_branch": "main", "open_issues_count": 0}, '"root-1"')
    client = _client(_MemoryStore(), slow_metadata_max_age_seconds=DAY)
    client.get_json(root)
    clock.advance(60)

    github.serve(root, {"default_branch": "development", "open_issues_count": 3}, '"root-2"')
    data = client.get_json(root)

    assert data["default_branch"] == "development"  # not a day-stale copy
    assert [inm for _, inm in github.calls] == [None, '"root-1"']


def test_a_multipage_labels_list_is_never_served_from_the_cache(github, clock) -> None:
    # A list longer than one page cannot be served page by page at different ages: if page 1
    # is refreshed while page 2 is a day old, an entry deleted upstream shifts page 2's first
    # row onto page 1, and the two stitched pages duplicate that row and lose the last one.
    page_1, page_2 = f"{REPO}/labels?per_page=100&page=1", f"{REPO}/labels?per_page=100&page=2"
    github.serve(page_1, [{"name": f"label-{n}"} for n in range(100)], '"labels-p1"')
    github.serve(page_2, [{"name": "label-100"}], '"labels-p2"')
    client = _client(_MemoryStore(), slow_metadata_max_age_seconds=DAY)
    first = client.paginate(f"{REPO}/labels")
    clock.advance(60)  # every page is still young
    github.serve(page_1, [{"name": f"label-{n + 1}"} for n in range(100)], '"labels-p1b"')  # label-0 deleted
    github.serve(page_2, [], '"labels-p2b"')
    second = client.paginate(f"{REPO}/labels")

    assert len(first) == 101 and len(second) == 100
    assert len({label["name"] for label in second}) == 100  # no duplicate from a stale page 2
    # Both pages were revalidated together: each offered its stored ETag, neither was served
    # from the cache although both were young.
    assert [inm for _, inm in github.calls[2:]] == ['"labels-p1"', '"labels-p2"']
    summary = client.request_summary()
    assert (summary["cache_served_without_request"], summary["cache_hits"]) == (0, 0)


def test_labels_over_max_age_are_revalidated_and_refreshed(github, clock) -> None:
    store = _MemoryStore()
    client = _client(store, slow_metadata_max_age_seconds=DAY)
    client.get_json(LABELS_PAGE_1)
    clock.advance(DAY + 3600)
    github.serve(f"{REPO}/labels", [{"name": "bug", "color": "ff0000"}, {"name": "triage"}], '"labels-2"')

    labels = client.get_json(LABELS_PAGE_1)

    assert [label["name"] for label in labels] == ["bug", "triage"]
    assert github.calls[-1] == (LABELS_PAGE_1, '"labels-1"')
    assert store.rows[LABELS_PAGE_1].etag == '"labels-2"'
    assert store.rows[LABELS_PAGE_1].fetched_at == "2026-12-01T13:00:00+00:00"


def test_a_304_on_slow_metadata_refreshes_its_age(github, clock) -> None:
    store = _MemoryStore()
    client = _client(store, slow_metadata_max_age_seconds=DAY)
    client.get_json(LABELS_PAGE_1)
    clock.advance(DAY + 60)

    client.get_json(LABELS_PAGE_1)
    clock.advance(3600)
    before = len(github.calls)
    client.get_json(LABELS_PAGE_1)

    assert store.touches == 1
    assert len(github.calls) == before  # young again after the 304, so no request


def test_max_age_zero_always_revalidates_and_releases_are_never_max_aged(github, clock) -> None:
    store = _MemoryStore()
    client = _client(store)
    client.get_json(LABELS_PAGE_1)
    client.get_json(f"{REPO}/releases?per_page=100&page=1")
    clock.advance(60)

    client.get_json(LABELS_PAGE_1)  # max age 0: revalidate even one minute later
    client.get_json(f"{REPO}/releases?per_page=100&page=1")

    assert [inm for _, inm in github.calls[2:]] == ['"labels-1"', '"releases-1"']
    always = _client(store, slow_metadata_max_age_seconds=DAY)
    clock.advance(60)
    always.get_json(f"{REPO}/releases?per_page=100&page=1")
    assert github.calls[-1][1] == '"releases-1"'


def test_sync_repopulates_its_tables_from_replayed_bodies(tmp_path, monkeypatch, clock) -> None:
    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "rbos.config")
    db_path = tmp_path / "rebalance.db"
    with db_connection(db_path) as conn:
        run_migrations(conn)
    store = GithubHttpCache(db_path)
    github = _ScriptedGitHub()
    repo = "AcmeOrg/widgets"
    base = f"{API}/repos/{repo}"
    github.serve(base, {"default_branch": "main", "open_issues_count": 0, "has_issues": True}, '"repo-1"')
    github.serve(f"{base}/branches", [{"name": "main", "protected": False, "commit": {"sha": "abc"}}], '"branches-1"')
    github.serve(
        f"{base}/labels", [{"name": "bug", "color": "ff0000", "description": "", "default": False}], '"labels-1"'
    )
    github.serve(f"{base}/milestones", [{"number": 1, "title": "One", "state": "open"}], '"milestones-1"')
    github.serve(f"{base}/releases", [{"id": 9, "tag_name": "v1"}], '"releases-1"')
    github.serve(f"{base}/pulls", [], '"pulls-1"')
    github.serve(f"{base}/issues", [], '"issues-1"')
    run = dict(
        database_path=db_path,
        repo_full_name=repo,
        token="ghp_test",
        since_days=7,
        etag_cache=store,
        slow_metadata_max_age_seconds=DAY,
    )

    with patch("urllib.request.urlopen", github):
        first = sync_github_repo(**run)
        after_first = len(github.calls)
        second = sync_github_repo(**run)

    assert (second.branches_synced, second.labels_synced, second.milestones_synced, second.releases_synced) == (
        first.branches_synced,
        first.labels_synced,
        first.milestones_synced,
        first.releases_synced,
    )
    assert (second.branches_synced, second.labels_synced, second.milestones_synced, second.releases_synced) == (
        1,
        1,
        1,
        1,
    )
    later = github.calls[after_first:]
    # Labels came from the cache without a request; everything else was revalidated.
    assert not any("/labels" in url for url, _ in later)
    assert sorted(url.rsplit("/", 1)[-1].split("?")[0] for url, _ in later) == [
        "branches",
        "issues",
        "milestones",
        "pulls",
        "releases",
        "widgets",
    ]
    assert all(inm is not None for url, inm in later if "since=" not in url)
    assert all(inm is None for url, inm in later if "since=" in url)
    with db_connection(db_path) as conn:
        counts = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table} WHERE repo_full_name = ?", (repo,)).fetchone()[0]
            for table in ("github_branches", "github_labels", "github_milestones", "github_releases")
        }
    assert counts == {"github_branches": 1, "github_labels": 1, "github_milestones": 1, "github_releases": 1}


# ---------------------------------------------------------------- A2: the SQLite store


def test_sqlite_store_round_trip_touch_and_missing_table(tmp_path) -> None:
    db_path = tmp_path / "rebalance.db"
    missing = GithubHttpCache(db_path)
    assert missing.get(REPO) is None  # no table yet: degrade, do not raise
    missing.put(REPO, '"e"', "{}", "2026-11-30T12:00:00+00:00")

    with db_connection(db_path) as conn:
        run_migrations(conn)
    store = GithubHttpCache(db_path)
    store.put(REPO, '"repo-1"', '{"a": 1}', "2026-11-01T00:00:00+00:00")
    store.put(LABELS_PAGE_1, '"labels-1"', "[]", "2026-11-30T12:00:00+00:00")
    store.put(REPO, '"repo-2"', '{"a": 2}', "2026-11-02T00:00:00+00:00")  # same URL replaces

    assert store.get(REPO) == HttpCacheEntry('"repo-2"', '{"a": 2}', "2026-11-02T00:00:00+00:00")
    assert store.count() == 2

    store.touch(REPO, '"repo-2"', "2026-11-30T12:00:00+00:00")
    assert store.get(REPO).fetched_at == "2026-11-30T12:00:00+00:00"


def test_a_late_304_cannot_refresh_an_entry_it_did_not_validate(tmp_path) -> None:
    # The hourly refresh offers ETag A; the daily refresh replaces the row with B; the hourly
    # refresh's 304 for A arrives last. It must not make B look freshly confirmed.
    db_path = tmp_path / "rebalance.db"
    with db_connection(db_path) as conn:
        run_migrations(conn)
    store = GithubHttpCache(db_path)
    store.put(REPO, '"A"', '{"v": 1}', "2026-11-30T12:00:00+00:00")
    store.put(REPO, '"B"', '{"v": 2}', "2026-11-30T12:05:00+00:00")

    store.touch(REPO, '"A"', "2026-11-30T12:06:00+00:00")
    assert store.get(REPO) == HttpCacheEntry('"B"', '{"v": 2}', "2026-11-30T12:05:00+00:00")

    store.touch(REPO, '"B"', "2026-11-30T12:07:00+00:00")
    assert store.get(REPO).fetched_at == "2026-11-30T12:07:00+00:00"

    assert store.touch(REPO, '"gone"', "2026-11-30T12:08:00+00:00") is False  # nothing matched
    assert not hasattr(store, "prune_before")  # nothing deletes from the cache automatically


def test_migration_0011_fresh_and_from_0010(tmp_path: Path) -> None:
    new = {"github_http_cache"}
    fresh = tmp_path / "fresh.db"
    with db_connection(fresh, ensure_schema) as conn:
        assert run_migrations(conn) >= 11
        assert new <= _tables(conn)

    old = tmp_path / "old.db"
    original = migrate.discover_migrations
    with patch.object(migrate, "discover_migrations", lambda: [m for m in original() if m[0] <= 10]):
        with db_connection(old, ensure_schema) as conn:
            assert run_migrations(conn) == 10
            assert not (new & _tables(conn))
    with db_connection(old) as conn:
        version = run_migrations(conn)
        assert version >= 11 and new <= _tables(conn)
        rows = conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0]
        assert run_migrations(conn) == version  # second run is a no-op
        assert conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == rows


def _tables(conn) -> set[str]:
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


# ---------------------------------------------------------------- A6: what the job summary says


def test_summary_counts_conditional_requests_cache_hits_and_cache_serves(github, clock) -> None:
    client = _client(_MemoryStore(), slow_metadata_max_age_seconds=DAY)
    client.get_json(REPO)
    client.get_json(REPO)
    client.get_json(LABELS_PAGE_1)
    client.get_json(LABELS_PAGE_1)
    summary = client.request_summary()

    assert summary["conditional_requests"] == 1  # the repo root revalidated
    assert summary["not_modified_requests"] == 1
    assert summary["cache_hits"] == 1
    assert summary["cache_served_without_request"] == 1  # labels: young, never asked


def test_summary_used_delta_within_one_quota_window(github, clock) -> None:
    client = _client()
    client.get_json(REPO)
    client.get_json(f"{REPO}/labels")
    headers = client.request_summary()["rate_limit_headers"]

    # Two counted requests; the delta runs from the first response's header to the last,
    # so it is attempts minus one while this job is the only client.
    assert headers["used_delta_same_window"] == 1
    assert (headers["first"]["used"], headers["last"]["used"]) == ("101", "102")


def test_summary_used_delta_matches_attempts_when_replays_are_free(github, clock) -> None:
    store = _MemoryStore()
    client = _client(store)
    client.get_json(REPO)
    client.get_json(REPO)  # 304: offered, not counted by GitHub
    client.get_json(f"{REPO}/labels")
    summary = client.request_summary()

    assert (summary["attempts"], summary["conditional_requests"], summary["cache_hits"]) == (3, 1, 1)
    assert summary["rate_limit_headers"]["used_delta_same_window"] == 1  # two 200s, one free 304


def test_summary_used_delta_is_null_across_a_quota_window_reset(github, clock) -> None:
    client = _client()
    client.get_json(REPO)
    github.reset = "1900003600"
    client.get_json(f"{REPO}/labels")

    assert client.request_summary()["rate_limit_headers"]["used_delta_same_window"] is None


def test_a_client_can_opt_out_of_request_attribution(github, capsys) -> None:
    _http._JOB_ATTRIBUTION.clear()
    github.serve(f"{API}/rate_limit", {"resources": {"core": {"remaining": 5000}}}, '"quota"')
    quiet = GitHubClient("ghp_test", job_label="quota-log", run_id="quota-log-unattributed", record_requests=False)
    assert quiet.get_json("/rate_limit") == {"resources": {"core": {"remaining": 5000}}}

    quiet.emit_request_summary()
    _http._emit_job_summaries()
    captured = capsys.readouterr()

    # Not in the registry, so the exit hook cannot reach it, and it emits nothing on request.
    assert ("quota-log", "quota-log-unattributed") not in _http._JOB_ATTRIBUTION
    assert "github_http_job_summary" not in captured.err + captured.out


# ---------------------------------------------------------------- round 2: independent review findings


@pytest.mark.parametrize(
    ("url", "slow"),
    [
        (f"{API}/repos/acme/labels/?per_page=100&page=1", False),  # repo root, trailing slash
        (f"{API}/repos/acme/labels/labels/?per_page=100&page=1", True),  # its labels list
        (f"{REPO}/labels/?per_page=100&page=1", True),
    ],
)
def test_slow_metadata_with_a_trailing_slash(url: str, slow: bool) -> None:
    assert _http.is_slow_metadata(url) is slow


def test_cache_only_needs_a_known_page_size_and_a_list_body(github, clock) -> None:
    unpaged = f"{REPO}/labels"  # GitHub's default page size applies; the client cannot know it
    github.serve(unpaged, [{"name": f"label-{n}"} for n in range(100)], '"labels-u"')
    github.serve(REPO, {"default_branch": "main", "open_issues_count": 0}, '"repo-1"')
    client = _client(_MemoryStore(), slow_metadata_max_age_seconds=DAY)
    client.get_json(unpaged)
    client.get_json(REPO)
    clock.advance(60)
    before = len(github.calls)

    client.get_json(unpaged)
    assert [inm for _, inm in github.calls[before:]] == ['"labels-u"']  # not served without a request


def test_a_young_short_labels_page_with_a_known_size_is_still_served_without_a_request(github, clock) -> None:
    client = _client(_MemoryStore(), slow_metadata_max_age_seconds=DAY)
    client.get_json(LABELS_PAGE_1)
    clock.advance(60)
    before = len(github.calls)

    assert client.get_json(LABELS_PAGE_1) == [{"name": "bug", "color": "ff0000"}]
    assert len(github.calls) == before


def test_a_late_older_response_cannot_replace_a_newer_cache_row(github, clock) -> None:
    # The daily refresh asks for the labels; the hourly refresh asks a moment later and its
    # response, generated later on GitHub's side, lands first. The daily response arrives
    # last with older content. It must not replace the newer row, which would otherwise be
    # served from the cache for a day.
    url = LABELS_PAGE_1
    store = _MemoryStore()
    hourly = _client(store, slow_metadata_max_age_seconds=DAY)
    github.serve(url, [{"name": "new"}], '"labels-new"')
    github.headers_date = "Wed, 02 Dec 2026 06:45:05 GMT"
    hourly.get_json(url)
    assert store.rows[url].etag == '"labels-new"'

    github.serve(url, [{"name": "old"}], '"labels-old"')
    github.headers_date = "Wed, 02 Dec 2026 06:44:59 GMT"  # generated six seconds earlier
    daily = _client(store)  # revalidates rather than serving the young cache entry
    fresh = daily.get_json(url)  # offered the stored ETag; GitHub answered 200 with older content

    assert fresh == [{"name": "old"}]  # the caller is told what that response said
    assert store.rows[url].etag == '"labels-new"'  # but the cache keeps the newer observation
    clock.advance(60)
    assert hourly.get_json(url) == [{"name": "new"}]  # and the cache serves the newer one


def test_an_equal_or_unknown_server_date_lets_the_last_response_win(github, clock) -> None:
    github.headers_date = "Wed, 02 Dec 2026 06:45:05 GMT"
    client = _client(_MemoryStore())
    client.get_json(REPO)
    github.serve(REPO, {"default_branch": "development", "open_issues_count": 3}, '"repo-2"')
    client.get_json(REPO)  # the same Date: no evidence either way
    github.headers_date = None  # no Date header at all: no ordering evidence
    github.serve(REPO, {"default_branch": "main", "open_issues_count": 9}, '"repo-3"')
    client.get_json(REPO)

    assert store_etag(client) == '"repo-3"'


def store_etag(client: GitHubClient) -> str:
    store = client._etag_cache
    assert store is not None
    return store.rows[REPO].etag


def test_an_unsolicited_304_is_raised_never_replayed(github, clock) -> None:
    # GitHub answers 304 only to a request that offered a validator. If it ever did otherwise,
    # there is nothing to replay: the client must report it, not invent a body.
    def _unsolicited(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 304, "Not Modified", hdrs={"etag": '"x"'}, fp=None)

    with patch("urllib.request.urlopen", _unsolicited), pytest.raises(GitHubHTTPError) as excinfo:
        _client(_MemoryStore()).get_json(REPO)
    assert excinfo.value.status == 304


def test_the_counter_delta_is_refused_across_two_quota_resources(github, clock) -> None:
    client = _client()
    github.resource = "core"
    client.get_json(REPO)
    github.resource = "graphql"  # a response enforced on another window that shares the epoch
    client.get_json(f"{REPO}/labels")

    assert client.request_summary()["rate_limit_headers"]["used_delta_same_window"] is None


def test_the_counter_delta_is_reported_when_the_resource_is_the_same(github, clock) -> None:
    client = _client()
    client.get_json(REPO)
    client.get_json(f"{REPO}/labels")

    assert client.request_summary()["rate_limit_headers"]["used_delta_same_window"] == 1


def test_the_sqlite_store_keeps_the_later_generated_response(tmp_path: Path) -> None:
    db_path = tmp_path / "rebalance.db"
    with db_connection(db_path) as conn:
        run_migrations(conn)
    store = GithubHttpCache(db_path)
    url = LABELS_PAGE_1

    assert store.put(url, '"new"', '[{"name": "new"}]', "2026-12-02T06:45:06+00:00", observed_at=1_800_000_305) is True
    assert store.put(url, '"old"', '[{"name": "old"}]', "2026-12-02T06:45:09+00:00", observed_at=1_800_000_299) is False
    assert store.get(url) == HttpCacheEntry('"new"', '[{"name": "new"}]', "2026-12-02T06:45:06+00:00")

    assert (
        store.put(url, '"same"', '[{"name": "same"}]', "2026-12-02T06:45:10+00:00", observed_at=1_800_000_305) is True
    )
    assert store.put(url, '"undated"', '[{"name": "undated"}]', "2026-12-02T06:45:11+00:00") is True
    assert store.get(url).etag == '"undated"'


@pytest.mark.parametrize("per_page", ["101", "²", "1000000", "0", "-5"])
def test_cache_only_needs_a_page_size_github_will_honour_and_that_is_not_above_its_cap(github, clock, per_page) -> None:
    # GitHub returns at most 100 items a page. A request for more, or one it cannot parse,
    # tells the client nothing about whether the list is complete.
    url = f"{REPO}/labels?per_page={per_page}&page=1"
    github.serve(url, [{"name": f"label-{n}"} for n in range(100)], '"labels-p"')
    client = _client(_MemoryStore(), slow_metadata_max_age_seconds=DAY)
    client.get_json(url)
    clock.advance(60)
    before = len(github.calls)

    client.get_json(url)

    assert len(github.calls) == before + 1  # revalidated, not served from the cache


def test_the_summary_names_the_jobs_own_charged_requests_after_its_first_response(github, clock) -> None:
    client = _client(_MemoryStore())
    client.get_json(REPO)  # charged 200: the first sample
    client.get_json(REPO)  # free 304
    client.get_json(f"{REPO}/labels")  # charged 200

    headers = client.request_summary()["rate_limit_headers"]
    assert headers["own_charged_after_first_response"] == 1
    assert headers["used_delta_same_window"] == 1  # equal on a quiet token


def test_the_own_count_is_right_when_the_first_response_is_itself_a_free_304(github, clock) -> None:
    store = _MemoryStore()
    warm = _client(store)
    warm.get_json(REPO)
    client = _client(store)
    client.get_json(REPO)  # free 304: the first sample of this run
    client.get_json(f"{REPO}/labels")  # charged

    headers = client.request_summary()["rate_limit_headers"]
    assert (headers["own_charged_after_first_response"], headers["used_delta_same_window"]) == (1, 1)


def test_the_counter_delta_is_unavailable_when_a_resource_header_is_missing(github, clock) -> None:
    github.resource = None
    client = _client()
    client.get_json(REPO)
    client.get_json(f"{REPO}/labels")

    assert client.request_summary()["rate_limit_headers"]["used_delta_same_window"] is None


# ---------------------------------------------------------------- round 4: R4-B1 per-repo purge


def test_confirmed_repo_purge_removes_only_matching_http_cache_entries(tmp_path: Path) -> None:
    db_path = tmp_path / "rebalance.db"
    with db_connection(db_path, ensure_schema) as conn:
        run_migrations(conn)

    store = GithubHttpCache(db_path)
    ts = "2026-12-01T12:00:00+00:00"
    target_urls = [
        f"{API}/repos/Org/Foo",
        f"{API}/repos/org/foo/pulls?per_page=100&page=1&state=all",
        f"{API}/repos/ORG/FOO/releases?per_page=100&page=1",
    ]
    sibling_urls = [
        f"{API}/repos/org/foo-bar/pulls?per_page=100&page=1",
        f"{API}/repos/org/foo_bar/labels?per_page=100&page=1",
        "https://[bad/repos/org/foo/pulls",
    ]
    for url in target_urls + sibling_urls:
        store.put(url, '"e"', "[]", ts)

    preview = purge_github_repo_data(db_path, "org/foo", dry_run=True)
    assert preview.row_counts["github_http_cache"] == 3
    assert preview.total_rows == 3
    assert preview.deleted_rows == 0
    assert store.count() == 6

    result = purge_github_repo_data(db_path, "org/foo", dry_run=False)
    assert result.row_counts["github_http_cache"] == 3
    assert result.total_rows == 3
    assert result.deleted_rows == 3
    assert store.count() == 3
    for url in target_urls:
        assert store.get(url) is None
    for url in sibling_urls:
        assert store.get(url) is not None
