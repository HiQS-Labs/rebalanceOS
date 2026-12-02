"""
GitHub artifact sync, local document corpus construction, and semantic query.

This is the Phase 1 local-first GitHub knowledge layer:
- sync structured artifacts into SQLite
- build a local GitHub document corpus from issues, PRs, comments, reviews, and commits
- embed that corpus with the same local embedding runtime used for vault notes
- query it semantically without re-scanning GitHub live at answer time
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable
import re

from rebalance.lib import time_ops
from rebalance.ingest.config import get_github_ignored_repos, normalize_github_repo_name
from rebalance.ingest.db import db_connection, ensure_github_schema, ensure_semantic_schema
from rebalance.ingest.db import github as gh
from rebalance.ingest.db import github_http_cache as gh_http_cache
from rebalance.ingest.db import semantic as sem
from rebalance.ingest._http import GITHUB_API, GitHubClient, HttpCacheStore
from rebalance.ingest._job_guard import guarded_embedding
from rebalance.ingest.embedder import (
    DEFAULT_MODEL as DEFAULT_EMBED_MODEL,
    EMBEDDING_DIM,
    _embed_batch,
    _load_model,
    _vec_to_bytes,
)
from rebalance.ingest.semantic_index import sync_github_documents
from rebalance.lib.json_ops import _json_dumps

DEFAULT_SYNC_DAYS = 90
MIN_EMBED_CHARS = 40
# GH-171: release the single SQLite writer periodically during a long persist
# loop instead of holding one write transaction for the whole sync. Mirrors
# the batch size GH-169's commit-history backfill already established
# (see github_commit_backfill.py's _COMMIT_BATCH).
_COMMIT_BATCH = 100
_CLOSES_RE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)\b", re.IGNORECASE)
_ISSUE_REF_RE = re.compile(r"(?<![/\w])#(\d+)\b")

JsonFetcher = Callable[[str], Any]
EmbedTexts = Callable[[list[str], str], list[list[float]]]


@dataclass
class GitHubKnowledgeSyncResult:
    repo_full_name: str
    branches_synced: int
    issues_synced: int
    prs_synced: int
    comments_synced: int
    commits_synced: int
    checks_synced: int
    docs_built: int
    milestones_synced: int
    labels_synced: int
    releases_synced: int
    elapsed_seconds: float


@dataclass
class GitHubEmbedResult:
    total_docs: int
    embedded_docs: int
    skipped_unchanged: int
    model_name: str
    embedding_dim: int
    elapsed_seconds: float
    deferred_battery: bool = False


@dataclass
class GitHubRepoPurgeResult:
    repo_full_name: str
    dry_run: bool
    row_counts: dict[str, int]
    total_rows: int
    deleted_rows: int


def _cutoff_iso(since_days: int) -> str:
    cutoff = time_ops.now_utc() - timedelta(days=since_days)
    return cutoff.strftime("%Y-%m-%dT%H:%M:%SZ")


def _content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _review_decision(reviews: list[dict[str, Any]]) -> str:
    meaningful = [
        (review.get("submitted_at") or "", review.get("state") or "")
        for review in reviews
        if (review.get("state") or "") in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}
    ]
    if not meaningful:
        return "REVIEW_REQUIRED"
    meaningful.sort(key=lambda item: item[0])
    last_state = meaningful[-1][1]
    return "REVIEW_REQUIRED" if last_state == "DISMISSED" else last_state


def _check_rollup(check_runs: list[dict[str, Any]]) -> str:
    if not check_runs:
        return ""
    if any((run.get("status") or "") != "completed" for run in check_runs):
        return "pending"
    conclusions = [(run.get("conclusion") or "").lower() for run in check_runs]
    if any(
        conclusion in {"failure", "timed_out", "cancelled", "startup_failure", "action_required", "stale"}
        for conclusion in conclusions
    ):
        return "failing"
    if all(conclusion in {"success", "neutral", "skipped"} for conclusion in conclusions):
        return "success"
    return "mixed"


def _parse_links(text: str) -> list[tuple[str, int]]:
    if not text:
        return []
    closing = {(kind, int(num)) for num in _CLOSES_RE.findall(text) for kind in ["closes"]}
    mentions = {("mentions", int(num)) for num in _ISSUE_REF_RE.findall(text) if ("closes", int(num)) not in closing}
    return sorted(closing | mentions, key=lambda item: (item[0], item[1]))


def _item_doc_text(item: dict[str, Any]) -> str:
    lines = [f"{item['item_type']} #{item['number']}: {item['title']}"]
    if item.get("milestone_title"):
        lines.append(f"Milestone: {item['milestone_title']}")
    labels = json.loads(item.get("labels_json") or "[]")
    if labels:
        lines.append(f"Labels: {', '.join(labels)}")
    if item.get("state"):
        lines.append(f"State: {item['state']}")
    if item.get("review_decision"):
        lines.append(f"Review: {item['review_decision']}")
    if item.get("check_status"):
        lines.append(f"Checks: {item['check_status']}")
    if item.get("body"):
        lines.extend(["", item["body"]])
    return "\n".join(lines).strip()


def _comment_doc_text(item_type: str, item_number: int, comment_type: str, body: str, *, review_state: str = "") -> str:
    prefix = f"{comment_type.replace('_', ' ')} on {item_type} #{item_number}"
    if review_state:
        prefix += f" ({review_state})"
    return f"{prefix}\n\n{body}".strip()


def _commit_doc_text(item_type: str, item_number: int, sha: str, message: str) -> str:
    first_line = (message or "").splitlines()[0].strip()
    return f"Commit {sha[:7]} on {item_type} #{item_number}\n\n{first_line}".strip()


def _insert_document(
    conn: Any,
    *,
    repo_full_name: str,
    source_type: str,
    source_number: int,
    doc_type: str,
    source_key: str,
    title: str,
    body: str,
    updated_at: str,
    fetched_at: str,
) -> int:
    return gh.insert_github_document(
        conn,
        repo_full_name=repo_full_name,
        source_type=source_type,
        source_number=source_number,
        doc_type=doc_type,
        source_key=source_key,
        title=title,
        body=body,
        content_hash=_content_hash(body),
        updated_at=updated_at,
        fetched_at=fetched_at,
    )


def _build_item_record(
    repo_full_name: str,
    item_type: str,
    item: dict[str, Any],
    *,
    fetched_at: str,
    reviews: list[dict[str, Any]] | None = None,
    check_runs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the shared ``github_items`` record for an issue or pull request."""
    is_pull_request = item_type == "pull_request"
    milestone = item.get("milestone") or {}
    reviews = reviews or []
    check_runs = check_runs or []
    return {
        "repo_full_name": repo_full_name,
        "item_type": item_type,
        "number": int(item["number"]),
        "node_id": item.get("node_id", ""),
        "github_id": item.get("id"),
        "title": item.get("title", ""),
        "body": item.get("body", "") or "",
        "state": item.get("state", ""),
        "state_reason": item.get("state_reason", "") if not is_pull_request else "",
        "author_login": (item.get("user") or {}).get("login", ""),
        "assignees_json": _json_dumps([assignee.get("login", "") for assignee in item.get("assignees") or []]),
        "labels_json": _json_dumps([label.get("name", "") for label in item.get("labels") or []]),
        "milestone_number": milestone.get("number"),
        "milestone_title": milestone.get("title", ""),
        "is_draft": 1 if is_pull_request and item.get("draft") else 0,
        "is_merged": 1 if is_pull_request and item.get("merged_at") else 0,
        "base_ref": (item.get("base") or {}).get("ref", "") if is_pull_request else "",
        "head_ref": (item.get("head") or {}).get("ref", "") if is_pull_request else "",
        "head_sha": (item.get("head") or {}).get("sha", "") if is_pull_request else "",
        "mergeable_state": item.get("mergeable_state", "") if is_pull_request else "",
        "review_decision": _review_decision(reviews) if is_pull_request else "",
        "check_status": _check_rollup(check_runs) if is_pull_request else "",
        "requested_reviewers_json": _json_dumps(
            [reviewer.get("login", "") for reviewer in item.get("requested_reviewers") or []]
        )
        if is_pull_request
        else "[]",
        "comments_count": item.get("comments") or 0,
        "review_comments_count": item.get("review_comments") or 0 if is_pull_request else 0,
        "commits_count": item.get("commits") or 0 if is_pull_request else 0,
        "additions": item.get("additions") or 0 if is_pull_request else 0,
        "deletions": item.get("deletions") or 0 if is_pull_request else 0,
        "changed_files": item.get("changed_files") or 0 if is_pull_request else 0,
        "html_url": item.get("html_url", ""),
        "created_at": item.get("created_at"),
        "updated_at": item.get("updated_at"),
        "closed_at": item.get("closed_at"),
        "merged_at": item.get("merged_at") if is_pull_request else None,
        "fetched_at": fetched_at,
    }


