-- 0011: conditional-request cache for the GitHub sync (GH-373; completes #62).
--
-- github_http_cache holds, per exact request URL, the ETag GitHub last returned with a
-- response, the body it came with, when GitHub last confirmed that body, and when GitHub
-- generated it (observed_at, from the response's Date header). The shared HTTP client sends
-- the ETag as If-None-Match on the next sync; GitHub answers 304 when nothing changed, which
-- costs no quota, and the client replays the stored body so every caller sees what it always
-- saw. Only the repo root and its branches/labels/milestones/releases/pulls/issues list URLs
-- are ever stored (time-varying `since=` URLs and per-item paths are not), so the table is
-- bounded by the set of repos ever watched. It is a derived cache of this index, written only
-- by ingest/_http.py through db/github_http_cache.py, and safe to clear via
-- `DELETE FROM github_http_cache` (do not `DROP TABLE`, because the migration stamp stays in
-- place); the next sync refills it.
--
-- fetched_at is when GitHub last confirmed the body (a 200 or a 304), by the local clock.
-- observed_at orders overlapping responses for one URL by GitHub's own clock: the daily and
-- hourly refreshes share the database, and a late older response must not replace a newer one.
-- Additive + idempotent (IF NOT EXISTS). No BEGIN/COMMIT (the runner owns the transaction;
-- see README.md).

CREATE TABLE IF NOT EXISTS github_http_cache (
    url         TEXT PRIMARY KEY,
    etag        TEXT NOT NULL,
    body        TEXT NOT NULL,
    fetched_at  TEXT NOT NULL,
    observed_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_github_http_cache_fetched_at
    ON github_http_cache (fetched_at);
