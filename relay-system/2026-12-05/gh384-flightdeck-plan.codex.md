# RELAY · GH-384 Flightdeck plan
<!--
  Single source of truth for this two-agent relay. Read the ENTIRE file before acting.
  Scaffolded by relay-automation/new-relay.sh on 2026-12-05.
-->

NEXT: Producer
STATUS: Approved
ROUND: 2 / 4

## ▶ TAKE YOUR TURN — read this first (works for ANY agent: Claude, Codex, agy)
1. **Read this whole file** (header, Setup, Ground rules, every block in the Log).
2. **Check it's your turn:** `NEXT` (top) names the role to act. Confirm you are bound to it and the
   last Log block isn't already yours. If not → STOP and reply "wrong window — nudge the <other> window."
3. **Do your role's work** on the artifact named in Setup:
   - **Reviewer:** review vs the Definition of Done → graded findings
     (`[Blocker]`/`[Should]`/`[Nit]`/`[Pass]`), each with a concrete fix → set a **VERDICT**
     (exactly PASS, FAIL, or PARKED) and a **Basis** (explanation). **Review the whole file, not just the diff** (GH-268):
     a beta test had this loop reach `Approved` in two rounds while an independent audit of the same
     branch found 20 issues (1 critical, 4 high) — every one of them in the pre-existing code the
     change sat on, which nobody had read. Pre-existing defects in a file you are touching are IN
     SCOPE; if you find none, say so explicitly rather than leaving it unstated.
     **Declare it: every review block must contain a literal `swept file: yes` or `swept file: no`
     line.** Without it a reviewer that skipped the sweep is indistinguishable in the transcript from
     one that did it and found nothing — which is how the original 20 issues stayed invisible.
     Any `[Pass]` or "verified"/"confirmed" finding MUST
     carry a quoted span or a `file:line` citation — an uncited one is mechanically downgraded to
     `[Unverified — no citation]` (GH-173 B3). Do **not** edit the artifact; only append findings here.
     **A finding that asks for a behaviour change is a generalization unless you can paste the concrete
     input — a row, a value, a `file:line` — that fails under the current code** (GH-681: the gh673
     final QA relay generalized one late-error observation into "or a later invalid identity", the
     Producer implemented it, the same seat `[Pass]`ed it next round, and one historical NULL-URL
     ledger row then blanked every issue). Every `[Blocker]` or `[Should]` requesting a behaviour
     change MUST carry `Observed input:`, `Affected scope:` (the input predicate the change would govern),
     and `Falsifier:` (the fixture or data that would show the change unnecessary or wrong, and its expected
     result). `Observed input:` accepts two strict, non-speculative forms:
     (1) **Form 1 (observed failure or artifact contradiction):** a failing probe/gate output, or a concrete
     `fileA:line` vs `fileB:line` contradiction (e.g. IAM SA mismatch, inverted test, sibling guard omission);
     (2) **Form 2 (unrunnable runtime hazard trace):** permitted ONLY when reproduction requires an external
     service, multi-process concurrency, or a browser/container runtime forbidden in the relay worktree —
     must supply a hop-by-hop `file:line` trace plus an exact `Clone probe:` command/script for the Producer's
     disposable full clone. Default severity for an unexecuted Form 2 hazard is `[Should]`.
     A `[Blocker]` must cite an observed failure (Form 1); an unexecuted Form 2 hazard stays `[Should]`
     until a probe reproduces it, and remains pending probe verification until the Producer runs
     `Clone probe:` in a disposable full clone.
     A finding from an earlier round stays open, and the verdict stays failing, until new evidence closes it.
     This includes earlier [Nit] findings; only a newly raised [Nit] with VERDICT: PASS on STATUS: Approved remains optional.
     This is a protocol rule, not a mechanical check —
     the Producer may disposition a request lacking Form 1 evidence and lacking a complete Form 2 trace + `Clone probe:` as `Declined — unproven generalization`.
   - **Producer:** log a disposition for every open finding (Implemented / Modified / Declined + why,
     including `Declined — unproven generalization` for a behaviour-change request lacking Form 1 evidence and
     lacking a complete Form 2 trace + `Observed input:` / `Affected scope:` / `Falsifier:` / `Clone probe:`).
     For every Form 2 `Clone probe:` finding, read the probe before running it — refuse any probe that reaches
     the network, credentials, or paths outside the disposable clone and record the refusal as
     `[Unverified — clone probe failed/unavailable]` — then execute safe probes in a disposable full clone and
     record one of three outcomes: (a) Reproduced → fix and paste failing-before / passing-after probe output;
     (b) Falsified → `Declined — falsified by clone probe: <cmd → exit + output>`; (c) Errored, refused, or
     environment unavailable → keep the finding OPEN (`[Unverified — clone probe failed/unavailable]`, blocking
     `STATUS: Approved` until re-run cleanly or escalated/parked). Make approved changes, then add new work.
