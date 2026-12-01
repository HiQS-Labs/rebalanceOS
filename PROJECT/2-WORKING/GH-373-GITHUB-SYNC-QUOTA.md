---
gh_issue: 373
source: https://github.com/HiQS-Labs/rebalanceOS/issues/373
title: "GH-373 github-sync exhausts the hourly limit: a fixed per-repo sweep with zero conditional requests"
status: in-progress
created: 2026-11-30
updated: 2026-11-30
owner: noel
doc_type: bugfix
goal: >
  Cut what the hourly GitHub sync spends on the shared REST quota without changing what it
  stores: conditional requests on the per-repo list calls, labels and milestones off the
  hourly wire, a per-device start delay, and a quota recorder.
complexity: 2
risk: 2
effort: 2
phases: 1
ratings_provisional: true
non_goals:
  - no change to what the github tables store or to the daily full refresh's window
  - no new script, LaunchAgent or plist (GH-241); no launchd reload to deploy
  - no change to the issues `since=` query (it stays uncacheable here; see Follow-ups)
  - no token, account or credential changes
related:
  - https://github.com/HiQS-Labs/rebalanceOS/issues/62
  - "GH-148 (incremental github-sync, slice 1)"
  - "GH-59 (launchd stack consolidation; reopened #62's premise)"
  - "noelsaw1/noels-cross-project-tasks#113 (burst tracking)"
---

# GH-373 — GitHub sync quota: conditional requests, hourly metadata, device stagger, quota log

## Status

| What was just completed | What's next |
|---|---|
| Intake captured and rated; the four prior-art checks run; plan and falsifiable acceptance written. | Implement behind red-first tests, run the gates, record the campaign, open the PR. |

## Table of contents

