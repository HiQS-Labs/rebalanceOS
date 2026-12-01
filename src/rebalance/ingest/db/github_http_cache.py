"""Conditional-request cache for the GitHub sync (GH-373).

One row per exact request URL: the ETag GitHub last returned, the body it came with, and when
GitHub last confirmed it. Written only through :class:`GithubHttpCache`, which the orchestrator
hands to the shared HTTP client for the length of one refresh. A derived cache of this index:
safe to drop, and the next refresh refills it.
"""

from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

from rebalance.ingest.db.connection import db_connection, table_exists

HTTP_CACHE_TABLE = "github_http_cache"


class HttpCacheEntry(NamedTuple):
    """One cached response: the ETag to send back, the body to replay, and when it was confirmed."""

    etag: str
    body: str
    fetched_at: str


class GithubHttpCache:
    """SQLite-backed store for :class:`HttpCacheEntry`, one short-lived connection per call.

    A connection per call keeps the store free of lifecycle: the client never has to close
    it, and it never holds a transaction across a network request (GH-171's boundary).
    """

    def __init__(self, database_path: Path) -> None:
        self._database_path = Path(database_path)

    def get(self, url: str) -> HttpCacheEntry | None:
        """Return the cached response for *url*, or None when there is none (or no table yet)."""
        with db_connection(self._database_path) as conn:
            if not table_exists(conn, HTTP_CACHE_TABLE):
                return None
            row = conn.execute(
                f"SELECT etag, body, fetched_at FROM {HTTP_CACHE_TABLE} WHERE url = ?",
                (url,),
            ).fetchone()
        return HttpCacheEntry(row[0], row[1], row[2]) if row else None

    def put(self, url: str, etag: str, body: str, fetched_at: str) -> None:
        """Store or replace the cached response for *url*."""
        with db_connection(self._database_path) as conn:
            if not table_exists(conn, HTTP_CACHE_TABLE):
                return
            conn.execute(
                f"INSERT OR REPLACE INTO {HTTP_CACHE_TABLE} (url, etag, body, fetched_at) VALUES (?, ?, ?, ?)",
                (url, etag, body, fetched_at),
            )
            conn.commit()

    def touch(self, url: str, fetched_at: str) -> None:
        """Record that GitHub reconfirmed *url*'s body at *fetched_at* (a 304)."""
        with db_connection(self._database_path) as conn:
            if not table_exists(conn, HTTP_CACHE_TABLE):
                return
            conn.execute(
                f"UPDATE {HTTP_CACHE_TABLE} SET fetched_at = ? WHERE url = ?",
                (fetched_at, url),
            )
            conn.commit()

    def prune_before(self, fetched_at: str) -> int:
        """Delete entries last confirmed before *fetched_at*; return how many went."""
        with db_connection(self._database_path) as conn:
            if not table_exists(conn, HTTP_CACHE_TABLE):
                return 0
            deleted = conn.execute(
                f"DELETE FROM {HTTP_CACHE_TABLE} WHERE fetched_at < ?",
                (fetched_at,),
            ).rowcount
            conn.commit()
        return max(deleted, 0)

    def count(self) -> int:
        with db_connection(self._database_path) as conn:
            if not table_exists(conn, HTTP_CACHE_TABLE):
                return 0
            return int(conn.execute(f"SELECT COUNT(*) FROM {HTTP_CACHE_TABLE}").fetchone()[0])
