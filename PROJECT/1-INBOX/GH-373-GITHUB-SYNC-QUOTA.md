---
gh_issue: 373
source: https://github.com/HiQS-Labs/rebalanceOS/issues/373
title: "GH-373 github-sync exhausts the hourly limit: a fixed per-repo sweep with zero conditional requests"
status: "Proposed (1-INBOX — not yet active)"
created: 2026-11-30
updated: 2026-11-30
owner: noel
doc_type: bugfix
goal: >
  Cut what the hourly GitHub sync spends on the shared REST quota without changing what it
  stores: conditional requests on the per-repo list calls, labels and milestones off the
  hourly wire, a per-device start delay, and a quota recorder.
effort: 2
complexity: 2
risk: 2
phases: 1
ratings_provisional: true
related:
  - https://github.com/HiQS-Labs/rebalanceOS/issues/62
  - "GH-148 (incremental github-sync, slice 1)"
  - "noelsaw1/noels-cross-project-tasks#113 (burst tracking)"
---

# GH-373 — GitHub sync quota: conditional requests, hourly metadata, device stagger, quota log

## Why

The hourly `github-sync` job is a fixed sweep: for every watched repo it fetches the repo
root, branches, labels, milestones, releases, pulls and the recent issues window, every hour,
as full responses. On the device that reported this issue each run made 637–705 requests over
88 repos with `not_modified_requests: 0`, and several devices fire in the same minute against
one shared quota. The earlier fix for the triggering repo (the ignore list) does not change
that per-repo cost.

## Asks

1. **Conditional requests.** The HTTP client already sends `If-None-Match` when given an ETag
   and already counts 304s, but nothing persists ETags and no caller passes one. Store them
   and replay the cached body on 304, so unchanged list calls stop costing quota.
2. **Labels and milestones off the hourly wire.** Serve them from the cache for a day and
   revalidate daily. Their tables are rebuilt on every sync, so a cached body must still be
   replayed; skipping the data would empty them.
3. **Stagger devices.** An optional per-device start delay for the scheduled hourly run, set in
   device-local config, following the fleet collector's in-job device-delay pattern rather than
   a new timer.
4. **A quota recorder.** A CLI command that samples the free rate-limit endpoint, plus the
   shared counter's change across a run in the existing job summary, so a burst has a timeline.

Related: #62 proposed the conditional requests and its plumbing landed; GH-59's doc asks for the
premise to be re-measured against real response headers before it is relied on.