def _upsert_item_record(conn: Any, item_record: dict[str, Any]) -> None:
    """Clear an item's derived rows, then store its current GitHub item record."""
    gh.delete_item_children(
        conn,
        item_record["repo_full_name"],
        item_record["item_type"],
        item_record["number"],
    )
    gh.upsert_item(conn, item_record)


def _upsert_item_links(conn: Any, item_record: dict[str, Any]) -> None:
    """Store issue references found in an issue or pull request's text."""
    combined_text = "\n".join(filter(None, [item_record["title"], item_record["body"]]))
    for link_kind, issue_number in _parse_links(combined_text):
        gh.upsert_link(
            conn,
            (
                item_record["repo_full_name"],
                item_record["item_type"],
                item_record["number"],
                "issue",
                issue_number,
                link_kind,
            ),
        )


def _persist_issue_comments(
    conn: Any,
    *,
    repo_full_name: str,
    item_type: str,
    item_number: int,
    title: str,
    comments: list[dict[str, Any]],
    fetched_at: str,
) -> tuple[int, int]:
    """Upsert issue-style comments and their non-empty document records."""
    comments_synced = docs_built = 0
    for comment in comments:
        body = comment.get("body", "") or ""
        gh.upsert_comment(
            conn,
            (
                repo_full_name,
                item_type,
                item_number,
                "issue_comment",
                comment.get("id"),
                (comment.get("user") or {}).get("login", ""),
                comment.get("author_association", ""),
                body,
                "",
                None,
                comment.get("html_url", ""),
                comment.get("created_at"),
                comment.get("updated_at"),
                fetched_at,
            ),
        )
        comments_synced += 1
        if body.strip():
            _insert_document(
                conn,
                repo_full_name=repo_full_name,
                source_type=item_type,
                source_number=item_number,
                doc_type="issue_comment",
                source_key=f"{repo_full_name}:{item_type}:{item_number}:issue_comment:{comment.get('id')}",
                title=title,
                body=_comment_doc_text(item_type, item_number, "issue_comment", body),
                updated_at=comment.get("updated_at") or fetched_at,
                fetched_at=fetched_at,
            )
            docs_built += 1
    return comments_synced, docs_built