- [Phase 0 — Prior art review](#phase-0--prior-art-review)
- [Observed](#observed)
- [Plan](#plan)
- [Acceptance (falsifiable)](#acceptance-falsifiable)
- [Preflight bet check](#preflight-bet-check)
- [Risks](#risks)
- [Post-merge and deployment checklist](#post-merge-and-deployment-checklist)
- [Follow-ups](#follow-ups)
- [Rating](#rating)

## Phase 0 — Prior art review

The four checks from `ROUTER.md`, run on `development` at `3d69746` (2026-11-30):

| Check | Result |
|---|---|
| Open PRs, both repos | None open on `HiQS-Labs/rebalanceOS`, `HiQS-Suite/rebalanceOS` or `Hypercart-Dev-Tools/rebalance-OS`. |
| Ledger rows in progress | One completed predecessor, GH-148 ("github-sync burns the GitHub API budget"), which narrowed the per-item window to 7 days on the hourly cadence. Nothing in progress. GH-373 had no row. |
| Code grep (`etag`, `if-none-match`, `not_modified`, `rate_limit`) | All hits are in the shared HTTP client. It already sends `If-None-Match` when handed an ETag, already returns a 304 tuple and already counts `not_modified_requests`. **No caller passes an ETag, nothing persists one, and `get_json` raises on a 304.** That plumbing is what #265 landed for #62; the half that uses it was never built. |
| Full suite | Run on untouched `development` before any change; receipt in the campaign folder. |

Adjacent work, and why extending it does not cover this:

- **GH-148** made the per-item fan-out incremental (`stored_item_updated_ats` skip). It does not touch the seven per-repo list calls, which are unconditional. This effort is the list-call counterpart and lives in the HTTP layer, not the sync logic.
- **#62** proposed exactly this (conditional requests, plus a two-tier cadence and a low-quota pause). The marathon plan records its plumbing as merged in #265. GH-59's doc says the premise "must be re-measured against response headers on real requests". That re-measure is the Phase 0 spike below. The tiering and the pre-emptive pause are **not** in scope here.
- **GH-282** de-conflicts fleet devices with a deterministic delay *inside* the job, "not in a replacement timer". The stagger here reuses that shape (an in-job wait, no plist change), but takes an explicit per-device value because the operator wants specific minutes, not a hash slot.
- **GH-241** forbids new scripts and plists. The recorder is therefore a CLI subcommand, and the stagger is config read by the job, not a timer change.

## Observed

All times UTC, 2026-11-30, on the device that reported the issue. Raw records are retained in
`TESTS-RESULTS/2026-11-30+GH-373/`.

**Every hourly run has the same shape.** From the job's own `github_http_job_summary` lines:

| Run (local) | Attempts | Not modified (304) | Repos |
|---|---:|---:|---:|
| 06:45 | 637 | 0 | 88 |
| 08:45 | 693 | 0 | 88 |
| 10:45 | 690 | 0 | 88 |
| 12:45 | 705 | 0 | 88 |
| 14:45 | 684 | 0 | 88 |

(Nine runs were recorded; five are shown. None returned a 304.)

**Where the calls go** (the 12:45 run): seven per-repo list calls are 620 of 705 (88%) —
`/branches` 96, `/issues` 90, repo root 88, `/pulls` 88, `/labels` 86, `/milestones` 86,
`/releases` 86. Per-item detail is 77; identity and events calls are 6.

**The shared counter around that run.** REST `core` remaining: 4,916 at 20:43:48, 3,369 at about
20:50:30 (−1,547), with the job's HTTP phase at about 20:45:05–20:49:41. `attempts` is incremented
once per HTTP attempt, pages and retries included, so 705 is a floor for this device and no
undercount was found here; the rest of the window is other devices or calls the summary cannot
see. This issue's "second defect" stays open.

**The triggering fix did not change the per-repo cost.** `skipped_ignored` is 0 in every run,
before and after the ignore-list edit, and the repo named in the issue title is not in this
device's set at all.

**What is cacheable.** Reading the call sites: the repo root and the `branches`, `labels`,
`milestones`, `releases` and `pulls` lists build the same URL every run. The `issues` list carries
`since=<now − 7 days>` at second precision, so its URL never repeats.

## Plan

One phase, four changes, each behind tests written first. Source changes stay in the HTTP layer,
its wiring, the config module and the CLI; the sync's own logic is not edited.

### 1. Conditional requests with cached-body replay (#62, completed)

- **Store.** A forward-only migration adds `github_http_cache` (`url` primary key, `etag`, `body`,
  `fetched_at`). Accessors live in the DB gateway; the store class opens the gateway per call.
  It is a derived cache of the index DB, rebuilt by a refresh, so it follows the README's
  forward-only rule and needs no down migration.
- **Client.** `GitHubClient` gains an optional cache. For a cacheable URL `get_json` sends the
  stored ETag as `If-None-Match`; a 304 replays the stored body and returns it as if it were the
  response, so `paginate` and every caller see exactly what they see today. A 200 with an ETag
  stores the body. A 304 whose cached body is missing or unparseable falls back to one plain GET.
  `get` and `get_with_headers` are untouched: their callers branch on the status and read live
  headers.
- **Cacheable means:** the repo root and its `branches`, `labels`, `milestones`, `releases`,
  `pulls` and `issues` list paths, with no `since` parameter. Per-item paths, `/user` and
  time-varying URLs are never stored, which also bounds the table.
- **Robustness.** Any cache error degrades to a plain request; the sync never fails because of
  its cache. Bodies over 2 MiB are not stored. Entries unused for 30 days are pruned once per run.
- **Wiring.** The hourly and daily refresh build one store per run and hand it to
  `sync_github_repo`; the manual artifact sync and the test seam (`api_get_json`) are unchanged.
- **Summary.** The job summary reports `conditional_requests`, `cache_hits` and
  `cache_served_without_request` next to the existing `not_modified_requests`.

### 2. Labels and milestones off the hourly wire

Those two tables are deleted and re-inserted on every sync, so the fetch cannot simply be skipped.
Instead the client serves a cached `labels` or `milestones` body **without any request** while it
is younger than `github_sync_metadata_max_age_hours` (default 24), then revalidates with a
conditional request and refreshes the timestamp on a 304. The tables are rebuilt from the replayed
body exactly as before. `github_labels` has no reader in this repository; `github_milestones` and
`github_releases` feed only the on-demand release-readiness tool, which already tolerates a day of
lag. Releases are **not** max-aged: they keep the always-revalidate rule.

### 3. Per-device start delay for the scheduled hourly run

`github_sync_device_delay_minutes` (default 0, clamped to 0–45) is a device-local setting. When
set, the hourly narrow-window refresh sleeps that long **before its first GitHub request**, so
devices sharing a quota stop starting in the same minute. The gate is `artifact_sync_days`, which
only the hourly job passes: the daily refresh, the CLI, the MCP tool and dry runs never wait. No
plist or timer changes, so nothing needs a launchd reload. 45 is the ceiling because the job fires
at :45 with a two-hour budget.

### 4. Quota recorder

- **In the job summary:** `rate_limit_headers.used_delta_same_window`, the change in GitHub's own
  `x-ratelimit-used` between the first and last request of a run when both fall in one quota
  window, and null when they do not. It is the shared counter's movement across the run, not this
  job's spend, and it is what tells a reader whether `attempts` undercounts.
- **A CLI command**, `rebalance github-quota-log`, samples the free `/rate_limit` endpoint and
  appends one JSON line per sample to `temp/logs/github_quota.jsonl` (redirectable). Running it
  under any scheduler is the operator's choice; no LaunchAgent is added.

### Phase 0 spike — does GitHub actually answer 304, and is it free?

Protocol, fixed before it is run:

1. `GET /repos/HiQS-Labs/rebalanceOS` and `GET /repos/HiQS-Labs/rebalanceOS/labels?per_page=100&page=1`
   through the candidate client. Record status, `etag`, `x-ratelimit-used` and `x-ratelimit-remaining`.
2. Repeat each request with `If-None-Match` set to the ETag just returned. Record the same fields.
3. **Pass:** both repeats are 304, and `x-ratelimit-used` rises by exactly 2 across the four
   requests. **Fail:** any 200 on a repeat (the ETag is not stable), or `used` rising by 4.

Cost: 2 quota points. The script and its raw output are kept in the campaign folder.

## Acceptance (falsifiable)

Each criterion names how it fails. Tests are written first and shown red.

| # | Criterion | Shown by |
|---|---|---|
| A1 | A cached cacheable URL gets exactly one request carrying `If-None-Match`; a 304 returns the cached body and raises nothing. | Client test; red if the replay is removed (raises on 304). |
| A2 | A 200 with an ETag is stored through the gateway; a 200 without an ETag, an uncacheable URL, or a body over the cap is not stored. | Client and store tests. |
| A3 | A 304 with a missing or corrupt cached body triggers one plain GET and returns that body. | Client test. |
| A4 | Only the repo root and its six list paths, without `since`, are cacheable. `/user`, per-item paths and `since` URLs never carry `If-None-Match` and are never stored. | Predicate test, red if `since` is ignored. |
| A5 | Labels and milestones cached under 24 h ago are served with **zero** requests; at 25 h they get one conditional request. Max age 0 always revalidates. A cached sync still fills `github_labels` and `github_milestones` with the same row counts as a fresh one. | Client and sync tests, red if the max-age branch is removed. |
| A6 | The summary reports `conditional_requests`, `cache_hits`, `cache_served_without_request`; `used_delta_same_window` equals last minus first inside one quota window and is null across two. | Attribution tests. |
| A7 | `refresh_index(scope=["github"], artifact_sync_days=7)` sleeps N×60 s before the first GitHub request when the key is N. No sleep when the key is unset or 0, on a dry run, with GitHub out of scope, or without `artifact_sync_days`. Values clamp to 0–45; non-numeric falls back to 0. | Orchestrator and config tests with `time.sleep` patched. |
| A8 | `rebalance github-quota-log` appends one JSON line per sample with `ts` and the `core`, `graphql`, `search` blocks; `--count` and `--interval` are honoured; a missing token exits non-zero with a message; no job-summary line is printed. | CLI tests with a fake client. |
| A9 | Migration 0011 creates `github_http_cache` on a fresh database and from version 10, and a second run is a no-op. | Migration test in the GH-375 pattern. |
| A10 | Root suite green; `ruff check` and `ruff format --check` clean; `mypy src/` clean; the five ratchets unchanged; the scheduler-policy test green. | Gate receipts in the campaign folder. |
| A11 | The Phase 0 spike passes against the live API. | `spike.txt` in the campaign folder. |
| A12 | After deployment, the second scheduled run reports `conditional_requests` above zero and `not_modified_requests` as the majority of list calls, with stored row counts unchanged. | **Deployment check**, recorded on the PR after rollout; not a pre-merge gate. |

## Preflight bet check

- **Assumption:** GitHub returns a strong ETag for the per-repo list endpoints and does not count a 304. If that is wrong, A11 fails before any code is relied on, and changes 1 and 2 are worth nothing.
- **Assumption:** replaying yesterday's bytes is equivalent to re-fetching them. The list endpoints carry no run-specific fields; the sync's only per-run stamps are `fetched_at` and scan timestamps, which are set by the sync, not read from the body.
- **Trade-off:** the first run after deployment writes the cache (one extra DB write per list call, and no quota saved); the savings start with the second run.
- **Failure mode:** a cache key that collides would replay the wrong body. Keys are exact URLs including the query string, and the predicate admits only six list shapes.

## Risks

| Risk | Weight | Mitigation |
|---|---|---|
| A 304 replayed from a wrong or stale body | low | Keys are exact URLs; a 304 means byte-identical by HTTP semantics; missing or corrupt bodies fall back to a plain GET. |
| The cache table grows | low | Only six list shapes per repo are stored; bodies over 2 MiB are skipped; entries unused for 30 days are pruned. |
| Release readiness lags up to a day on milestones | low | It is an on-demand tool that already tolerated the daily refresh; the max age is a setting, and 0 restores hourly revalidation. |
| A device delay makes the hourly data staler by up to 45 minutes | low | Opt-in per device; default 0; only the hourly narrow-window run waits. |
| Shared-counter delta misread as this job's spend | medium | The field is named `used_delta_same_window` and documented as the shared counter; `attempts` stays the job's own count. |

## Post-merge and deployment checklist

Nothing here needs a launchd reload or a plist edit. The scheduled jobs run `refresh_index` from
the runtime checkout with `PYTHONPATH` pointing at its `src/`, so a fast-forward pull deploys the code.

1. **Merge** to `development` (squash). In the same move, move this doc to `PROJECT/3-COMPLETED` and
   mark the ledger row Completed, as the repo does after a merge.
2. **On each device's runtime checkout:** `git pull --ff-only origin development`, then
   `bash scripts/stack.sh status` to confirm the job is still bound to that checkout. No new
   dependencies were added, so the virtualenv needs nothing.
3. **First hourly run after the pull:** it applies migration 0011 on its own and fills the cache.
   Expect `attempts` in line with today (about 700 on the reporting device) and
   `conditional_requests: 0`. Check `temp/logs/github_sync_<date>.log` for a `github_http_job_summary` line.
4. **Second hourly run:** expect `conditional_requests` near the number of list calls (about 530
   on the reporting device) and `not_modified_requests` to be the majority of them. Compare
   `github_branches`, `github_labels`, `github_milestones` and `github_releases` row counts with
   before the pull: they must match.
5. **Stagger the devices.** Give each device a different value, for example
   `rebalance config set-github-sync-device-delay --minutes 0` on one, `--minutes 30` on the next,
   `--minutes 45` on the third. The next hourly run on each device picks it up; nothing to reload.
6. **When tracing a burst,** run `rebalance github-quota-log --interval 60 --count 0` in a terminal
   on one device and read `temp/logs/github_quota.jsonl`. Compare each device's
   `used_delta_same_window` with its own `attempts`: a large gap with no other client active is the
   undercount this issue calls its second defect.
7. **Record the after-numbers** on the issue and on the cross-project tracking issue: attempts,
   conditional requests, 304s, and the shared counter's drop across the `:45` window.
8. **Rollback.** Revert the merge commit. The cache table can stay; it is inert. Without a revert:
   `rebalance config set-github-sync-conditional-requests --enabled false` turns changes 1 and 2
   off, and a device delay of 0 turns change 3 off.

## Follow-ups

- **Make the issues list cacheable.** It is 90 of 705 calls. The pulls list already applies its
  cutoff client-side (`stop_updated_before`); doing the same for issues would give it a stable URL.
  Left out of this effort to keep it to the HTTP layer.
- **#62's remaining parts:** activity-tiered cadence and a pre-emptive pause when quota is low.
- **A durable timeline.** If the quota log proves useful, decide whether an existing frequent job
  should append a sample, rather than adding a LaunchAgent.

## Rating

70 / 60 / 50 / 80 (priority, severity, appeal, effort-cheapness), provisional. Quota exhaustion
has stalled other projects' runs more than once this month; the change is small and contained.