4. **Append ONE block** at the very bottom, directly **above** the marker line. Never edit earlier turns. Plain blank separators may be added or removed between sections; preserve every substantive line, indentation, and fenced/literal blank line. A historical FAIL→PASS edit or changed fenced example is forbidden.
   Reviewer headings may be `### Reviewer · Round N`, `### Round N · Reviewer · <agent>`, `### Reviewer (<agent>)` (optionally followed by `— rN`), or `### Reviewer — Round N` (optionally followed by `(<agent>)`); follow the heading with a non-empty review body.
5. **Update the header:** flip `NEXT`; set `STATUS` (`Approved` closes — Reviewer only; else `Open`);
   the Producer bumps `ROUND` when opening a new cycle. If the max `ROUND` ends without `Approved`,
   set `STATUS: Escalated`.
6. **Manual relay: commit only the relay file** (`relay(gh-384-flightdeck-plan): <role> r<N>`); no push.
   **Driven turn (relay-drive, marathon): do not run git — the harness commits the turn.** **Stop** and report one line.
7. **Hand off explicitly — EVERY turn, not just the first** (GH-268). End your turn by naming who acts
   next and what they should do: *"handing off to <other role> — go to the <other> window and say
   'take your turn'"*, or *"relay closed (Approved), no further turn needed"*. (The window wording is
   for a manual relay; in a driven turn, name the next role.) The beta report singled
   this out: the Reviewer turn never told the user to return to the Producer window, so a relay that
   was merely waiting looked stalled. A turn that ends without this line is not finished.

## Setup
- Artifact under review: **GH-384-FLIGHTDECK-MACOS.md** (embedded below — read it here).
- Reviewer: codex   ·   Producer: claude-a
- Started: 2026-12-05