def purge_github_repo_data(
    database_path: Path,
    repo_full_name: str,
    *,
    dry_run: bool = False,
) -> GitHubRepoPurgeResult:
    """Delete one repo's GitHub ingest footprint and related semantic rows."""
    normalized_repo = normalize_github_repo_name(repo_full_name)
    table_names = [
        "github_activity",
        "github_branches",
        "github_labels",
        "github_milestones",
        "github_releases",
        "github_items",
        "github_comments",
        "github_commits",
        "github_check_runs",
        "github_links",
        "github_documents",
        "github_repo_meta",
    ]

    with db_connection(database_path) as conn:
        ensure_github_schema(conn)
        ensure_semantic_schema(conn)

        row_counts: dict[str, int] = {
            table_name: gh.count_repo_rows(conn, table_name, normalized_repo) for table_name in table_names
        }
        row_counts["github_http_cache"] = gh_http_cache.count_repo_entries(conn, normalized_repo)

        github_doc_ids = gh.github_document_ids(conn, normalized_repo)
        row_counts["github_embeddings"] = gh.count_ids_in(conn, "github_embeddings", "doc_id", github_doc_ids)

        semantic_doc_ids = gh.semantic_doc_ids_for_github_repo(conn, normalized_repo)
        row_counts["semantic_documents"] = len(semantic_doc_ids)
        row_counts["semantic_embeddings"] = gh.count_ids_in(conn, "semantic_embeddings", "rowid", semantic_doc_ids)

        total_rows = sum(row_counts.values())
        if dry_run:
            return GitHubRepoPurgeResult(
                repo_full_name=normalized_repo,
                dry_run=True,
                row_counts=row_counts,
                total_rows=total_rows,
                deleted_rows=0,
            )

        if semantic_doc_ids:
            sem.delete_semantic_documents(conn, semantic_doc_ids)
        if github_doc_ids:
            gh.delete_github_embeddings_for_docs(conn, github_doc_ids)
        for table_name in table_names:
            gh.delete_repo_rows(conn, table_name, normalized_repo)
        gh_http_cache.delete_repo_entries(conn, normalized_repo)
        conn.commit()

    return GitHubRepoPurgeResult(
        repo_full_name=normalized_repo,
        dry_run=False,
        row_counts=row_counts,
        total_rows=total_rows,
        deleted_rows=total_rows,
    )


