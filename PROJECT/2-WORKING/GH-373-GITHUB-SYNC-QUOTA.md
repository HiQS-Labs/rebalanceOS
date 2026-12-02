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
  stores: conditional requests on the per-repo list calls, labels served from the cache for a
  day, a per-device start delay, and a quota recorder.
complexity: 2
risk: 2
effort: 2
phases: 1
ratings_provisional: true
non_goals:
  - no change to what the github tables store or to the daily full refresh's window
  - no new script, LaunchAgent or plist (GH-241); no launchd reload to deploy
  - no change to the issues `since=` query (it stays uncacheable here; see Follow-ups)
  - no automatic deletion from the cache, and no token, account or credential changes
related:
  - https://github.com/HiQS-Labs/rebalanceOS/issues/62
  - "GH-148 (incremental github-sync, slice 1)"
  - "GH-59 (launchd stack consolidation; reopened #62's premise)"
  - "noelsaw1/noels-cross-project-tasks#113 (burst tracking)"
---

# GH-373 — GitHub sync quota: conditional requests, labels from cache, device stagger, quota log

## Status

| What was just completed | What's next |
|---|---|
| All four changes are implemented behind red-first tests (135 new cases), and hosted CI is green on `42bd9f2`. The findings of review rounds 1–3 are fixed. Round 4, an independent review of `42bd9f2` at the operator's request, returned **Changes Requested**: 6 blockers, 6 shoulds and 1 nit, all open in the round-4 table below. | Fix the round-4 blockers, then its shoulds, each behind a test written red first; clear the open marks in the acceptance table; then one more independent review before this leaves draft. |

## Table of contents