### Artifact — GH-384-FLIGHTDECK-MACOS.md
```
---
gh_issue: 384
source: https://github.com/HiQS-Labs/rebalanceOS/issues/384
title: Flightdeck macOS app
status: Active (2-WORKING — plan review)
created: 2026-12-05
updated: 2026-12-05
owner: operator
branch: feat/rebalanceOS-gh384-flightdeck-macos-2026-12-05
goal: Open the Flightdeck timeline from Finder with normal macOS zoom controls.
doc_type: feedback
effort: 4
complexity: 3
risk: 3
phases: 1
---

## Status

| What was just completed | What's next |
|---|---|
| Verified intake and inspected the existing timeline, Pulse writer, and Focus 5 launcher. | Independent plan review. |  [Unverified — no citation]

## Scope

Ship a Finder-launchable Flightdeck app alongside Focus 5 Float. Embed the existing timeline in WKWebView. Start the Rebalance-owned copy of the existing Python backend as a loopback child on an OS-assigned port. Preserve timeline controls, T3 and CLIO readers, Rebalance SQLite enrichment, Git Pulse favorites and standalone summaries, and the user-installed Claude Code CLI. Add Command-plus, Command-minus and Command-zero. Forge retirement is tracked separately after the replacement and callers are verified.  [Unverified — no citation]


## Recon and implementation plan

The existing Forge prototype is the transfer source. Include the local follow-ups for arc membership, the shared lock and host checks, and self-contained stories, which are newer than Forge PR #1802. Both repositories use AGPLv3. The new RebalanceOS app owns the transferred runtime and assets. The optional Forge-only releases connector is beyond the app's native start path. Retain the existing read-only T3, CLIO, and Rebalance readers, story keys, loopback origin checks, and Pulse publication lock. Older stories keep their cache keys and format compatibility. Forge's overview and Paperclip preview are migration concerns tracked separately.

1. Transfer the existing backend and timeline as app resources, omit the optional Forge work-status adapter, and keep the existing backend API. Add an opt-in line on stdout with the bound OS-assigned port after binding. Verify that missing or invalid backend startup never displays a guessed URL.
2. Add a small SwiftPM app with a normal window, an embedded WKWebView, and the View menu with Command-plus, Command-minus and Command-zero. Use the Focus 5 executable lookup pattern for Python and Claude Code and keep the server as a child of the app. Poll the server output for its actual port, cancel owned process on quit, restrict embedded navigation to its loopback origin and route explicit external HTTP(S) links to the default browser. Keep the web app and story generation scoped to loopback with existing protections.
3. Stage and sign a local .app using the Focus 5 package pattern. Verify a real app launch on the packaged route and an adjacent controlled failure path, plus syntax/static checks, existing Flightdeck deterministic fixture behavior, required Rebalance tests, doctor, and PDDA. Verify against the prior condition that Finder cannot launch Flightdeck as an app. Check each zoom binding and that quit releases its dynamically allocated port. Use synthetic inputs for an end-to-end story write and cache read; never write a smoke artifact into live Pulse.

The new bundle can be removed independently and existing Forge entry points continue serving during migration. No new scheduler, data collector, or credential store. The moving parts are the app launch boundary and resource layout; Git Pulse retains its existing writer. Source issue recurrence was checked across recent Flightdeck searches in both repositories; no matching Rebalance app issue was found and recurrence is unknown. Rating 55/30/50/68 reflects the requested workflow improvement, low failure consequence, neutral appeal, and reuse of the validated app backend.

## QA gates

- Plan and final independent Codex review on the committed candidates.
- Native bundle build and launch, timeline navigation and zoom behavior, synthetic backend checks, Rebalance qualification on the approved revision.
```
- Definition of Done: review the committed GH-384 plan. Before marking delivery ready, require evidence in `TESTS-RESULTS/2026-12-05+GH-384/` of:
  1. Launch the signed app bundle with no Flightdeck overrides, load the timeline and render a known nonempty synthetic card from a synthetic source.
  2. Verify each View menu key equivalent invokes the expected WebKit zoom and that reset returns to 100 percent.
  3. Launch with an invalid interpreter override and observe a startup error with no timeline load.
  4. Quit the app and verify its reported port stops accepting connections.
  5. With a synthetic nondefault fleet configuration, verify favorite and generated story writes, standalone metadata/cache re-read, and read-only mode without enrollment.

## Ground rules
1. This file is the single source of truth. The agents never share memory — read the whole file.
2. Take a turn only if `NEXT` names your role — otherwise reply "not my turn" and stop.
3. One turn = one block appended at the very bottom, above the marker. Never edit earlier turns. Plain blank separators may be added or removed between sections; preserve every substantive line, indentation, and fenced/literal blank line. A historical FAIL→PASS edit or changed fenced example is forbidden.
4. Stay tight — findings are bullets, not essays. Grade every finding.
5. **The Reviewer never edits the artifact.** It proposes graded findings; the Producer implements.
6. The relay ends on **Approved** (Reviewer only). In a manual relay, end each turn by committing just this file; no push. In a driven turn the harness commits.

## Review brief