def sync_github_artifacts(
    database_path: Path,
    repos: list[str],
    *,
    token: str,
    since_days: int = DEFAULT_SYNC_DAYS,
    on_repo_start: Callable[[str], None] | None = None,
    on_repo_result: Callable[[str, GitHubKnowledgeSyncResult], None] | None = None,
) -> None:
    """Source-owned entry point for the GitHub artifact sync across repos.

    Streaming + fail-fast: ``on_repo_start`` fires before each repo's sync and
    ``on_repo_result`` after, so the caller controls per-repo progress output;
    exceptions propagate (no per-repo swallowing — the loop aborts on first
    failure, preserving today's behavior). CLI `github-sync-artifacts` uses this
    so it no longer imports the leaf sync_github_repo
    (COLLECTOR-PATH-AND-PORTABILITY-AUDIT Phase 2).
    """
    for repo in repos:
        if on_repo_start is not None:
            on_repo_start(repo)
        result = sync_github_repo(
            database_path=database_path,
            repo_full_name=repo,
            token=token,
            since_days=since_days,
        )
        if on_repo_result is not None:
            on_repo_result(repo, result)


def sync_github_repo(
    database_path: Path,
    repo_full_name: str,
    token: str,
    *,
    since_days: int = DEFAULT_SYNC_DAYS,
    api_get_json: JsonFetcher | None = None,
    etag_cache: HttpCacheStore | None = None,
    slow_metadata_max_age_seconds: float = 0.0,
) -> GitHubKnowledgeSyncResult:
    """Sync one repo's metadata, branches, labels, milestones, releases and recent items.

    ``etag_cache`` turns the per-repo list calls into conditional requests (GH-373):
    unchanged lists come back as a free 304 whose stored body is replayed, so what
    this function stores is the same with or without a cache. ``slow_metadata_max_age_seconds``
    additionally serves a young single-page labels list with no request at all.
    """
    normalized_repo = normalize_github_repo_name(repo_full_name)
    if normalized_repo in set(get_github_ignored_repos()):
        raise ValueError(f"GitHub repo is ignored: {normalized_repo}")

    start = time.monotonic()
    fetched_at = time_ops.now_iso()
    cutoff = _cutoff_iso(since_days)
    client = GitHubClient(
        token,
        etag_cache=etag_cache,
        slow_metadata_max_age_seconds=slow_metadata_max_age_seconds,
    )
    api_get = api_get_json or client.get_json
    repo_base = f"{GITHUB_API}/repos/{repo_full_name}"
    repo_meta = api_get(repo_base)

    branches = client.paginate(f"{repo_base}/branches", fetch_json=api_get_json)
    labels = client.paginate(f"{repo_base}/labels", fetch_json=api_get_json)
    milestones = client.paginate(
        f"{repo_base}/milestones",
        fetch_json=api_get_json,
        state="all",
        sort="due_on",
        direction="asc",
    )
    releases = client.paginate(f"{repo_base}/releases", fetch_json=api_get_json)
    issues = [
        row
        for row in client.paginate(
            f"{repo_base}/issues",
            fetch_json=api_get_json,
            state="all",
            sort="updated",
            direction="desc",
            since=cutoff,
        )
        if "pull_request" not in row
    ]
    pull_summaries = client.paginate(
        f"{repo_base}/pulls",
        fetch_json=api_get_json,
        stop_updated_before=cutoff,
        state="all",
        sort="updated",
        direction="desc",
    )

    # The list endpoints carry each item's authoritative ``updated_at``. Read
    # the local values in one bounded query before entering the expensive
    # per-item fan-out: an equal, non-empty timestamp means the stored item and
    # all of its children are already current. This read-only connection closes
    # before any network request below, preserving GH-171's lock boundary.
    with db_connection(database_path, ensure_github_schema) as conn:
        stored_item_updated_ats = {
            (str(row["item_type"]), int(row["number"])): row["updated_at"]
            for row in conn.execute(
                "SELECT item_type, number, updated_at FROM github_items WHERE repo_full_name = ?",  # READ-LAYER-OK: GH-148 slice 1 — bounded per-repo checkpoint read inside the collector, not a report surface; fold into db/queries.py under GH-150
                (repo_full_name,),
            )
        }

    # --- Fetch phase (GH-171) ---
    # Pull each changed issue's and PR's payload (comments, reviews, review
    # comments, commits, check-runs) from the GitHub API here, before any
    # write transaction opens. Previously all of this fetching happened
    # *inside* the `with db_connection(...)` block below, so the write
    # transaction spanned the full network walk — worst case ~49 minutes per
    # GH-146 — holding the single SQLite writer for the entire run and giving
    # every other writer a bare "database is locked". The transaction boundary
    # remains unchanged; equal list timestamps skip the fan-out above it.
    issue_payloads: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for issue in issues:
        item_number = int(issue["number"])
        listed_updated_at = issue.get("updated_at")
        if listed_updated_at and stored_item_updated_ats.get(("issue", item_number)) == listed_updated_at:
            continue
        issue_comments = client.paginate(f"{repo_base}/issues/{item_number}/comments", fetch_json=api_get_json)
        issue_payloads.append((issue, issue_comments))

    pr_payloads: list[
        tuple[
            dict[str, Any],
            list[dict[str, Any]],
            list[dict[str, Any]],
            list[dict[str, Any]],
            list[dict[str, Any]],
            list[dict[str, Any]],
        ]
    ] = []
    for pull_summary in pull_summaries:
        item_number = int(pull_summary["number"])
        listed_updated_at = pull_summary.get("updated_at")
        if listed_updated_at and stored_item_updated_ats.get(("pull_request", item_number)) == listed_updated_at:
            continue
        pr = api_get(f"{repo_base}/pulls/{item_number}")
        if not isinstance(pr, dict):
            continue

        pr_issue_comments = client.paginate(f"{repo_base}/issues/{item_number}/comments", fetch_json=api_get_json)
        pr_reviews = client.paginate(f"{repo_base}/pulls/{item_number}/reviews", fetch_json=api_get_json)
        pr_review_comments = client.paginate(f"{repo_base}/pulls/{item_number}/comments", fetch_json=api_get_json)
        pr_commits = client.paginate(f"{repo_base}/pulls/{item_number}/commits", fetch_json=api_get_json)
        check_runs_resp = api_get(
            client.build_url(f"{repo_base}/commits/{(pr.get('head') or {}).get('sha', '')}/check-runs", per_page=100)
        )
        pr_check_runs = check_runs_resp.get("check_runs", []) if isinstance(check_runs_resp, dict) else []
        pr_payloads.append((pr, pr_issue_comments, pr_reviews, pr_review_comments, pr_commits, pr_check_runs))

    comments_synced = 0
    commits_synced = 0
    checks_synced = 0
    docs_built = 0
    persisted_records = 0

    # --- Persist phase (GH-171) ---
    # Everything below is a local DB write against already-fetched data. The
    # write transaction is batch-committed every _COMMIT_BATCH records
    # (mirrors GH-169's commit-history backfill pattern in
    # github_commit_backfill.py) so a long sync releases the SQLite writer
    # periodically instead of holding it for the whole run.
    with db_connection(database_path, ensure_github_schema) as conn:
        gh.delete_repo_table(conn, "github_branches", repo_full_name)
        gh.delete_repo_table(conn, "github_labels", repo_full_name)
        gh.delete_repo_table(conn, "github_milestones", repo_full_name)
        gh.delete_repo_table(conn, "github_releases", repo_full_name)

        gh.upsert_repo_meta(
            conn,
            (
                repo_full_name,
                repo_meta.get("default_branch", "") if isinstance(repo_meta, dict) else "",
                repo_meta.get("pushed_at") if isinstance(repo_meta, dict) else None,
                repo_meta.get("updated_at") if isinstance(repo_meta, dict) else None,
                repo_meta.get("open_issues_count") or 0 if isinstance(repo_meta, dict) else 0,
                1 if isinstance(repo_meta, dict) and repo_meta.get("has_issues") else 0,
                1 if isinstance(repo_meta, dict) and repo_meta.get("has_projects") else 0,
                fetched_at,
            ),
        )

        default_branch = repo_meta.get("default_branch", "") if isinstance(repo_meta, dict) else ""
        for branch in branches:
            gh.upsert_branch(
                conn,
                (
                    repo_full_name,
                    branch.get("name", ""),
                    ((branch.get("commit") or {}).get("sha") or ""),
                    1 if branch.get("protected") else 0,
                    1 if branch.get("name", "") == default_branch else 0,
                    fetched_at,
                ),
            )

        for label in labels:
            gh.upsert_label(
                conn,
                (
                    repo_full_name,
                    label.get("name", ""),
                    label.get("color", ""),
                    label.get("description", ""),
                    1 if label.get("default") else 0,
                ),
            )

        for milestone in milestones:
            gh.upsert_milestone(
                conn,
                (
                    repo_full_name,
                    milestone.get("number"),
                    milestone.get("title", ""),
                    milestone.get("description", ""),
                    milestone.get("state", ""),
                    milestone.get("open_issues") or 0,
                    milestone.get("closed_issues") or 0,
                    milestone.get("due_on"),
                    milestone.get("created_at"),
                    milestone.get("updated_at"),
                    milestone.get("closed_at"),
                    milestone.get("html_url", ""),
                ),
            )

        for release in releases:
            gh.upsert_release(
                conn,
                (
                    repo_full_name,
                    release.get("id"),
                    release.get("tag_name", ""),
                    release.get("name", ""),
                    release.get("target_commitish", ""),
                    1 if release.get("draft") else 0,
                    1 if release.get("prerelease") else 0,
                    release.get("body", "") or "",
                    release.get("created_at"),
                    release.get("published_at"),
                    release.get("html_url", ""),
                ),
            )

        for issue, issue_comments in issue_payloads:
            item_type = "issue"
            item_number = int(issue["number"])
            item_record = _build_item_record(repo_full_name, item_type, issue, fetched_at=fetched_at)
            _upsert_item_record(conn, item_record)
            _upsert_item_links(conn, item_record)
            comment_count, comment_docs = _persist_issue_comments(
                conn,
                repo_full_name=repo_full_name,
                item_type=item_type,
                item_number=item_number,
                title=item_record["title"],
                comments=issue_comments,
                fetched_at=fetched_at,
            )
            comments_synced += comment_count
            docs_built += comment_docs

            if item_record["body"].strip():
                _insert_document(
                    conn,
                    repo_full_name=repo_full_name,
                    source_type=item_type,
                    source_number=item_number,
                    doc_type="item_body",
                    source_key=f"{repo_full_name}:{item_type}:{item_number}:item",
                    title=item_record["title"],
                    body=_item_doc_text(item_record),
                    updated_at=item_record["updated_at"] or fetched_at,
                    fetched_at=fetched_at,
                )
                docs_built += 1

            # GH-171: release the writer periodically instead of holding one
            # transaction across the entire issue+PR persist loop.
            persisted_records += 1
            if persisted_records % _COMMIT_BATCH == 0:
                conn.commit()

        for pr, issue_comments, reviews, review_comments, commits, check_runs in pr_payloads:
            item_type = "pull_request"
            item_number = int(pr["number"])
            item_record = _build_item_record(
                repo_full_name,
                item_type,
                pr,
                fetched_at=fetched_at,
                reviews=reviews,
                check_runs=check_runs,
            )
            _upsert_item_record(conn, item_record)
            _upsert_item_links(conn, item_record)

            comment_count, comment_docs = _persist_issue_comments(
                conn,
                repo_full_name=repo_full_name,
                item_type=item_type,
                item_number=item_number,
                title=item_record["title"],
                comments=issue_comments,
                fetched_at=fetched_at,
            )
            comments_synced += comment_count
            docs_built += comment_docs

            for review in reviews:
                body = review.get("body", "") or ""
                gh.upsert_comment(
                    conn,
                    (
                        repo_full_name,
                        item_type,
                        item_number,
                        "review",
                        review.get("id"),
                        (review.get("user") or {}).get("login", ""),
                        review.get("author_association", ""),
                        body,
                        review.get("state", ""),
                        None,
                        review.get("html_url", ""),
                        review.get("submitted_at"),
                        review.get("submitted_at"),
                        fetched_at,
                    ),
                )
                comments_synced += 1
                if body.strip():
                    _insert_document(
                        conn,
                        repo_full_name=repo_full_name,
                        source_type=item_type,
                        source_number=item_number,
                        doc_type="review",
                        source_key=f"{repo_full_name}:{item_type}:{item_number}:review:{review.get('id')}",
                        title=item_record["title"],
                        body=_comment_doc_text(
                            item_type,
                            item_number,
                            "review",
                            body,
                            review_state=review.get("state", ""),
                        ),
                        updated_at=review.get("submitted_at") or fetched_at,
                        fetched_at=fetched_at,
                    )
                    docs_built += 1

            for comment in review_comments:
                body = comment.get("body", "") or ""
                gh.upsert_comment(
                    conn,
                    (
                        repo_full_name,
                        item_type,
                        item_number,
                        "review_comment",
                        comment.get("id"),
                        (comment.get("user") or {}).get("login", ""),
                        comment.get("author_association", ""),
                        body,
                        "",
                        comment.get("in_reply_to_id"),
                        comment.get("html_url", ""),
                        comment.get("created_at"),
                        comment.get("updated_at"),
                        fetched_at,
                    ),
                )
                comments_synced += 1
                if body.strip():
                    _insert_document(
                        conn,
                        repo_full_name=repo_full_name,
                        source_type=item_type,
                        source_number=item_number,
                        doc_type="review_comment",
                        source_key=f"{repo_full_name}:{item_type}:{item_number}:review_comment:{comment.get('id')}",
                        title=item_record["title"],
                        body=_comment_doc_text(item_type, item_number, "review_comment", body),
                        updated_at=comment.get("updated_at") or fetched_at,
                        fetched_at=fetched_at,
                    )
                    docs_built += 1

            for commit in commits:
                sha = commit.get("sha", "")
                message = ((commit.get("commit") or {}).get("message") or "").strip()
                gh.upsert_commit(
                    conn,
                    (
                        repo_full_name,
                        item_type,
                        item_number,
                        sha,
                        ((commit.get("author") or {}).get("login") or ""),
                        message,
                        ((commit.get("commit") or {}).get("author") or {}).get("date"),
                        commit.get("html_url", ""),
                        fetched_at,
                    ),
                )
                commits_synced += 1
                if message:
                    _insert_document(
                        conn,
                        repo_full_name=repo_full_name,
                        source_type=item_type,
                        source_number=item_number,
                        doc_type="commit_message",
                        source_key=f"{repo_full_name}:{item_type}:{item_number}:commit:{sha}",
                        title=item_record["title"],
                        body=_commit_doc_text(item_type, item_number, sha, message),
                        updated_at=((commit.get("commit") or {}).get("author") or {}).get("date") or fetched_at,
                        fetched_at=fetched_at,
                    )
                    docs_built += 1

            for run in check_runs:
                gh.upsert_check_run(
                    conn,
                    (
                        repo_full_name,
                        item_type,
                        item_number,
                        item_record["head_sha"],
                        run.get("name", ""),
                        run.get("status", ""),
                        run.get("conclusion", ""),
                        run.get("details_url", "") or run.get("html_url", ""),
                        run.get("started_at"),
                        run.get("completed_at"),
                        fetched_at,
                    ),
                )
                checks_synced += 1

            if item_record["body"].strip():
                _insert_document(
                    conn,
                    repo_full_name=repo_full_name,
                    source_type=item_type,
                    source_number=item_number,
                    doc_type="item_body",
                    source_key=f"{repo_full_name}:{item_type}:{item_number}:item",
                    title=item_record["title"],
                    body=_item_doc_text(item_record),
                    updated_at=item_record["updated_at"] or fetched_at,
                    fetched_at=fetched_at,
                )
                docs_built += 1

            # GH-171: same periodic-release batching as the issue loop above.
            persisted_records += 1
            if persisted_records % _COMMIT_BATCH == 0:
                conn.commit()

        ensure_semantic_schema(conn)
        sync_github_documents(conn, repo_full_name=repo_full_name)
        conn.commit()

    elapsed = round(time.monotonic() - start, 2)
    return GitHubKnowledgeSyncResult(
        repo_full_name=repo_full_name,
        branches_synced=len(branches),
        issues_synced=len(issues),
        prs_synced=len(pull_summaries),
        comments_synced=comments_synced,
        commits_synced=commits_synced,
        checks_synced=checks_synced,
        docs_built=docs_built,
        milestones_synced=len(milestones),
        labels_synced=len(labels),
        releases_synced=len(releases),
        elapsed_seconds=elapsed,
    )


