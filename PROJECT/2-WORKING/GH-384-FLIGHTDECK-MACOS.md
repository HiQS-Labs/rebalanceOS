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
| Built and signed the app. Verified WebKit, zoom, synthetic Pulse/Haiku, startup errors, and shutdown. | Final independent review and qualification. |

## Scope

Ship a Finder-launchable Flightdeck app alongside Focus 5 Float. Embed the existing timeline in WKWebView. Start the Rebalance-owned copy of the existing Python backend as a loopback child on an OS-assigned port. Preserve timeline controls, T3 and CLIO readers, Rebalance SQLite enrichment, Git Pulse favorites and standalone summaries, and the user-installed Claude Code CLI. Add Command-plus, Command-minus and Command-zero. Forge retirement is tracked separately after the replacement and callers are verified.


## Recon and implementation plan

The existing Forge prototype is the transfer source. Include the local follow-ups for arc membership, the shared lock and host checks, and self-contained stories, which are newer than Forge PR #1802. Both repositories use AGPLv3. The new RebalanceOS app owns the transferred runtime and assets. The optional Forge-only releases connector is beyond the app's native start path. Retain the existing read-only T3, CLIO, and Rebalance readers, story keys, loopback origin checks, and Pulse publication lock. Older stories keep their cache keys and format compatibility. Forge's overview and Paperclip preview are migration concerns tracked separately.

1. Transfer the existing backend and timeline as app resources, omit the optional Forge work-status adapter, and keep the existing backend API. Add an opt-in line on stdout with the bound OS-assigned port after binding. Verify that missing or invalid backend startup never displays a guessed URL.
2. Add a small SwiftPM app with a normal window, an embedded WKWebView, and the View menu with Command-plus, Command-minus and Command-zero. Use the Focus 5 executable lookup pattern for Python and Claude Code and keep the server as a child of the app. Poll the server output for its actual port, cancel owned process on quit, restrict embedded navigation to its loopback origin and route explicit external HTTP(S) links to the default browser. Keep the web app and story generation scoped to loopback with existing protections. At backend startup use the existing `rebalance.lib.git_ops.read_collector_config` and `collector_clone` to read the enrolled device and clone without shell evaluation. Explicit Flightdeck environment/config overrides retain precedence. Without a valid fleet enrollment the timeline opens read-only and explains that Pulse writes are unavailable. Existing Rebalance SQLite and CLIO defaults remain available.
3. Stage and sign a local .app using the Focus 5 package pattern. Verify a real app launch on the packaged route and an adjacent controlled failure path, plus syntax/static checks, existing Flightdeck deterministic fixture behavior, required Rebalance tests, doctor, and PDDA. Verify against the prior condition that Finder cannot launch Flightdeck as an app. Use a clean Finder-style environment and a synthetic collector config with a nondefault directory and no Flightdeck Pulse overrides. Verify favorite and story persistence there, plus read-only mode for absent enrollment. Check each zoom binding and that quit releases its dynamically allocated port. Use synthetic inputs for an end-to-end story write and cache read; never write a smoke artifact into live Pulse.

The new bundle can be removed independently and existing Forge entry points continue serving during migration. No new scheduler, data collector, or credential store. The moving parts are the app launch boundary and resource layout; Git Pulse retains its existing writer. Source issue recurrence was checked across recent Flightdeck searches in both repositories; no matching Rebalance app issue was found and recurrence is unknown. Rating 55/30/50/68 reflects the requested workflow improvement, low failure consequence, neutral appeal, and reuse of the validated app backend.

## QA gates

- Plan and final independent Codex review on the committed candidates.
- Native bundle build and launch, timeline navigation and zoom behavior, synthetic backend checks, Rebalance qualification on the approved revision.


## Forge cutover

The separate Forge inventory traced the overview route, Paperclip preview, and
active documentation. Cutover follows validation of this app. Verify Forge
overview and the optional Paperclip demo/live callers separately. Both
Paperclip paths import the Forge Flightdeck handler. Then update
`web/flightdeck/README.md`, `addons/paperclip-dashboard/README.md` and the
interface reference in Forge GH-1000. Keep the historical mockups and evidence.
The active work and compatibility constraints are linked from Forge GH-1704.