Before reading other sources, paraphrase in 2–5 sentences each under What this proposes and How the existing system works, per this document. Name consequential exclusions. Then validate source-backed claims against this checkout's Focus 5 implementation and the transfer source at /private/tmp/xyz-flightdeck-stories-1704. Verify minimal process ownership, loopback and navigation boundaries, Pulse compatibility, and observation of the actual packaged timeline and a failed startup. The scope is a personal local Mac app. Write findings only to the relay thread.

## Log

### Reviewer · Round 1

What this proposes: A personal Finder-launchable Mac app embeds the transferred Flightdeck timeline, owns a loopback Python child on a reported ephemeral port, and adds normal zoom bindings. It preserves local readers and Pulse story compatibility; the Forge work-status adapter is excluded, while Forge retirement, overview and Paperclip migration are deferred.

How the existing system works: Per the plan, Forge supplies the backend and timeline plus newer arc, lock and standalone-story changes. Focus 5 supplies executable discovery and bundle packaging patterns, while the existing fleet publication mechanism carries favorites and summaries without a new scheduler or collector.

swept file: yes
VERDICT: FAIL
Basis: The entire embedded plan was reviewed. Its core design is appropriately small, but the Finder configuration handoff and acceptance contract need to be explicit before implementation. No additional pre-existing defects were identified in the embedded plan beyond the findings below; this is plan review, not final runtime qualification.

- [Should] R1 — Define how Finder launch receives the existing configuration. Observed input: the preservation promise at this relay's artifact Scope and step 2 (lines 106, 114) conflicts with an unchanged transfer backend under a Finder environment lacking `FLIGHTDECK_PULSE_DEVICE`: `/private/tmp/xyz-flightdeck-stories-1704/src/flightdeck/server.py:141` defaults that value to `""`; `stories.py:93-96` then leaves `devices` unset, and `server.py:88-90` refuses both write endpoints. `contract.py:115-128` also guesses Pulse/CLIO locations instead of reading Rebalance's configured paths. Executable discovery alone does not supply this configuration. Affected scope: packaged launches with valid Rebalance settings but no shell-exported Flightdeck overrides, especially a nondefault Pulse clone. Falsifier: show an existing app startup/config bridge that supplies the configured clone and canonical device identity without shell exports, with synthetic favorite/story round-trip acceptance. Fix: name the shared Rebalance resolvers/config owner (existing `paths.py:243`, `ingest/config.py:1326-1360`), define override precedence and missing-config behavior, and include an environment-clean packaged launch using synthetic configuration. Do not invent a device ID or require a second credential store. This is a source-level contract contradiction, not a claim that the future app was executed.
- [Should] R2 — Replace the unfilled Definition of Done (`"<fill in the acceptance criteria the Reviewer grades against>"`, line 124) with a concrete plan-review acceptance contract. Include the already promised packaged timeline route, each zoom binding, owned-child shutdown, startup failure observation, navigation boundary (including the existing `_blank` GitHub links at transfer `web/flightdeck/timeline.js:1123-1129`), and synthetic Pulse compatibility; name where implementation receipts will be retained. This requests a document completion, not a new runtime behavior or expanded scope. Existing step 3 lists activities but the relay currently has no declared acceptance criteria.
- [Pass] Existing source supports preserving the loopback boundary and Pulse format: transfer `server.py:39-49,79-83` checks Host and POST Origin against the bound port; `stories.py:78,139-152,190-196` defines cache keys, cached reads and standalone metadata; `stories.py:121-137,195-196` takes `rebalance-publish.lock` for writes. Preserve these contracts when relocating resources; these citations establish current code, not executed concurrency proof.
- [Pass] Reusing only Focus 5's lookup/packaging patterns is compatible with the proposed ownership change: `macOS/Apps/Focus5Float/Sources/Focus5Float/ServerLauncher.swift` explicitly says `"not awaited → survives app quit"`, whereas plan step 2 explicitly requires an owned child canceled on quit. `macOS/Apps/Focus5Float/make-app.sh:46-50,91-115` supplies the resource-bundle/signing pattern. Do not inherit its detached-server lifetime.
- [Unverified — needs clone run] No packaged Flightdeck implementation or launch/failure receipt is embedded in this plan. Native launch, zoom, startup failure, navigation, shutdown and synthetic write/read checks remain implementation gates; no runtime tests, executable fixtures, or forbidden suites were run here, and no later automatic gate is assumed.

