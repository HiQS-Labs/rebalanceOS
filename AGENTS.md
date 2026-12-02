## Working with the rebalance MCP server (Codex, Gemini, Claude, others)

> **Before building anything, check whether it already exists.** The four prior-art checks (open PRs on *both* repos, the roadmap ledger's In progress rows, a cross-package grep including `HiQS/` and `utils/3-eyes/`, and the full suite including the parts CI skips) are in [ROUTER.md](ROUTER.md) — canonical there, deliberately not restated here.

> **Before making any empirical claim — including "I tested it and it didn't help" — read [SOP.md](SOP.md).** Measurements that get cited must be published as a campaign in [`TESTS-RESULTS/`](./TESTS-RESULTS/); an unverifiable small test is worse than none.

> **`git log` does not reach this project's full history.** This repo's history begins **2026-08-16**; everything before that lives in the archived predecessor **[Hypercart-Dev-Tools/rebalance-OS](https://github.com/Hypercart-Dev-Tools/rebalance-OS)** (2026-03-28 → 2026-08-17, branch `development`). Blame, provenance, and "when did this change" questions must be answered there for anything older. Do **not** conclude a file "never existed" from this repo's history alone — that mistake has been made and published here once already ([#88](https://github.com/HiQS-Suite/rebalanceOS/issues/88)).
>
> The `PROJECT/` documents that CHANGELOG and ROADMAP reference but which were never migrated have since been recovered into **[`PROJECT/4-MISC/ARCHIVED-PREDECESSOR/`](PROJECT/4-MISC/ARCHIVED-PREDECESSOR/README.md)**. Read anything in there as history: a document's stated status describes the predecessor repo at archive time, **not** this repo today.


This repo **is** an MCP server. Every refresh and query path is exposed through MCP tools — do not scan the codebase for `rebalance ...` CLI commands or write ad-hoc shell pipelines. Reach for the tools first.

**CLIO history and HiQS activity lookup:** use the repository [CLIO skill](.agents/skills/clio/SKILL.md) for the configured SQLite reader and the `github_activity` authorship store, with optional Pulse/Daily summaries.

**CLIO capture code is upstream here:** `utils/clio-capture/` is CLIO's canonical source, published unchanged to HiQS-Labs/XYZ-CLIO. Edit it here first, and deploy it only through Skills Army HQ (see [utils/clio-capture/README.md](utils/clio-capture/README.md)).

**"Find my recent work" queries.** When the user asks to find, summarize, or locate recent work/activity (what they've been doing, which project touched X recently, etc.), use `ask()`, `get_next_actions()`, `hiqs_work_activity()` (alias: `github_balance()`), `peek_source()`, or `publish_pulse()` — not Spotlight (`mdfind`) or ad-hoc filesystem search. The MCP's SQLite index is purpose-built for this and stays current via `refresh_index`. Reserve Spotlight/`find` for pure disk-location questions the registry doesn't track (e.g. "where did this repo get moved to on disk").

> ### 🧭 Start here — the central orchestrator (the data-plane spine)
>
> Every data source — `vault`, `github`, `calendar`, `sleuth`, `email`, `semantic` — is registered as a `Collector` in **[src/rebalance/ingest/index_ops.py](src/rebalance/ingest/index_ops.py)** (`register_collector` / `COLLECTORS`). That registry **is** the central orchestrator of the system: `refresh_index`, `index_status`, and the daily-sync cron all dispatch through it, and adding a source is one `register_collector(...)` call — no edits to the dispatch chain. **To understand or extend this system, read `index_ops.py` first.**
>
> - **Setup / health / "why is X empty?"** → run `rebalance doctor` (it names the exact remediation, e.g. a missing calendar OAuth token → `scripts/setup_calendar_oauth.py`). Don't grep for setup scripts.
> - **Orientation** → [ARCHITECTURE.md](ARCHITECTURE.md) (Signal Sources table, Source→Table fanout, "Adding a New Source"). Read it at session start.
> - **`querier.py`** is the read-side orchestrator (retrieval + synthesis); `index_ops.py` is the source/refresh orchestrator. Both consume the same source set, and the standing direction is for `doctor`, the morning brief, and `querier` to all iterate that one registry — [`COLLECTORS` in index_ops.py](src/rebalance/ingest/index_ops.py) — rather than keep private source lists. (This used to link a `P1-MODULE-REGISTRY.md` plan doc; that file was never committed and does not exist in any commit, so the code is the reference.)

**Connection.** The repo ships two equivalent configs: [.vscode/mcp.json](.vscode/mcp.json) for VS Code agents and [.mcp.json](.mcp.json) at the repo root for tools that look there. Both launch `.venv/bin/python -m rebalance.mcp_server` over stdio with `REBALANCE_DB` set to the repo's `rebalance.db`.

**Single entry points (use these first):**

| Tool | When to call |
|---|---|
| `index_status()` | "Is the data fresh?" / "What's in the DB right now?" — read-only snapshot of every source + the unified semantic index, with drift indicators |
| `refresh_index(scope=[...], dry_run=?)` | "Refresh the local DB." `scope` accepts `vault` / `github` / `calendar` / `sleuth` / `semantic` / `all`. Always preview with `dry_run=True` first if scope includes `github` — that hits the GitHub API for every active project repo and can take minutes |
| `semantic_query(query, sources=[...], top_k=?)` | Cross-source vector search across the unified `semantic_documents` table |
| `list_watched_repos(since_days=?)` | Show the merged set of GitHub repos being monitored — project registry ∪ recent `github_activity` − ignored. Same set `refresh_index(scope=["github"])` syncs. Use this to debug coverage gaps |
| `publish_pulse(dry_run=?, push=?)` | Render today's + yesterday's activity into a markdown status page and publish it to a private pulse repo. Each row tagged by source (`claude-cloud` / `codex-cloud` / `lovable` / `local-vscode` / `human`) via `src/rebalance/ingest/agent_tags.py`. Reusable: every per-user value (`github_login`, `slack_user_id`, `pulse_target_path`, `pulse_filename`, `pulse_timezone`) lives in `temp/rbos.config` |

**On first interaction:** call `onboarding_status(vault_path)` to check setup state. If any steps are incomplete, walk the user through them in order. If you don't know the vault path, ask: "Where is your Obsidian vault? (absolute path)"

**Onboarding flow:**

1. **Check state:** `onboarding_status(vault_path)` — shows which steps are done/pending.
2. **GitHub PAT:** If `github_token_set` is false, ask the user for a PAT with `repo:read` scope. Call `setup_github_token(token)`. If it returns `valid: false`, ask for a corrected token.
3. **Discover projects:** Call `run_preflight(vault_path)`. Present results using friendly labels: "Most active" = `most_likely_active_projects` (last 14 days), "Semi-active" = `semi_active_projects` (15–30 days), "Dormant" = `dormant_projects` (31+ days), "Vault only" = `potential_projects`. If `github_error` is set, inform the user that GitHub discovery failed. Ask which to keep, remove, or merge. For each kept project, collect: short summary (2–3 sentences) and priority tier (1–5).
4. **Confirm:** Call `confirm_projects(projects, vault_path)`. Each project dict **must** include `status: "active"`. Minimum shape: `{name, status: "active", summary, repos: [], priority_tier: int, tags: []}`.
5. **Verify:** Call `list_projects()` to confirm projects are queryable.
6. **Initial refresh:** Call `refresh_index(scope=["all"])` to populate the SQLite knowledge base. Use `dry_run=True` first for a preview. After it completes, `hiqs_work_activity()` will return per-project HiQS work activity counts.

**Onboarding & project tools:**

| Tool | Purpose |
|---|---|
| `onboarding_status(vault_path)` | Check which setup steps are complete |
| `setup_github_token(token)` | Validate and store a GitHub PAT |
| `run_preflight(vault_path)` | Discover project candidates (read-only) |
| `confirm_projects(projects, vault_path)` | Write registry and sync to DB |
| `list_projects(status?)` | Query projects (default: active) |
| `hiqs_work_activity(since_days?)` | HiQS work activity per project (deprecated alias: `github_balance`; requires prior refresh) |
| `agent_session_activity(since_days?)` | Per-repo local agent-session activity by provider from the opt-in `t3_code` collector (metadata only; see MCP.md) |

**Targeted retrieval and synthesis:**

| Tool | Purpose |
|---|---|
| `search_vault(keyword, limit?)` | Full-text/keyword search over vault |
| `ask(query, since_days?, skip_synthesis?)` | Combined context + optional local LLM synthesis |
| `github_release_readiness(repo, milestone?)` | Milestone readiness inferred from local corpus |
| `github_close_candidates(repo)` | Issues likely closed by merged PRs |

**Key paths:**
- Registry: `{vault_path}/Projects/00-project-registry.md`
- Config: `temp/rbos.config` (gitignored, repo root)
- Database: resolved from `REBALANCE_DB` env var (set in `.vscode/mcp.json`)
- Architecture docs: `ARCHITECTURE.md`, `MCP.md`, `PROJECT/PDDA.md`

**Background refresh.** A launchd job (`com.rebalance-os.daily-sync`) runs [scripts/daily_sync.sh](scripts/daily_sync.sh) at 6:30 AM daily and on boot. The script invokes the same `refresh_index(scope=["all"])` orchestration, so the cron and the MCP tool share one code path. If the index looks stale, check `temp/logs/daily_sync_YYYY-MM-DD.log` before manually re-running.

**Hourly pulse publish.** A second launchd job (`com.rebalance-os.pulse-sync`) runs [scripts/pulse_sync.sh](scripts/pulse_sync.sh) on the hour, every hour from 6 AM to 11 PM local. It calls the same `publish_pulse()` orchestration the MCP tool exposes — render markdown, commit + push to the configured private pulse repo only when content actually changed. Logs in `temp/logs/pulse_sync_YYYY-MM-DD.log`. Install via `bash scripts/stack.sh install pulse-sync`. Public users wanting to reuse this only need to populate the pulse keys in their own `temp/rbos.config` and point at their own private clone.

**Source of truth for the orchestration:** [src/rebalance/ingest/index_ops.py](src/rebalance/ingest/index_ops.py). Only edit there if you need to change refresh behavior — the MCP wrappers in `src/rebalance/mcp/` (25 tools across 7 domain modules; `mcp_server.py` is a 5-line backward-compat shim) and `daily_sync.sh` are thin and should stay that way.

**Repo coverage.** `refresh_index(scope=["github"])` no longer requires every monitored repo to be in the active project registry. It auto-merges `project_repos ∪ activity_repos` (from `github_activity`, last 14 days; authorship only — commits, pushes, PRs — never issues, comments, reviews or stars, per `SOP.md` § 8) and skips `github_ignored_repos`. Use `list_watched_repos()` for the canonical view. The `refresh_index` orchestration and the `pulse` renderer both consume the same set, so a repo only has to appear once for everything downstream to see it.

**GitHub sync quota (GH-373).** The GitHub refresh fetches each watched repo's lists with conditional requests: it stores the ETag GitHub last returned and replays the stored body on a 304, so an unchanged list costs no quota and the `github_*` tables hold exactly what they would have held. A repo's labels list is served from that cache for a day before being revalidated (only a list that is provably one page — a page size of at most 100 was requested and the list is shorter; milestones keep revalidating, because release readiness reads them). When two refreshes overlap, the copy GitHub generated later (its `Date` header) is the one kept. Three device-local settings tune this, each with a `rebalance config get-/set-github-sync-…` pair: `github_sync_conditional_requests_enabled` (default on; the off switch), `github_sync_metadata_max_age_hours` (default 24) and `github_sync_device_delay_minutes` (default 0, at most 30) — the last makes the scheduled hourly refresh wait before its first GitHub request so devices sharing a quota stop starting in the same minute; no timer or plist is involved. `rebalance github-quota-log` samples the free `/rate_limit` endpoint into a timeline of what GitHub reports; an enforced refusal can be on another window (GH-59), so attribute a 403 by its own headers. Each run's `github_http_job_summary` line reports conditional requests, cache hits and `used_delta_same_window` — the shared counter's movement from the run's first response to its last, which is every client's, not this job's; on a quiet token it equals `own_charged_after_first_response`, carried in the same summary.

**Auto-promotion (GH-124).** `refresh_index(scope=["github"])` also auto-promotes a watched-but-unconfirmed repo into `project_registry` (as a `machine_owned` row, never overwriting a curated one) once the operator has authored `auto_promote_commit_threshold` commits to it (default 3; config in `config.py::get_auto_promote_config()`). So `list_projects()` can grow entries you never explicitly confirmed — check `custom_fields.provenance == "auto_promoted"` before assuming a project was hand-curated. Each promotion is surfaced non-silently: a `project_auto_promoted` event on `/auth-log` and a "New repo added" banner on the pulse dashboard's repo-activity chart.

**Deploy runtime folder.** Scheduled/launchd jobs are pinned to **one checkout**
(`SCHEDULER.md` § Runbook: plists bake in absolute paths, and `stack.sh up` refuses to
silently rebind one fleet to another clone). The recommended pattern is to keep that
checkout **separate from the one you develop in** — a second full clone of this repo,
its own `.venv`, updated deliberately (`git pull --ff-only origin development`) rather
than picking up whatever's checked out mid-edit in your dev tree. This is optional: a
solo operator running everything from one clone is fine, and `stack.sh status`'s
`BOUND TO` column always tells you which checkout is actually live regardless of which
pattern you use.

The conventional name for this second checkout's path is `REBALANCE_RUNTIME_DIR`
(documentation convention today, not yet consumed by `stack.sh` — it still derives
its target from whichever checkout you run `stack.sh up`/`install` from; see `SCHEDULER.md` § Shared mechanics for the current `{{REBALANCE_DIR}}`
templating). Record **your own** machine's actual path in your own gitignored
`temp/RUNTIME.md` (repo root, `/temp` is already ignored) — never in a tracked file,
since an absolute path leaks your local username/directory layout. `temp/RUNTIME.md`
is a personal note for quick reference only; `stack.sh status` is ground truth if the
two ever disagree. Same shape as `config/runtime.env` for 3-Eyes (`ROUTER.md` §
Routing hints) — gitignored-by-default, per-machine, silent no-op if absent.

## Communication & Documentation

- Precise, concise chat replies/updates: Short as possible, detailed enough.
- Reduce redundancy/duplication unless critical.
- New docs: High-level TOC at top; checklist + phased format; actionable items visible. Suggest Phase 0 technical spike (1-2h max) to validate assumptions/critical paths first.
- Do not create new MD/text files unless instructed or it is a new audit. Append to existing project docs.
- Add things to remember to MEMORY.md
- General workflow: 1-2 step ad-hoc requests to direct implementation. If 4-5 steps with multiple phases, write project MD file first.
- Slight pushback OK if security/maintainability/destructive risk ahead.

### Operator-facing naming: function over transport

When naming a subsystem in anything an operator reads (doctor output, dashboard
text, chat replies, issue titles, docs), use the **functional** name; keep the
implementation/transport name for code internals, launchd labels, and file
paths, mentioning it only in parentheses when debugging needs the handle.

| Function (operator-facing) | Transport / implementation (internals only) |
|---|---|
| **fleet check-in** — this device scanning its repos and reporting its heartbeat to the fleet | `git-pulse` (`com.user.git-pulse`, `experimental/git-pulse/`, the git-based sync repo) |
| **fleet rollup** (`fleet:*` doctor checks) — reading every device's check-in health | `pulse_health` / pulse collector YAMLs |

Say "the fleet check-in on this device", not "the git-pulse job" — the transport
may change; the function won't. New subsystems follow the same rule: pick the
operator name from what it does, never from how it ships.

## UI Design

- Layout follows the user's decision sequence, not the system's data structure.
- Label roles at the point of action — if the user must scroll or remember context to understand what a control does, the label is missing.
- Every repeated component (card, row, panel) must be self-describing without surrounding context.
- Design for how the user reads, not how the data is stored or fetched.
- Default to the most common action. If 80% of users will pick the same option, pre-select it — don't make the majority click what the system already knows.

## Code & Architecture

> For the *why* behind these rules, see [GUIDING-PRINCIPLES.md](GUIDING-PRINCIPLES.md).

- Code: DRY, SOLID; balance maintainability, performance, secure. Comply with framework security best practices.
- **Pre-flight Search Rule**: Before writing any new utility function or system layer, you MUST use `grep_search` or MCP `search_graph` to check if a similar function exists (e.g., date parsing, JSON handling). If it exists, import it. Do not duplicate it.
- **Centralization Rule**: All standard data formatting and OS-level operations (like datetime parsing, json dumping, git calls) must use `src/rebalance/lib/*` modules instead of creating local helper methods in the collector.
- **State Management**: Introduce FSM (Finite State Machine) if state transitions exceed 4 distinct states or more than one conditional branch per state. Document the state diagram in code comments, or in the owning `PROJECT/**` doc.
- **Contracts**: Designate single writer per contract/schema (API response shape, DB record structure, queue message format). Changes require review from contract owner; broadcast breaking changes immediately.
- **Pipelines**: One logical pipeline per data flow whenever possible. Avoid forking/rejoining; use filters, transforms, and side effects in sequence. If pipeline needs multiple paths, use conditional routing within single pipeline, not separate pipelines.
- **Collectors, sources & write paths** (see `PROJECT/2-WORKING/COLLECTOR-PATH-AND-PORTABILITY-AUDIT.md`):
  - **Classify before you register.** Every scope is exactly one of: raw source / derived scan / projection / export. Only raw sources are `all`-eligible; derived/projection/export attach as named stages, never as peers in the registry.
  - **One writer per table.** Only the `semantic` stage writes `semantic_documents`/`semantic_embeddings`; a source writes only its own raw tables. (This is the Contracts rule above, applied to the semantic tables.)
  - **Route user-facing writes through the orchestrator.** CLI, MCP, scheduler, and web write surfaces call `refresh_index` or one source-owned helper — never a leaf ingest function (`sync_*`, `ingest_*`, `embed_*`, `backfill_*`) directly.
  - **Use the shared resolvers** for any new runtime path (DB, secrets, auth/token, operator config). No `Path.home()` token paths, no `parents[N]` repo-root walks, no sibling-checkout assumptions.
  - **Obsidian/vault is optional output, not a control-plane dependency** — a refresh must succeed with no vault present.
  - **Name settings by what they are**, not the first feature that used them (e.g. `ask_self_scan_roots` → `repo_scan_roots`).
  - These are the **target contract**: the route-through-orchestrator and stage-owned-semantic rules bind *new* code; the audit owns migrating existing call sites. Enforce mechanically, not by prose — drift slipped past these same principles once already. Ship the contract tests (single-writer on the semantic tables, `all`-expansion, "no user-facing surface imports a leaf ingest fn") so a violation fails CI instead of accreting.
  - **Current scope taxonomy (Phase 1, 2026-06-10)** — canonical home until `ARCHITECTURE.md` is re-segmented (it's regenerated by ask-self ingest, so not durable yet):
    - **raw sources** (the `all` token): `vault`, `github`, `calendar`, `sleuth`, `email`. `figma` is a raw source but **opt-in** (needs PAT + file-key allowlist).
    - **derived scans:** `code`, `focus5`, `ask_self`.  **projection:** `semantic`.  **export:** `sync`.
    - **`all`** = raw sources only. **Default recipe** (no-scope `rebalance refresh` / `refresh_index(scope=None)`) = `all` + `code` + `semantic` + `sync`. Opt-in scopes (`figma`/`focus5`/`ask_self`) must be requested by name.

## Anti-Patterns to Avoid

- N+1 queries (e.g., loop API/DB calls; batch/paginate instead).
- Unpaginated API/DB calls (always use `per_page=100`, `page` iteration).
- Unbound DB queries (add `LIMIT 1000`, timeouts).
- Infinite loops/recursion without bounds.
- High-rate API bursts (respect GitHub 5000/hr PAT limits; sleep/retry).
- Hardcoding credentials or secrets in code or config files.
- Destructive operations without explicit confirmation or dry-run support.
- Counting one real-world entity twice because it has an alias, rename, mirror, fork, or casing variant. Canonicalise before aggregating, de-duplicate the store, and never let the de-dup test assert on zeros — see [`SOP.md` §6](SOP.md).
- If CI is repeatedly red or merges are stalling, follow the CI churn recovery SOP ([#293](https://github.com/HiQS-Labs/rebalanceOS/issues/293), linked from [`SOP.md` §9](SOP.md)) before patching failures one at a time.
- **Script and LaunchAgent Sprawl (GH-241)**: Never create ad-hoc `.sh` or `.py` files in `scripts/` or `utils/`, and never add new LaunchAgent plists. All operator CLI commands must be subcommands in `src/rebalance/cli/`, agent capabilities in `src/rebalance/mcp/`, and periodic tasks dispatched through the orchestrator (`src/rebalance/ingest/index_ops.py`). Any addition of `.py`, `.sh`, or `.swift` files under `scripts/` and `utils/`, or `*.plist.template` files is blocked mechanically by `utils/pdda/check_script_inventory.py --check` against `utils/pdda/script_inventory_baseline.json` in CI (non-template `.plist` files and `SCHEDULER.md` are governed by scheduler policy). Governance checkers and baselines live exclusively in `utils/pdda/check_*.py` and `utils/pdda/*_baseline.json`. Exemptions require a non-empty `SCRIPT-INVENTORY-OK: <reason>` pragma in the first 10 lines AND explicit registration in `script_inventory_baseline.json`'s `exemptions` list with operator review; non-exempt additions are strictly prohibited. Deletions ratchet downward permanently — deleting code counts as progress.

## Security & Credentials

- Do not store credentials, personal/project/client names, most emails in repo unless in confirmed gitignored `/temp/` or config folder. Double-check for leaks.
- Use environment variables or `.env` files (always gitignore `.env`). Never hardcode credentials.
- For production integrations, reference Vault, AWS Secrets Manager, or equivalent secret storage.
- Log credential usage (masked) to audit trail; log actual credential values only to secure, non-repository logs.
- Mask sensitive data in logs (credentials, tokens, email addresses).

## Destructive Operations

- Log all DELETE/DROP/TRUNCATE operations with timestamp, user, and target to `/logs/agent-audit.json`.
- Require explicit confirmation flag (e.g., `--confirm` or env var `CONFIRM_DESTRUCTIVE=true`) before executing.
- Support `--dry-run` mode when applicable; output what _would_ be deleted without executing.
- If operation affects >1000 rows/records, require additional confirmation or escalation.
- Pause and escalate if operation is blocked or validation fails; do not retry silently.

## Observability & Tests From Day One

- Every new service, plugin, or pipeline ships with structured logging, health checks, and at least one integration test before merging to main.
- Instrument first, optimize later. Add timing/counters to critical paths (DB queries, API calls, queue processing) at build time — retrofitting observability is 5x harder.
- Log with context: every log line should include enough to trace a request end-to-end (request ID, tenant/user ID, operation name). Avoid generic messages like "error occurred."
- Health check endpoints (`/healthz`, `wp-admin` heartbeat, cron verification) are not optional — they are part of the definition of done.
- Write the smoke test that proves the happy path works before writing any feature code. If you can't test it, you can't ship it.
- Alerts should be actionable. If a threshold fires, the runbook or next step should be obvious. No alert without a documented response.
- For WordPress/WooCommerce: hook into `query_monitor` data, log slow queries (>500ms), and monitor Action Scheduler queue depth from the start.
- Dashboards and log queries are deliverables, not afterthoughts. Include them in the PR or project doc alongside the code.

## Testing & Mock Harnesses

- Write tests _before_ integrating with external APIs. Use mock harnesses to simulate responses.
- Mock harnesses should cover: happy path, rate limits (429), timeouts (504), malformed responses, and auth failures (401/403).
- Store mock response fixtures in `/fixtures/` (JSON, YAML, or plaintext). Keep them realistic and versioned.
- Use conditional logic or env vars (`MOCK_MODE=true`) to toggle between real and mock backends without code changes.
- For external integrations (Shopify, WooCommerce, Meta Ads, GA4), create a mock server or HTTP interceptor (e.g., `nock` in Node, `responses` in Python, `http-mock` in Go).
- Test both sync and async paths separately; async errors (timeouts, retries) are common blindspots.
- Assert on side effects (logs, DB writes, queue messages) not just return values. Mock should verify agent behavior, not just response parsing.

## Versioning & Changelog

- There is no concept of "Unreleased." Every fix or feature gets a version bump at time of commit/merge.
- Use semver: MAJOR for breaking changes, MINOR for features, PATCH for fixes.
- Documentation-only changes do not increment version unless explicitly instructed.
- Changelog entries describe _what changed and why_ in plain language. Do not include project names, filenames, or folder paths in changelog entries — those belong in `4X4.md` or project docs, not the changelog.
- Format: `## [x.y.z] - YYYY-MM-DD` followed by `### Added`, `### Changed`, `### Fixed`, `### Removed` as applicable.

## Monitoring & Safety

- Audit deps weekly (`safety check`, Dependabot).
- Rate limit APIs; exponential backoff on 429s.

### 3-Eyes — DEFERRED (do not repair, do not operate)

**3-Eyes is stood down as of 2026-08-17 by operator decision. Do not spend effort on it.** It is not
this machine's sentinel any more, it is not run in CI, and its launchd jobs are unloaded and
`launchctl disable`d (persisted in the per-user override db, survives reboot). That disable is
the only thing keeping it off — a future `launchctl load -w` on its plists clears the disabled
bit and would silently reactivate it, so do not run that against the 3-Eyes plists. If you are
here because something pointed you at 3-Eyes, the correct action is to stop and do nothing.

This is a **pause, not a deletion**: `utils/3-eyes/` and its tests, registry, and lint entry all stay
in the tree so the decision stays reversible. Nothing about it needs fixing first.

**Do not:**
- fix its failing tests, reconcile its registry, or repair its `pause` or `skill-sync` behaviour
- re-add it to CI, or wire it into a health check, dashboard, or new code path
- build a replacement supervisor — that re-opens the same project under a new name

**Scheduled-job status now comes from launchd directly:** `launchctl list | grep rebalance`, plus the
per-job logs. That is a manual check, and the loss is real and accepted — see the parked note on the
supervision gap. The health check keeps a separate crash-loop diagnostic, which is **not** a
substitute supervisor and should not be described as one.

**Why it was deferred, so this is not relitigated:** it was the only source of CI failure on the
default branch; its `pause` does not stop a launchd job; one of its jobs rewrote deleted files every
120 s; and its own registry did not match what was actually loaded. An unreliable supervisor is worse
than none, because it manufactures confidence. Independently reviewed by two models on 2026-08-17,
both reaching the same conclusion.

**To resume** (only on an explicit operator decision): re-add `utils/3-eyes/tests` to the CI test
line, restore the registry/dashboard CI step, `launchctl bootstrap` the three agents, and restore the
machine-local overlay files noted in `PARKED/`.

## Phase 0 Technical Spikes

- When proposing phased work, include Phase 0 spike (1–2h max) to validate critical assumptions.
- Phase 0 should test: API availability, DB connectivity, performance baseline, and blocking dependencies.
- If Phase 0 surfaces blockers or contradicts assumptions, pause and escalate; do not proceed to Phase 1.
- Document Phase 0 findings in spike report before committing to later phases.

---

## Known MCP tool gaps (as of 2026-06-02)

Observed in a real session where the MCP surface was unavailable and CLI/SQLite fallbacks were used. Record here so future agents know what to work around or fix.

| # | Gap | Impact | Owner action |
|---|-----|--------|--------------|
| 1 | **Runtime/docs sync** — AGENTS.md says "use MCP tools first" but the MCP server may not be callable at session start | Agent wastes time on MCP calls before falling back to CLI | Add a session-start connectivity check; verify tool list is live before instructing agents to prefer it |
| 2 | **`semantic_query()` has no time filter** — no `since_days`, `updated_after`, or `updated_before` | Date-bounded investigations require raw SQL fallback | Add time filter to `semantic_query` MCP tool and underlying query in `src/rebalance/ingest/db/semantic.py` |
| 3 | **`semantic_query()` weak filtering** — no `repo`, exact/keyword mode, or source metadata filter | Noisy recall for short/ambiguous terms | Add `repo`, `mode` (semantic/keyword), and `source` filter params |
| 4 | **CLI `semantic-query` hides `updated_at`** — returned by query, stripped from output | Slows triage; requires raw SQL to see timestamps | Expose `updated_at` in the CLI table output |
| 5 | ⚠️ **SECURITY: live API key surfaced in semantic results** — a vault note containing a live credential was indexed and returned by `semantic_query` | Key exposure via any agent that can call the tool | Add pre-embed redaction (strip key-shaped patterns) in `note_ingester.py` and/or a vault note exclusion mechanism (frontmatter `index: false` or path exclusion). **Fix before next vault ingest.** |

---

## Agent rulebooks (read before editing generated docs)

Some generated artifacts in this repo ship with placeholder prose that any agent
(Claude Code, Codex, Copilot, Gemini) is expected to fill in. Each has an
authoritative rulebook that should be read first.

| Artifact | Rulebook | Notes |
|---|---|---|
| Git Pulse Executive Recap (`reports/YYYY-MM-*.md`) | [experimental/git-pulse/EXEC-SUMMARY.md](experimental/git-pulse/EXEC-SUMMARY.md) | Claude Code skill `git-pulse-exec-recap` via `.claude/skills/` |
| Git Pulse Team Recap (`team-reports/YYYY-MM-*.md`) | [experimental/git-pulse/TEAM-EXEC-SUMMARY.md](experimental/git-pulse/TEAM-EXEC-SUMMARY.md) | Claude Code skill `git-pulse-team-recap` via `.claude/skills/` |

The generated recap itself carries the same pointer in its top-of-file instructions block, so agents that open the file directly will also find the rulebook without needing this index.
