import json
import tempfile
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from email.utils import format_datetime

from rebalance.ingest import config, _http
from rebalance.ingest.db import db_connection, run_migrations
from rebalance.ingest.github_knowledge import sync_github_repo
from rebalance.lib import time_ops

folder = Path(__file__).resolve().parent
origin = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
repo = "Dummy/project"
labels = f"https://api.github.com/repos/{repo}/labels?per_page=100&page=1"

class Response:
    status = 200
    def __init__(self, data, etag, observed):
        self.body = json.dumps(data).encode()
        self.headers = {"etag": etag, "date": format_datetime(observed, usegmt=True)}
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def read(self):
        return self.body

with tempfile.TemporaryDirectory(dir=folder) as directory:
    root = Path(directory)
    db = root / "probe.db"
    with db_connection(db) as conn:
        run_migrations(conn)
    def read_labels():
        with db_connection(db) as conn:
            return conn.execute("SELECT name FROM github_labels ORDER BY name").fetchall()

    calls = []
    current_labels = [{"name": "original"}]
    current_etag = '"one"'
    clock = origin

    def transport(req, timeout=None):
        url = req.full_url
        sent = req.get_header("If-none-match")
        calls.append((url, sent))
        data, etag = (current_labels, current_etag) if url == labels else (
            ([], '"stable"') if "?" in url else ({"default_branch": "main"}, '"repo"')
        )
        if sent == etag:
            raise urllib.error.HTTPError(url, 304, "Not Modified", {"etag": etag}, None)
        return Response(data, etag, clock)

    common = {"database_path": db, "repo_full_name": repo, "token": "synthetic", "since_days": 7}
    with patch.object(config, "CONFIG_PATH", root / "config.json"), patch("urllib.request.urlopen", transport), patch.object(time_ops, "_current_time", lambda tz=None: clock.astimezone(tz or timezone.utc)):
        try:
            from rebalance.ingest.db.github_http_cache import GithubHttpCache
        except ImportError:
            sync_github_repo(**common)
            sync_github_repo(**common)
            print("BASE calls", len(calls), "validators", sum(etag is not None for _, etag in calls), "labels", [r[0] for r in read_labels()])
            raise SystemExit
        store = GithubHttpCache(db)
        sync_github_repo(**common, etag_cache=store, slow_metadata_max_age_seconds=86400)
        sync_github_repo(**common, etag_cache=store, slow_metadata_max_age_seconds=86400)
        print("HEAD warm calls", len(calls), "validators", sum(etag is not None for _, etag in calls), "labels", [r[0] for r in read_labels()])
        current_labels, current_etag = [{"name": "changed"}, {"name": "added"}], '"two"'
        sync_github_repo(**common, etag_cache=store, slow_metadata_max_age_seconds=86400)
        print("HEAD young labels after upstream add/change", [r[0] for r in read_labels()])
        sync_github_repo(**common)
        print("HEAD unconditional labels after upstream add/change", [r[0] for r in read_labels()])
        store.put(labels, current_etag, "{}", time_ops.now_iso(), clock.timestamp())
        sync_github_repo(**common, etag_cache=store, slow_metadata_max_age_seconds=86400)
        print("HEAD corrupted cached labels after 304", [r[0] for r in read_labels()], "wire", [e for u,e in calls[-7:] if u==labels])
        # Start with A; a B response is generated but stalls while a newer 304 confirms A.
        clock = origin + timedelta(hours=25)
        store.put(labels, '"A"', '[{"name":"A"}]', (origin - timedelta(days=1)).isoformat(), origin.timestamp())
        slow = _http.GitHubClient("synthetic", etag_cache=store, slow_metadata_max_age_seconds=86400, record_requests=False)
        def interleave(req, timeout=None):
            with patch("urllib.request.urlopen", lambda req, timeout=None: (_ for _ in ()).throw(
                urllib.error.HTTPError(labels, 304, "Not Modified", {"etag": '"A"', "date": format_datetime(clock, usegmt=True)}, None)
            )):
                assert slow.get_json(labels) == [{"name": "A"}]
            return Response([{"name": "B"}], '"B"', clock - timedelta(seconds=60))
        with patch("urllib.request.urlopen", interleave):
            slow.get_json(labels)
        print("HEAD delayed older 200 after newer 304", store.get(labels).etag)

    attr = _http._RequestAttribution("probe", "probe", emits=False)
    for used, resource, reset, status in [(100, "core", 1000, 200), (80, "search", 1200, 200), (101, "core", 1000, 200)]:
        attr.record_headers(status, 1, {"x-ratelimit-used": str(used), "x-ratelimit-resource": resource, "x-ratelimit-reset": str(reset)})
    snap = attr.snapshot()["rate_limit_headers"]
    print("HEAD mixed quota resources", snap["used_delta_same_window"], snap["own_charged_after_first_response"], snap["reset_epochs"])