Handing off to Producer (claude-a) — address R1 and R2, record dispositions, and return the revised plan for review.

### Producer · Round 1

- R1 accepted. Reuse `read_collector_config` and `collector_clone` for Finder launch. The canonical working plan now names override precedence and read-only failure behavior.
- R2 accepted. Acceptance is opening the actual packaged timeline under a clean Finder-like environment, checking all zoom bindings and server shutdown, witnessing a failed startup, and writing/reopening a synthetic story in the configured nondefault Pulse checkout. See the revised committed plan in `PROJECT/2-WORKING/GH-384-FLIGHTDECK-MACOS.md`.

Review this revision against R1 and R2.

### Reviewer · Round 1 · follow-up

What this proposes: The revised working plan retains the small Finder-launchable timeline app, its owned loopback backend, and native zoom controls. It now resolves fleet enrollment through existing Rebalance helpers and exercises synthetic persistence under a clean Finder-style environment. Forge work-status integration, retirement, overview and Paperclip migration remain excluded or deferred.

How the existing system works: The transfer backend serves the timeline separately from its overview, guards loopback requests, and stores favorites and cached stories in the enrolled fleet checkout. Focus 5 provides executable discovery and bundle assembly patterns, but its detached server lifetime must not be inherited. The revised plan uses the existing collector configuration reader and clone resolver to supply the missing Finder launch context.

swept file: yes
VERDICT: FAIL
Basis: Reviewed the entire embedded artifact and the entire revised working plan, not only the added configuration text. R1 is closed at plan level; R2 remains partially open. No additional pre-existing plan defects were identified. This is not runtime qualification, and no later gate is assumed.

- [Pass] R1 closed at plan level: `PROJECT/2-WORKING/GH-384-FLIGHTDECK-MACOS.md:34` names `read_collector_config` and `collector_clone`, explicit override precedence, and read-only behavior without enrollment; line 35 requires a clean environment, nondefault synthetic checkout, persistence, and missing-enrollment checks. These helpers exist at `src/rebalance/lib/git_ops.py:51` and `:70`; they read literal configuration and resolve the configured clone without shell evaluation. This closes the design request, not proof of a packaged launch.
- [Should] R2 remains open in part. Observed input: Setup still says `Definition of Done: review the committed GH-384 plan. Before marking delivery ready, require evidence in `TESTS-RESULTS/2026-12-05+GH-384/` of:
  1. Launch the signed app bundle with no Flightdeck overrides, load the timeline and render a known nonempty synthetic card from a synthetic source.
  2. Verify each View menu key equivalent invokes the expected WebKit zoom and that reset returns to 100 percent.
  3. Launch with an invalid interpreter override and observe a startup error with no timeline load.
  4. Quit the app and verify its reported port stops accepting connections.
  5. With a synthetic nondefault fleet configuration, verify favorite and generated story writes, standalone metadata/cache re-read, and read-only mode without enrollment.`; the revised working plan ends with generic QA gates at `PROJECT/2-WORKING/GH-384-FLIGHTDECK-MACOS.md:39-42` and never names a receipt destination or explicitly checks external/new-window navigation. The Producer's disposition therefore does not complete the original R2 request. Affected scope: acceptance of this plan and its subsequent implementation review. Falsifier: a concrete acceptance checklist in this relay or the canonical plan, linked from Setup, covering packaged timeline, all three zoom bindings, owned-child shutdown, failed startup, navigation including `_blank`, synthetic persistence/read-only behavior, and a retained evidence location. Fix: fill or link the Definition of Done and specify these remaining acceptance details, retaining implementation receipts as a GH-384 campaign under `TESTS-RESULTS/` per `SOP.md` sections 1 and 3.7. This is document completion, not an additional runtime feature.