- [Phase 0 — Prior art review](#phase-0--prior-art-review)
- [Observed](#observed)
- [Plan](#plan)
- [Independent review](#independent-review)
- [Phase 0 spike — does GitHub actually answer 304, and is it free?](#phase-0-spike--does-github-actually-answer-304-and-is-it-free)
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
| Code grep (`etag`, `if-none-match`, `not_modified`, `rate_limit`) | All hits are in the shared HTTP client. It already sent `If-None-Match` when handed an ETag, already returned a 304 tuple and already counted `not_modified_requests`. No caller passed an ETag, nothing persisted one, and `get_json` raised on a 304. That plumbing is what #265 landed for #62; the half that uses it was never built. |
| Full suite | Run on untouched `development` before any change; receipt in the campaign folder. |

Adjacent work, and why extending it does not cover this:

- **GH-148** made the per-item fan-out incremental. It does not touch the seven per-repo list calls, which were unconditional. This effort is the list-call counterpart and lives in the HTTP layer, not the sync logic.
- **#62** proposed exactly this (conditional requests, plus a two-tier cadence and a low-quota pause). The marathon plan records its plumbing as merged in #265. GH-59's doc said the premise "must be re-measured against response headers on real requests"; that is the Phase 0 spike below. The tiering and the pre-emptive pause are not in scope.
- **GH-282** de-conflicts fleet devices with a delay inside the job, "not in a replacement timer". The stagger reuses that shape but takes an explicit per-device value, because the operator wants specific minutes, not a hash slot.
- **GH-241** forbids new scripts and plists. The recorder is a CLI subcommand, and the stagger is config the job reads, not a timer change.

## Observed

Times are the reporting device's own clock (UTC−8 on that date), 2026-11-30, so the runs are
14:45–23:45 UTC. Raw records are retained in `TESTS-RESULTS/2026-11-30+GH-373/`
(`job-runs.jsonl`, `quota-samples.jsonl`); the campaign's `SUMMARY.md` recomputes every number
below from them.

**Every hourly run has the same shape.** From the job's own `github_http_job_summary` lines:

| Run (local) | Attempts | Not modified (304) | Repos |
|---|---:|---:|---:|
| 06:45 | 637 | 0 | 88 |
| 08:45 | 693 | 0 | 88 |
| 10:45 | 690 | 0 | 88 |
| 12:45 | 705 | 0 | 88 |
| 14:45 | 684 | 0 | 88 |

(Ten runs were recorded; five are shown. None returned a 304.)

**Where the calls go** (the last run): seven per-repo list calls are 626 of 696 (90%):
`/branches` 97, `/issues` 91, `/pulls` 89, repo root 88, `/labels` 87, `/milestones` 87,
`/releases` 87. Per-item detail is 64; identity and events calls are 6.

**The shared counter moves about twice as far as this job's own count.** The job's summary also
keeps GitHub's `x-ratelimit-used` at its first and last request. Across each run's HTTP phase:

| Run (local) | This job's attempts | Counter moved during the run | Not this job |
|---|---:|---:|---:|
| 07:45 | 653 | 1,558 | 905 |
| 09:45 | 687 | 1,769 | 1,082 |
| 12:45 | 705 | 1,676 | 971 |
| 14:45 | 684 | 1,592 | 908 |

"Moved" is last minus first, plus one for the first request itself. Nine of ten runs show
900–1,080 more requests reaching the counter during the run than this job made. The devices
that share this token all fire the same job in the same minute, which is the simplest
explanation; a summary that cannot see some of its own calls is the other. This issue's
"second defect" stays open for that reason, and the new `used_delta_same_window` field exists
so the next reader does not have to reconstruct this table by hand.

**The triggering fix did not change the per-repo cost.** `skipped_ignored` is 0 in every run,
before and after the ignore-list edit, and the repo named in the issue title is not in this
device's set at all.

**What is cacheable.** Reading the call sites: the repo root and the `branches`, `labels`,
`milestones`, `releases` and `pulls` lists build the same URL every run. The `issues` list
carries `since=<now − 7 days>` at second precision, so its URL never repeats.

## Plan

One phase, four changes, each behind tests written first. Source changes stay in the HTTP layer,
its wiring, the config module and the CLI; the sync's own logic is not edited beyond passing
two arguments through.

### 1. Conditional requests with cached-body replay (#62, completed)

- **Store.** A forward-only migration adds `github_http_cache` (`url` primary key, `etag`,
  `body`, `fetched_at`). The store class lives in the DB gateway and opens the gateway per
  call, so it never holds a connection, or a transaction, across a network request.
- **Client.** `GitHubClient` gains an optional cache. For a cacheable URL `get_json` sends the
  stored ETag as `If-None-Match`; a 304 replays the stored body and returns it as if it were the
  response, so `paginate` and every caller see exactly what they see today. A 200 with an ETag
  stores the body. A 304 whose cached body is missing or unparseable falls back to one plain
  GET. `get` and `get_with_headers` are untouched: their callers branch on the status code and
  read live headers.
- **Cacheable means:** the GitHub API host, the repo root and its `branches`, `labels`,
  `milestones`, `releases`, `pulls` and `issues` list paths, with no `since` parameter (a blank
  one counts). Per-item paths, `/user` and time-varying URLs are never stored.
- **Robustness.** Any cache error degrades to a plain request; the sync never fails because of
  its cache. Bodies over 2 MiB are not stored. A 304 refreshes a timestamp only for the ETag it
  actually validated. **Open since round 4:** a body that parses but has the wrong shape is still
  replayed (R4-B2), and the per-repo purge does not remove cached responses (R4-B1).
- **Overlapping responses.** The daily and hourly jobs share the database and can answer out of
  turn. Each stored response carries GitHub's own `Date`, and a response GitHub generated
  *earlier* than the one already held does not replace it. Without the max-age serving that
  would not matter much; with it, a late older labels list could otherwise be served for a day.
  **Open since round 4 (R4-B3):** a 304 does not advance the stored `Date`, so a delayed older
  200 can still win against a copy that a later 304 confirmed.
- **No pruning.** Nothing deletes from the cache. It is bounded by the set of repos ever watched,
  and the repository's rule for destructive operations has no exception for cache housekeeping.
  **Open since round 4 (R4-S6):** the migration's comment calls the table safe to drop. It is
  not, because the migration stamp stays and nothing recreates the table.
- **Wiring.** The refresh builds one store per run and hands it to every `sync_github_repo`
  call; the manual artifact sync and the test seam (`api_get_json`) are unchanged.
- **Summary.** The job summary reports `conditional_requests`, `cache_hits` and
  `cache_served_without_request` next to the existing `not_modified_requests`.

### 2. Labels served from the cache for a day

`github_labels` has no reader in this repository, and its table is deleted and re-inserted on
every sync, so the fetch cannot simply be skipped. Instead the client serves a cached **labels**
list without any request while it is younger than `github_sync_metadata_max_age_hours` (default
24), then revalidates and refreshes the timestamp on a 304. The table is rebuilt from the
replayed body exactly as before. Two limits keep the list coherent:

- **Labels only.** Milestones keep always-revalidate. Release readiness reads them, a renamed or
  closed milestone would otherwise be selected for up to a day, and an unchanged milestone is
  already nearly free.
- **Single-page lists only, and provably so.** A labels list is served from the cache only when
  the request named an explicit page size and the cached body is a list shorter than it. Anything
  else always revalidates, page by page. Under a max age, page 1 could be refreshed while page 2
  was still a day old, and an entry deleted upstream would then shift page 2's first row onto
  page 1: stitched together, the list would hold that row twice and lose its last. Without a page
  size in the URL the client cannot tell a complete list from a full page.
- **Releases** are never max-aged.

### 3. Per-device start delay for the scheduled hourly run

`github_sync_device_delay_minutes` (default 0, clamped to 0–30) is a device-local setting. When
set, the hourly narrow-window refresh sleeps that long after its local token lookup and **before
its first GitHub request**, so devices sharing a quota stop starting in the same minute. The
gate is `artifact_sync_days`, which only the hourly job passes: the daily refresh, the CLI, the
MCP tool and dry runs never wait, and a missing token is reported at once rather than minutes
late. No plist or timer changes, so nothing needs a launchd reload. 30 is the ceiling because the
job fires every 60 minutes and a wait near an hour would run one refresh into the next.

### 4. Quota recorder

- **In the job summary:** `rate_limit_headers.used_delta_same_window`, the change in GitHub's
  `x-ratelimit-used` from the first response to the last of a run when both fall in one quota
  window on the same, known resource, and null otherwise. It is the shared counter's movement —
  every client on the token — not this job's spend. The same summary carries its companion,
  `own_charged_after_first_response`: the job's charged responses after its first one. On a
  quiet token the two are equal; a gap is another client or calls the summary cannot see.
- **A CLI command**, `rebalance github-quota-log`, samples the free `/rate_limit` endpoint,
  appends one JSON line per sample to `temp/logs/github_quota.jsonl` (redirectable) and prints
  each sample as it is taken. It is what GitHub *reports*; an enforced refusal can land on a
  different window (GH-59), so a 403 is attributed by its own headers. Running it under any
  scheduler is the operator's choice; no LaunchAgent is added.

## Independent review

Round 1 was a read-only Codex review of this branch through the consult harness; the verbatim
transcript is `TESTS-RESULTS/2026-11-30+GH-373/qa/`. Its verdict was FAIL. Every finding was
checked against the source before being accepted.

| Finding | Verified | Disposition |
|---|---|---|
| Blocker: a repo named `labels` or `milestones` had its repo root served a day stale | Yes: a suffix match | **Fixed.** Slow metadata is now an exact path match on the labels segment after `owner/repo`. |
| Blocker: pages of a multi-page list could be served at different ages, duplicating and losing rows | Yes: a new incoherence | **Fixed.** Max-age serving is for single-page lists only. |
| Blocker: the new setters read the shared settings file non-strictly and could overwrite a damaged file | Yes: a data-loss hazard | **Fixed.** All three setters read strictly and surface the error; a test pins that the bytes are untouched. |
| Blocker: the Phase 0 pass condition had an off-by-one baseline and no inconclusive outcome | Yes | **Fixed.** Protocol rewritten below with controls, a window check and a tested classifier. |
| Blocker: the deployment checklist gave `--minutes` / `--enabled` options; the CLI takes positional arguments | Yes | **Fixed.** Commands corrected, and a test now runs every command in this doc. |
| Should: a late 304 refreshed a newer entry's timestamp | Yes | **Fixed.** `touch` is keyed by the ETag it validated. |
| Should: a late 200 could overwrite a newer entry | Yes | **Declined, recorded.** Last write wins until the next refresh revalidates it; the next conditional request then corrects it. See Risks. |
| Should: the quota timeline is a sample of the reported window, not necessarily the enforced one | Yes | **Fixed** in the command's help, this doc and the runbook. |
| Should: account for the milestone reader | Yes | **Fixed** by taking milestones out of max-age serving. |
| Nit: an open-ended quota log retained and printed its whole history | Yes | **Fixed.** Samples stream; the command keeps a count. |
| Also: a 45-minute delay leaves too little of the hour | Agreed | Ceiling lowered to 30. |
| Also: automatic pruning sits awkwardly with the deletion rule | Agreed | Removed. |

Round 2 reviewed the revised branch and returned FAIL again, with three narrower blockers and
three shoulds, transcript `qa/gh373-final-r2-163337/gh373-final-r2.codex.md`:

| Finding | Verified | Disposition |
|---|---|---|
| Blocker: the rollback command showed a traceback on a damaged settings file | Yes: two of three setters were wrapped | **Fixed.** All three report it; a test drives each command against a damaged file. |
| Blocker: the Phase 0 classifier could pass an invalid trace (missing resets or resource, records out of order, the wrong validator offered) and called a charged 304 FAIL | Yes: it defaulted where it should have refused | **Fixed.** Rewritten strict; a charged 304 is INCONCLUSIVE, because it is indistinguishable from another client's request. 15 fixtures, 22 tests. |
| Blocker: the post-merge move of this doc would break the runbook test | Yes: a fixed path | **Fixed.** The test looks in `2-WORKING` and `3-COMPLETED`. |
| Should: cache-only serving without evidence the page is complete | Yes | **Fixed.** An explicit page size and a short list body are both required. |
| Should: a late older 200 can become the copy served for a day | Yes; stronger than round 1 made it sound | **Fixed.** Writes are ordered by GitHub's `Date` header. |
| Should: the counter delta could subtract across two quota resources | Yes | **Fixed.** The resource is recorded; different resources yield no delta. The formula against `attempts` is written down. |
| Also: the streaming claim was only checked on final output | Yes | **Fixed.** A test reads the first line off a real pipe while the command is still waiting. |

Round 3 reviewed again and returned FAIL with one blocker and three shoulds, transcript
`qa/gh373-final-r3-164856/gh373-final-r3.codex.md`. That is the relay's round cap.

| Finding | Verified | Disposition |
|---|---|---|
| Blocker: the classifier could still pass a trace that was not the frozen experiment (`schema_version` `true`, which equals `1` in Python; all URLs replaced by one wrong URL) | Yes | **Fixed.** Exact integer types, and the two control reads and both request routes are validated against the frozen shape. |
| Should: `per_page=101` passes as a complete page although GitHub caps a page at 100; `²` is a "digit" to Python | Yes | **Fixed.** A decimal page size between 1 and GitHub's cap of 100 is required. |
| Should: the ninth mutation broke the SQL instead of the ordering guard, so that witness proved nothing | Yes: a defect in this campaign's own evidence | **Fixed.** The mutation now removes the whole guard clause with valid SQL; the witness names the ordering test. |
| Should: the counter formula assumed a charged first response; two missing resource headers compared equal | Yes | **Fixed.** The summary now carries `own_charged_after_first_response`, the exact companion to the delta; a missing resource makes the delta unavailable. |

Round 4 ran on `42bd9f2` after those three, at the operator's request. An independent Codex
reviewer executed the `review-pr-xyz` skill (the claims first, then the blast radius, then
ground-truth tests) in a disposable clone. Transcript, prompt and the reviewer's own probe ledger:
`TESTS-RESULTS/2026-11-30+GH-373/qa/gh373-review-pr-380-r4/`; on the PR, the report is the comment
of 2026-12-01 that starts "Code Review Report". Verdict: **Changes Requested**, 6 blockers,
6 shoulds, 1 nit. The core claim held: the baseline reproduced from the job's own log, 13 of 13
mutations died when the reviewer re-ran them, all 135 new tests passed, and the change is novel
on `development`. The reviewer could not repeat the live spike or the credential check (no
network), and lists that as unverified.

**Every finding below is open; none is fixed.** Each blocker was reproduced by the author at the
same head before it was written down here. The shoulds and the nit were not.

| ID | Finding | Where | Reproduced by the author |
|---|---|---|---|
| R4-B1 | The confirmed per-repo purge keeps that repo's cached response bodies. It counts and deletes twelve `github_*` tables and never `github_http_cache`, so raw pull-request and release bodies outlive a successful purge. | `src/rebalance/ingest/github_knowledge.py:337`, `:356`, `:381`; `src/rebalance/cli/config_cmds.py:56`, `:103` | By reading: the purge never names the cache table |
| R4-B2 | A cached body with the wrong shape replays after a 304. Valid JSON `{}` stored for a labels URL was served, pagination read it as the end of the list, and the stored labels went from two to none. | `src/rebalance/ingest/_http.py:164`, `:639`, `:718`; `src/rebalance/ingest/github_knowledge.py:562`, `:596` | `ledger/probes-head.txt` |
| R4-B3 | A late 200 can replace a copy that a later 304 confirmed. A 304 advances only the local age, not GitHub's `Date`, so a delayed 200 generated at T1 wins against a copy confirmed at T2, and is then served from the cache without a request. | `src/rebalance/ingest/_http.py:638`; `src/rebalance/ingest/db/github_http_cache.py:65`, `:94` | `ledger/probes-head.txt` |
| R4-B4 | The quota comparison breaks when one run mixes quota resources. Responses on core, search, then core give `used_delta_same_window` 1 against `own_charged_after_first_response` 2, so a quiet token reads as discrepant. | `src/rebalance/ingest/_http.py:181`, `:288`, `:305`, `:345` | `ledger/probes-head.txt` |
| R4-B5 | The classifier still passes a trace that is not the frozen experiment: with a validator added to both baseline requests it returns PASS. | `TESTS-RESULTS/2026-11-30+GH-373/scripts/spike.py:123`, `:130` | `ledger/spike-initial-validator.jsonl`: exit 0 |
| R4-B6 | The runbook test is green on arguments the command rejects. With the documented quota-log arguments replaced by `--interval 0 --count -1`, both runbook tests pass while the CLI exits 2. The rollback test keeps its own copy of the commands instead of reading them here. | `tests/test_github_sync_quota.py:469`, `:478`, `:487`; `src/rebalance/cli/github.py:405` | `ledger/doc-probe-invalid.txt` |
| R4-S1 | State the labels freshness trade-off, and measure A12 against it. The counter table under Observed shows run 7, which the same-window comparison leaves out; the retained range is 557–1,082. | Observed; A5; A12; deployment step 5; `src/rebalance/ingest/_http.py:625` | Not reproduced |
| R4-S2 | Pin the working directory when setting rollout values. The settings resolver takes the current directory's project root before the module's own, so the stagger commands write to whichever checkout they are run from. | `src/rebalance/ingest/config.py:204`; `scripts/lib/scheduler_common.sh:33`; deployment step 3 | Not reproduced |
| R4-S3 | Account for the readers that depend on the hourly job. The delay precedes the Focus 5 collector too, and the 15- and 30-minute examples defer work to or past the next Pulse publish. | `src/rebalance/ingest/index_ops.py:1827`, `:1878`; `scripts/github_sync.sh:21`; `SCHEDULER.md:16`, `:42` | Not reproduced |
| R4-S4 | Keep the delay and the max age finite after conversion. A huge stored delay raises `OverflowError` out of the refresh; an accepted `1e308` hours becomes an infinite number of seconds. | `src/rebalance/ingest/config.py:2043`, `:2082`; `src/rebalance/ingest/index_ops.py:1200`, `:1819` | Not reproduced |
| R4-S5 | Report failed telemetry samples as failures. An empty HTTP 200 appends a sample of nulls and exits 0; a DNS failure exits 1 without the CLI's diagnostic. | `src/rebalance/ingest/github_quota.py:38`, `:75`; `src/rebalance/cli/github.py:430`, `:440`; `src/rebalance/ingest/_http.py:577` | Not reproduced |
| R4-S6 | Correct what the cache says about recovery and lifetime. Dropping the table leaves the migration stamp in place, so nothing recreates it, and "safe to drop" is wrong; entries for departed repos stay; the 2 MiB cap is per body. | `src/rebalance/ingest/db/migrations/0011_github_http_cache.sql:8`; `src/rebalance/ingest/db/migrate.py:73`; `src/rebalance/ingest/_http.py:654`, `:717` | Not reproduced |
| R4-N1 | Describe the work as #62's ETag slice throughout. The campaign intro, the migration comment and the module doc imply that the whole issue is complete. | `TESTS-RESULTS/2026-11-30+GH-373/SUMMARY.md:3`; migration `0011`, line 1; `src/rebalance/ingest/_http.py:31` | By reading |

For whoever picks this up:

1. Start from the ledger. From the repository root,
   `PYTHONPATH=src python TESTS-RESULTS/2026-11-30+GH-373/qa/gh373-review-pr-380-r4/ledger/probes.py`
   prints the lines that show R4-B2, R4-B3 and R4-B4 and the freshness difference behind R4-S1.
   It builds a scratch database in a temporary directory beside itself and touches nothing else.
2. Fix the blockers before the shoulds, each behind a test written red first, and turn the
   right-hand column of each row into the test that pins it.
3. The acceptance table below marks what this round opened: A3, A5, A6, A7, A8, A11, A12 and A13
   gained a clause, and A14 and A15 are new.
4. When a finding is closed, change its row above to say how and in which commit. Do not delete it.
5. Ask for one more independent review of the new head before this leaves draft.

## Phase 0 spike — does GitHub actually answer 304, and is it free?

Protocol, fixed before it is run. Six requests through the candidate's own client, in order:

| # | Request | Cost | Records |
|---|---|---|---|
| 0 | `GET /rate_limit` | free | `core.used`, `core.reset` (the window) |
| 1 | `GET /repos/HiQS-Labs/rebalanceOS` | charged | status, `etag`, `x-ratelimit-resource`, `x-ratelimit-reset`, `x-ratelimit-used` |
| 2 | `GET /repos/HiQS-Labs/rebalanceOS/labels?per_page=100&page=1` | charged | the same |
| 3 | request 1 with `If-None-Match` | free? | the same, plus the ETag offered |
| 4 | request 2 with `If-None-Match` | free? | the same, plus the ETag offered |
| 5 | `GET /rate_limit` | free | `core.used` |

The credential is the one the scheduled job uses; its *source* is recorded, never its value.
The outcome is decided by `classify()` in `TESTS-RESULTS/2026-11-30+GH-373/scripts/spike.py`,
from the six records alone:

- **PASS:** exactly those six records in order; both controls read; every request reports the
  resource `core` and a reset within five seconds of the pre-control's (the window as
  `/rate_limit` reports it and as a response enforces it are two readings of one window; live
  they differed by one second); each repeat carried its own request's URL and ETag; both
  repeats are 304; and the counter rose by exactly one for each charged request and not at all
  across the two conditional ones.
- **FAIL:** only where the validator itself is shown unusable — a 200 with no ETag, or a repeat
  that answered 200.
- **INCONCLUSIVE:** everything else. The counter moving anywhere it should not is always this,
  never FAIL: a 304 that is charged and a request from another client on the same token produce
  identical numbers. Also the window rolling, a header missing, a request failing, records
  missing or out of order, a repeat that does not match the request it repeats, no credential.

The classifier is strict on purpose and is itself tested against fifteen synthetic record sets
(`tests/test_gh373_spike_classifier.py`): one clean trace passes, and every tampering with it —
each request's reset, resource, counter, ETag or URL — ends the pass. Cost: 2 quota points.
**Open since round 4 (R4-B5):** a validator added to both baseline requests still passes.
A PASS settles the premise for these two URLs under these conditions; it does not measure what
the fleet saves. That is A12, after rollout.

**Result (2026-12-01, `spike.jsonl`): PASS.** The counter read 1650 before, 1651 and 1652 after
the two charged requests, and 1652 after both conditional ones and the post-control; every
response was on `core`, within one second of the control's reset. A first attempt a few
minutes earlier (`spike-attempt-1.jsonl`) was INCONCLUSIVE for the right reason: both repeats
were 304 with matching validators, but other clients moved the counter by 8 during the two
seconds of the spike. That run also showed the one-second reset skew, which is why the window
rule tolerates a few seconds. The credential came from the device's secret store with the
keychain bypassed for a headless run. A later check (`credential-check.txt`) confirms the
account: that credential's `GET /user` returns the same login the scheduled job's own log
records for every run. The token values were not compared; the keychain cannot be read
headless.

## Acceptance (falsifiable)

Each criterion names how it fails. Tests are written first and shown red.

| # | Criterion | Shown by |
|---|---|---|
| A1 | A cached cacheable URL gets exactly one request carrying `If-None-Match`; a 304 returns the cached body and raises nothing. | Client test, red if the replay is removed (raises on 304). |
| A2 | A 200 with an ETag is stored through the gateway; a 200 without an ETag, an uncacheable URL, or a body over the cap is not stored. | Client and store tests. |
| A3 | A 304 with a missing, corrupt or `null` cached body triggers one plain GET and returns that body; an entry removed while the request is in flight is still replayed from the snapshot taken at lookup. A body that parses but has the wrong shape for its endpoint (an object where a list is expected) counts as unusable. **Open since round 4 (R4-B2).** | Client tests; none yet for the wrong-shape case. |
| A4 | Only the API host's repo root and its six list paths, without `since` (blank included), are cacheable. | Predicate test, red if `since` is ignored. |
| A5 | A young labels list is served with **zero** requests only when the URL named a page size and the cached list is shorter than it; a full page, an unknown page size or a non-list body revalidates. Past its max age it gets one conditional request; max age 0 always revalidates. Milestones and releases are never served from the cache. A multi-page labels list revalidates both pages and stays coherent when an entry is deleted upstream. A repo named `labels` has its root revalidated, trailing slash or not. A cached sync still fills `github_labels` with the same row count as a fresh one, provided upstream has not changed in between: within the max age a labels list may lag upstream, and the deployment check says so. **Open since round 4 (R4-S1).** | Client and sync tests; the lag is not yet stated in the deployment check. |
| A6 | The summary reports `conditional_requests`, `cache_hits`, `cache_served_without_request`; `used_delta_same_window` equals last minus first inside one known quota window and resource, and is null across two windows, two resources or an unknown resource; `own_charged_after_first_response` counts the job's charged responses after its first, whether or not that first response was itself free. When one run mixes quota resources or windows, the two numbers are not comparable and the summary says so. **Open since round 4 (R4-B4).** | Attribution tests; none yet for a mixed run. |
| A7 | With the key at N, the hourly shape sleeps N×60 s **after** the local token lookup and before the first GitHub request. No sleep when the key is unset or 0, on a dry run, with GitHub out of scope, without `artifact_sync_days`, or when the token is missing. Values clamp to 0–30; non-numeric falls back to 0. A stored value that is not a finite number after conversion is refused rather than raised. **Open since round 4 (R4-S4).** | Orchestrator and config tests with `time.sleep` patched and the steps recorded in order; none yet for the non-finite case. |
| A8 | `rebalance github-quota-log` appends one JSON line per sample with `ts` and the `core`, `graphql`, `search` blocks; `--count` and `--interval` are honoured; the first sample is on stdout while the command still waits for the second; a missing token exits 2; a GitHub failure exits 1; a fresh interpreter that runs the command prints no job-summary line at exit. A sample with no resource blocks in it, or a transport failure, is reported as a failure. **Open since round 4 (R4-S5).** | CLI tests; streaming and exit are observed in subprocesses; none yet for those two failures. |
| A9 | Migration 0011 creates `github_http_cache` on a fresh database and from version 10, and a second run is a no-op. | Migration test in the GH-375 pattern. |
| A10 | Root suite green apart from four failures that predate this branch and are macOS-only: `tests/test_daily_issue_status.py` calls `os.waitid`, which macOS CPython does not have (`9fd0d49`, 2026-09-22); the same four pass on CI's Ubuntu. `ruff check` and `ruff format --check` clean; `mypy src/` clean; the five ratchets unchanged. | Gate receipts in the campaign folder: the base run, the branch run and the cause of the four (`root-tests-baseline.txt`, `root-tests.txt`, `root-tests-failures.txt`). |
| A11 | The Phase 0 spike classifies **PASS** against the live API, and its classifier gives PASS only for the frozen experiment's clean trace, FAIL only for an unusable validator, and INCONCLUSIVE for every tampering, including one that is well-formed but is not that experiment. | `spike.jsonl` and `spike.txt` in the campaign folder; classifier tests. **Open since round 4 (R4-B5):** no test yet ends the pass for validators on the baseline requests. |
| A12 | After deployment, the second scheduled run reports `conditional_requests` in the hundreds with `not_modified_requests` as the majority, and stored row counts unchanged, read with the labels freshness trade-off in view. **The trade-off is not yet written down (R4-S1).** | **Deployment check**, recorded on the PR after rollout; not a pre-merge gate. |
| A13 | Every command written in this document runs, and the rollback commands restore the defaults. The quota-log command's documented arguments go through the CLI's own parser, and the rollback test reads its commands from this text. **Open since round 4 (R4-B6).** | A test finds this document in `2-WORKING` or `3-COMPLETED` (so the post-merge move does not break it), extracts its commands and invokes them. Today the quota-log command is checked against the help text only, and the rollback test keeps its own copy. |
| A14 | The confirmed per-repo purge removes that repository's cached responses and reports them with its other counts. **New in round 4 (R4-B1); no test yet.** | The purge's existing test coverage, extended. |
| A15 | A 304 confirmation advances the stored server date, so a 200 that GitHub generated earlier cannot replace a copy that was confirmed later. **New in round 4 (R4-B3); no test yet.** | The store's ordering test, extended with a 304 followed by a delayed 200. |

## Preflight bet check

- **Assumption:** GitHub returns a strong ETag for the per-repo list endpoints and does not count a 304. If that is wrong, A11 fails before any code is relied on.
- **Assumption:** replaying yesterday's bytes is equivalent to re-fetching them. The list endpoints carry no run-specific fields; the sync's only per-run stamps are `fetched_at` and scan timestamps, which it sets itself.
- **Trade-off:** the first run after deployment fills the cache and saves nothing; the savings start with the next request to each warmed URL.
- **Failure mode:** a cache key that collided would replay the wrong body. Keys are exact URLs including the query string, and the predicate admits six list shapes.

## Risks

| Risk | Weight | Mitigation |
|---|---|---|
| A 304 replayed from a wrong or stale body | low | Keys are exact URLs; a 304 means byte-identical by HTTP semantics; an unusable body falls back to a plain GET. |
| Two refreshes race on one cache row | low | The 06:30 daily and 06:45 hourly jobs can overlap. A late 304 cannot refresh an entry it did not validate. A 200 GitHub generated before the held copy cannot replace it. |
| The cache table grows | low | Only six list shapes per repo are stored; bodies over 2 MiB are skipped. Nothing prunes; entries for repos that left the watched set stay, inert. |
| A device delay makes the hourly data up to 30 minutes staler | low | Opt-in per device; default 0; only the hourly narrow-window run waits. |
| Shared-counter delta misread as this job's spend | medium | Named `used_delta_same_window` and documented as the shared counter; `attempts` stays the job's own count. |
| A damaged settings file | low | The new setters read strictly and refuse to write; the operator is told the file is unreadable. |

## Post-merge and deployment checklist

Nothing here needs a launchd reload or a plist edit. The scheduled jobs run `refresh_index` from
the runtime checkout with `PYTHONPATH` pointing at its `src/`, so a fast-forward pull deploys the code.

1. **Before rolling out, record the baseline** on each device: the latest
   `github_http_job_summary` line from `temp/logs/github_sync_<date>.log` (attempts,
   `not_modified_requests`) and the row counts of `github_branches`, `github_labels`,
   `github_milestones` and `github_releases`.
2. **Merge** to `development` (squash). In the same move, move this doc to
   `PROJECT/3-COMPLETED` (the runbook test looks in both places, so nothing breaks) and mark
   the ledger row Completed, as the repo does after a merge.
3. **On each device's runtime checkout:** `git pull --ff-only origin development`, then confirm
   the new code is what runs there: `rebalance version` prints 0.108.0, `bash scripts/stack.sh
   status` still shows the job bound to that checkout, and `bash scripts/stack.sh drift` exits 0.
   No new dependencies were added, so the virtualenv needs nothing. Settings are stored per
   checkout, in its `temp/rbos.config`, so every `rebalance` command below means that checkout's
   own `.venv/bin/rebalance`: a value set from any other checkout never reaches the job.
4. **First refresh after the pull** (whichever runs first: a scheduled job or a manual one; any
   non-dry orchestrated refresh): it applies migration 0011 before its collectors run. The
   first GitHub pass fills the cache as each list answers. Expect `attempts` in line with today
   (about 700 on the reporting device) and `conditional_requests: 0`.
5. **Second hourly run:** expect `cache_served_without_request` near the number of watched
   repos (about 87), `conditional_requests` in the hundreds (about 450 on the reporting device:
   repo root, branches, releases, pulls and milestones), and `not_modified_requests` to be the
   majority of those on a quiet hour. The `issues` list stays unconditional (about 90 calls).
   Compare the four row counts with step 1: they must match.
6. **Stagger the devices.** Give each device a different value, for example
   `rebalance config set-github-sync-device-delay 0` on one,
   `rebalance config set-github-sync-device-delay 15` on the next,
   `rebalance config set-github-sync-device-delay 30` on the third. Confirm with
   `rebalance config get-github-sync-device-delay`. The next hourly run on each device picks it
   up; nothing to reload.
7. **When tracing a burst,** run `rebalance github-quota-log --interval 60 --count 0` in a
   terminal on one device and read `temp/logs/github_quota.jsonl`. It shows what GitHub reports;
   if a refusal lands on another window, read that response's own headers. Then compare each
   device's `used_delta_same_window` with `own_charged_after_first_response` for the same run
   (both in the summary's `rate_limit_headers`): on a quiet token they match, and a gap is
   another client or the undercount this issue calls its second defect.
8. **Record the after-numbers** on the issue and on the cross-project tracking issue: attempts,
   conditional requests, 304s, and the shared counter's drop across the `:45` window.
9. **Rollback.** Revert the merge commit. The cache table can stay; it is inert. Without a
   revert, `rebalance config set-github-sync-conditional-requests false` turns changes 1 and 2
   off (confirm with `rebalance config get-github-sync-conditional-requests`), and
   `rebalance config set-github-sync-device-delay 0` turns change 3 off.

## Follow-ups

- **Make the issues list cacheable.** It is about 90 of 700 calls. The pulls list already applies
  its cutoff client-side (`stop_updated_before`); doing the same for issues would give it a stable URL.
- **#62's remaining parts:** activity-tiered cadence and a pre-emptive pause when quota is low.
- **A durable timeline.** If the quota log proves useful, decide whether an existing frequent job
  should append a sample, rather than adding a LaunchAgent.
- **The second defect.** With `used_delta_same_window` on every device, compare each device's
  delta with its attempts in a quiet window. A gap that survives is a summary that cannot see
  some of its own calls.

## Rating

70 / 60 / 50 / 80 (priority, severity, appeal, effort-cheapness), provisional. Quota exhaustion
has stalled other projects' runs more than once this month; the change is small and contained.