def _default_embed_texts(texts: list[str], model_name: str) -> list[list[float]]:
    from rebalance.ingest.embedder import instrument_embedding_pass

    instrument_embedding_pass("_default_embed_texts")
    model, tokenizer = _load_model(model_name)
    return _embed_batch(model, tokenizer, texts)


def refresh_github_embeddings(
    database_path: Path,
    *,
    model_name: str = DEFAULT_EMBED_MODEL,
    batch_size: int = 32,
    min_chars: int = MIN_EMBED_CHARS,
    force_reembed: bool = False,
    embed_texts: EmbedTexts | None = None,
    power_defer: bool | None = None,
) -> GitHubEmbedResult:
    """Source-owned 1:1 facade over :func:`embed_github_documents` so CLI
    `github-embed` doesn't import the leaf directly (forwards all flags + the
    embed_texts test seam). COLLECTOR-PATH-AND-PORTABILITY-AUDIT Phase 2.
    """
    return embed_github_documents(
        database_path=database_path,
        model_name=model_name,
        batch_size=batch_size,
        min_chars=min_chars,
        force_reembed=force_reembed,
        embed_texts=embed_texts,
        power_defer=power_defer,
    )


@guarded_embedding  # GH-296 / #297: GitHub embedding shares the rebalance-embed lock and ceiling
def embed_github_documents(
    database_path: Path,
    *,
    model_name: str = DEFAULT_EMBED_MODEL,
    batch_size: int = 32,
    min_chars: int = MIN_EMBED_CHARS,
    force_reembed: bool = False,
    embed_texts: EmbedTexts | None = None,
    power_defer: bool | None = None,
) -> GitHubEmbedResult:
    start = time.monotonic()

    if power_defer is None:
        from rebalance.lib.power_ops import should_defer_embeddings

        defer_on_battery = should_defer_embeddings()
    else:
        defer_on_battery = power_defer

    if defer_on_battery:
        with db_connection(database_path, ensure_github_schema) as conn:
            total_docs = gh.count_embeddable_github_documents(conn, min_chars)
            gh.set_github_embedding_meta(conn, "power_deferred", "1")
            conn.commit()
        return GitHubEmbedResult(
            total_docs=total_docs,
            embedded_docs=0,
            skipped_unchanged=total_docs,
            model_name=model_name,
            embedding_dim=EMBEDDING_DIM,
            elapsed_seconds=round(time.monotonic() - start, 2),
            deferred_battery=True,
        )

    embed_fn = embed_texts or _default_embed_texts

    with db_connection(database_path, ensure_github_schema) as conn:
        if force_reembed:
            gh.clear_github_embeddings(conn)
            gh.reset_github_embedded_hashes(conn)
            conn.commit()

        rows = gh.github_documents_pending_embed(conn, min_chars)
        total_docs = gh.count_embeddable_github_documents(conn, min_chars)

        if not rows:
            gh.set_github_embedding_meta(conn, "power_deferred", "0")
            conn.commit()
            return GitHubEmbedResult(
                total_docs=total_docs,
                embedded_docs=0,
                skipped_unchanged=total_docs,
                model_name=model_name,
                embedding_dim=EMBEDDING_DIM,
                elapsed_seconds=round(time.monotonic() - start, 2),
                deferred_battery=False,
            )

        embedded = 0
        for i in range(0, len(rows), batch_size):
            batch = rows[i : i + batch_size]
            texts = [row["body"][:4000] for row in batch]
            vectors = embed_fn(texts, model_name)
            for row, vec in zip(batch, vectors):
                gh.upsert_github_embedding(conn, row["id"], _vec_to_bytes(vec))
                gh.mark_github_document_embedded(conn, row["id"])
                embedded += 1
            conn.commit()

        now_iso = time_ops.now_iso()
        for key, value in [
            ("model_name", model_name),
            ("embedding_dim", str(EMBEDDING_DIM)),
            ("last_embed_at", now_iso),
            ("power_deferred", "0"),
        ]:
            gh.set_github_embedding_meta(conn, key, value)
        conn.commit()

    return GitHubEmbedResult(
        total_docs=total_docs,
        embedded_docs=embedded,
        skipped_unchanged=total_docs - embedded,
        model_name=model_name,
        embedding_dim=EMBEDDING_DIM,
        elapsed_seconds=round(time.monotonic() - start, 2),
        deferred_battery=False,
    )