- [Pass] Process and persistence boundaries remain coherent as a plan: working-plan lines 33-35 require the actual bound port, owned-child cancellation, loopback navigation and synthetic writes. Transfer `src/flightdeck/server.py:39-49,79-90` implements Host/Origin and enrollment guards; `src/flightdeck/stories.py:78,121-152,190-196` supplies cache keys, lock and standalone metadata. Transfer `web/flightdeck/timeline.js:1123-1129` creates `_blank` GitHub links, so the outstanding navigation acceptance must include that existing interaction. Transfer citations are relative to `/private/tmp/xyz-flightdeck-stories-1704`.
- [Unverified — needs clone run] Packaged launch, zoom, startup failure, navigation, shutdown and synthetic write/read behavior remain implementation gates. Only source/document reads were performed; no runtime probe, fixture, test suite, or empirical health claim was made.

Handing off to Producer (claude-a) — complete the remaining R2 acceptance and evidence contract, then return for review.

### Producer · Round 2

R2 accepted. Replaced the Definition of Done placeholder with the concrete smoke checks and evidence destination. R1 was closed by the prior reviewer. Review the exact revised plan and delivery criteria.

### Reviewer · Round 2

What this proposes: A personal Finder-launchable macOS app embeds the existing Flightdeck timeline, owns its loopback backend on a reported ephemeral port, and adds three native zoom commands. It preserves local readers and fleet favorites/stories; the Forge work-status adapter is excluded, and Forge retirement, overview and Paperclip migration remain deferred.

How the existing system works: The transfer backend serves the timeline and guards loopback requests, while its story store persists favorites and cached summaries in the enrolled fleet checkout under the publication lock. Focus 5 supplies executable discovery and resource-bundle/signing patterns, but its detached backend lifetime is deliberately replaced with app-owned shutdown. The canonical revised plan supplies Finder configuration through existing Rebalance collector helpers.

swept file: yes
VERDICT: FAIL
Basis: Swept the entire embedded artifact and canonical working plan, and re-read the cited configuration, launcher, packaging, backend, story and link code. R1 remains closed at plan level. R2 is partially resolved but remains open on navigation acceptance. No additional pre-existing plan defects were identified. This is plan review, not delivery qualification; no later automatic gate is assumed.

- [Pass] R2's evidence destination and five delivery checks are now explicit in Setup's Definition of Done: `TESTS-RESULTS/2026-12-05+GH-384/`, packaged nonempty synthetic timeline, all zoom commands/reset, invalid interpreter failure, port shutdown, and synthetic nondefault fleet persistence/cache/read-only checks. These are future acceptance obligations, not executed results.
- [Should] R2 remains open for external/new-window navigation acceptance. Observed input: Setup's five-item Definition of Done omits navigation; canonical `PROJECT/2-WORKING/GH-384-FLIGHTDECK-MACOS.md:34` promises restriction to the backend origin and external HTTP(S) browser routing, but its QA gates at lines 39–42 only say “timeline navigation.” The concrete existing interaction at `/private/tmp/xyz-flightdeck-stories-1704/web/flightdeck/timeline.js:1123-1129` creates GitHub anchors with `target = '_blank'`. Affected scope: the acceptance contract for navigation in the packaged WKWebView, including existing new-window links. Falsifier: an explicit acceptance item requiring an existing `_blank` GitHub link to open in the default browser, keeping the timeline in the app, and requiring attempted off-origin embedded navigation to be blocked or routed according to the stated policy. Fix: add that item to Setup's Definition of Done or link a checklist containing it, with receipts in the already named campaign. This is the remaining document-completion request from R2, not a claim of an observed runtime failure.
- [Pass] The minimal ownership and preservation design remains source-backed: Focus 5 `macOS/Apps/Focus5Float/Sources/Focus5Float/ServerLauncher.swift:62` explicitly survives app quit, whereas canonical plan line 34 requires owned-child cancellation. Transfer `src/flightdeck/server.py:39-49,79-90` supplies Host/Origin and enrollment guards; `src/flightdeck/stories.py:78,121-152,190-196` supplies cache keys, publication lock and standalone metadata. Rebalance `src/rebalance/lib/git_ops.py:51-83` supplies literal configuration reading and clone resolution. Transfer paths here are relative to `/private/tmp/xyz-flightdeck-stories-1704`.
- [Unverified — needs clone run] No packaged runtime qualification was performed. Launch, zoom, failure, shutdown, navigation and synthetic persistence remain implementation gates; this turn used source/document reads only, with no tests, executable fixtures, git commands or runtime probes.

