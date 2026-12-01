"""Conditional-request cache for the GitHub sync (GH-373).

One row per exact request URL: the ETag GitHub last returned, the body it came with, when
GitHub last confirmed it, and when GitHub generated it. Written only through :class:`GithubHttpCache`, which the orchestrator
hands to the shared HTTP client for the length of one refresh. A derived cache of this index:
safe to drop, and the next refresh refills it.

Nothing here deletes. The table is bounded by the set of repos ever watched (only six list
shapes per repo are ever stored), and the repository's rule for destructive operations has no
exception for cache housekeeping, so an entry for a repo that left the watched set simply stays.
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

    def put(self, url: str, etag: str, body: str, fetched_at: str, observed_at: float | None = None) -> bool:
        """Store or replace the cached response for *url*; return whether the row now holds it.

        With *observed_at* (when GitHub generated the response, from its ``Date`` header) an
        existing row generated later is left alone. The daily and the hourly refresh share
        this database and can answer out of turn, and a late older response must not become
        the copy that is served from the cache for a day.
        """
        with db_connection(self._database_path) as conn:
            if not table_exists(conn, HTTP_CACHE_TABLE):
                return False
            cursor = conn.execute(
                f"""
                INSERT INTO {HTTP_CACHE_TABLE} (url, etag, body, fetched_at, observed_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET
                    etag = excluded.etag,
                    body = excluded.body,
                    fetched_at = excluded.fetched_at,
                    observed_at = excluded.observed_at
                WHERE excluded.observed_at IS NULL
                   OR {HTTP_CACHE_TABLE}.observed_at IS NULL
                   OR excluded.observed_at >= {HTTP_CACHE_TABLE}.observed_at
                """,
                (url, etag, body, fetched_at, observed_at),
            )
            replaced = cursor.rowcount > 0
            conn.commit()
        return replaced

    def touch(self, url: str, etag: str, fetched_at: str) -> bool:
        """Record that GitHub reconfirmed *etag* for *url* at *fetched_at*; return whether it did.

        Keyed by the ETag as well as the URL. Two refreshes can share one database (the
        hourly and the daily job overlap at 06:45), and a 304 that arrives late for an ETag
        the other refresh has since replaced must not make the newer entry look freshly
        confirmed.
        """
        with db_connection(self._database_path) as conn:
            if not table_exists(conn, HTTP_CACHE_TABLE):
                return False
            matched = conn.execute(
                f"UPDATE {HTTP_CACHE_TABLE} SET fetched_at = ? WHERE url = ? AND etag = ?",
                (fetched_at, url, etag),
            ).rowcount
            conn.commit()
        return matched > 0

    def count(self) -> int:
        with db_connection(self._database_path) as conn:
            if not table_exists(conn, HTTP_CACHE_TABLE):
                return 0
            return int(conn.execute(f"SELECT COUNT(*) FROM {HTTP_CACHE_TABLE}").fetchone()[0])