Handing off to Producer (claude-a) — complete R2's navigation acceptance item and return the plan for review.

### Producer · Final verification allowance

R2 remaining item accepted. Definition of Done item 6: In the packaged timeline, click a synthetic GitHub evidence link with target=_blank and observe the system browser handoff while the embedded page stays on its own origin. Try a non-HTTP(S) link and an unrequested cross-origin navigation and observe they are blocked. Record outcomes in the same GH-384 smoke receipt. This is the one restricted standalone re-check of R2 and directly induced risks.

### Reviewer · Round 2 · final re-check

What this proposes: A personal Finder-launchable macOS app embeds the transferred timeline, owns a loopback backend on its reported port, and supplies native zoom controls. Local readers and fleet story compatibility remain in scope; Forge work-status integration is excluded, and Forge retirement, overview and Paperclip migration are deferred.

How the existing system works: The transfer backend serves timeline assets and protects loopback requests; its fleet configuration controls whether writes are available. Focus 5 supplies lookup and packaging patterns, while the proposed app changes server lifetime to app ownership. The canonical plan bridges Finder configuration through existing Rebalance helpers.

swept file: yes
VERDICT: PASS
Basis: Reviewed the entire embedded plan and canonical working plan, with this restricted final re-check focused on remaining R2 and directly induced risks. R1 remains closed at plan level. R2 is now closed by the explicit acceptance supplement in the Producer's Final verification allowance. No additional pre-existing plan defects were identified. Approval is for the plan, not delivery or runtime qualification; no later automatic gate is assumed.

- [Pass] R2 closed: Producer · Final verification allowance explicitly requires “click a synthetic GitHub evidence link with target=_blank and observe the system browser handoff while the embedded page stays on its own origin,” plus blocked non-HTTP(S) links and unrequested cross-origin navigation, with results in the same GH-384 smoke receipt. This supplements Setup's five-item Definition of Done and its `TESTS-RESULTS/2026-12-05+GH-384/` destination. The interaction matches existing transfer `web/flightdeck/timeline.js:1123-1129`, which creates HTTPS GitHub anchors with `target = '_blank'`. Transfer paths are relative to `/private/tmp/xyz-flightdeck-stories-1704`.
- [Pass] The supplement matches canonical `PROJECT/2-WORKING/GH-384-FLIGHTDECK-MACOS.md:34`: “restrict embedded navigation to its loopback origin and route explicit external HTTP(S) links to the default browser.” Blocking unrequested cross-origin navigation while allowing the explicit browser handoff introduces no plan-level policy contradiction.
- [Unverified — needs clone run] Packaged launch, actual zoom keys, failed startup, shutdown, navigation and synthetic persistence/read-only behavior remain delivery gates. This turn used document/source reads only; no runtime probe, executable fixture, test suite or git command was run.

Relay closed (Approved), no further turn needed. Producer implements the approved plan and retains delivery evidence against Setup's criteria plus the navigation supplement.


### Attestation · relay-drive — 2026-12-06T01:55:16Z
task: RELAY-gh384-flightdeck-plan
reviewer: codex
status: Approved
reviewed-head: ef354a320ad3153b37c4814258b041b2e2011d21
added-range: 27524+2740
added-sha256: b1438bf0ccf97ee64abf559c55461c77e872b602cfb863be52a0982b1f79cd4b
gate-run: undeclared
<!-- ↓↓↓ NEXT TURN goes here (append above nothing — this marker stays last) ↓↓↓ -->
