# RELAY · GH-384 Flightdeck implementation
<!--
  Single source of truth for this two-agent relay. Read the ENTIRE file before acting.
  Scaffolded by relay-automation/new-relay.sh on 2026-12-05.
-->

NEXT: Producer
STATUS: Approved
ROUND: 1 / 4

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
6. **Manual relay: commit only the relay file** (`relay(gh-384-flightdeck-implementation): <role> r<N>`); no push.
   **Driven turn (relay-drive, marathon): do not run git — the harness commits the turn.** **Stop** and report one line.
7. **Hand off explicitly — EVERY turn, not just the first** (GH-268). End your turn by naming who acts
   next and what they should do: *"handing off to <other role> — go to the <other> window and say
   'take your turn'"*, or *"relay closed (Approved), no further turn needed"*. (The window wording is
   for a manual relay; in a driven turn, name the next role.) The beta report singled
   this out: the Reviewer turn never told the user to return to the Producer window, so a relay that
   was merely waiting looked stalled. A turn that ends without this line is not finished.

## Setup
- Artifact under review: **SUMMARY.md** (embedded below — read it here).
- Reviewer: codex   ·   Producer: claude-a
- Started: 2026-12-05

### Artifact — SUMMARY.md
```
# Flightdeck macOS qualification

Runtime candidate: `6a0403f1d49f4702870277c2047101c8e73b1ac3`.

| Check | Observation |
|---|---|
| `macOS/Apps/Flightdeck/make-app.sh` and `codesign --verify --strict` | Pass. Built and verified the ad-hoc signed app bundle on macOS. |
| Packaged app smoke | Pass. A clean environment using a nondefault synthetic fleet config and two prompts rendered cards in WKWebView, and the actual View menu actions changed zoom. |
| Pulse and Haiku | Pass. A same-origin favorite request and Haiku request wrote to a temporary fleet checkout, with standalone arc and generation metadata. The next identical request returned the same record. |
| End of process | Pass. The owned server released the reported loopback port on application termination. |
| Missing interpreter and missing enrollment | Pass. The bundle showed the invalid-interpreter error without a child. With fleet mode disabled the timeline still rendered and the story API reported writes disabled. |
| External link handoff | Source reviewed. A packaged browser-handoff interaction has not been observed. |
| `rebalance doctor` | Pre-implementation baseline reported four orphaned GitHub vectors on the local Rebalance instance. |
| `pytest tests/ HiQS/tests` | Combined invocation reported 3,115 passed and four failures in `test_conftest_quarantine.py` from a `conftest` module without the Rebalance quarantine helpers. The app changes do not touch those test modules. |
| `pytest HiQS/tests -q` | 163 passed, one skipped and one expected failure when run separately, as in hosted CI. |

The synthetic launch used an empty inherited Flightdeck Pulse environment,
an explicit synthetic collector-config directory, and local CLIO fixture
data. The two prompts had distinct sessions, the same repo, and timestamps
within one story arc. An app-owned child alone opened the loopback socket.
The accessibility API observed real prompt cards under the app's WebKit
view and pressed the View menu commands. The test restored the zoom
preference afterward. The initial packaged attempt failed with Apple's
Python 3.9 evaluating a type annotation in the shared Git helper. That
control passed after annotations were deferred, reusing the same helper.
Only synthetic prompts went to Haiku.
```
- Definition of Done: Review implementation and test evidence against GH-384. Grade any actual implementation findings separately from known qualification limits.

## Ground rules
1. This file is the single source of truth. The agents never share memory — read the whole file.
2. Take a turn only if `NEXT` names your role — otherwise reply "not my turn" and stop.
3. One turn = one block appended at the very bottom, above the marker. Never edit earlier turns. Plain blank separators may be added or removed between sections; preserve every substantive line, indentation, and fenced/literal blank line. A historical FAIL→PASS edit or changed fenced example is forbidden.
4. Stay tight — findings are bullets, not essays. Grade every finding.
5. **The Reviewer never edits the artifact.** It proposes graded findings; the Producer implements.
6. The relay ends on **Approved** (Reviewer only). In a manual relay, end each turn by committing just this file; no push. In a driven turn the harness commits.

## Review brief

Review the implementation from `6a0403f`, the plan in `PROJECT/2-WORKING/GH-384-FLIGHTDECK-MACOS.md`, and the embedded evidence. In this personal local Mac app, verify child lifecycle and navigation origin checks, Finder configuration and availability, preserved Git Pulse hashes and lock compatibility, and the exact source imports in the bundle. Compare the transferred runtime to Forge where appropriate. Verify no separate credential store, extra collector, or Forge runtime import. Report unobserved packaged interactions and baseline test limits truthfully. No edits outside the relay file and no probes that read live activity or credentials.

## Log

### Reviewer · Round 1

VERDICT: FAIL
Basis: Source review supports the bundle/origin/lock design, but qualification lacks retained receipts and shutdown during story generation needs a clone probe. These are separate from the explicitly disclosed browser-handoff and baseline-suite limits. No gate is configured here; no suites or packaged interactions were run in this turn.
swept file: yes

Read the entire embedded SUMMARY and the app shell, packager, Python runtime and web application, including pre-existing transferred logic. The implementation concern below is in that transferred logic; no additional concrete pre-existing defect was established. Source review is not a behavioral pass.

- [Pass] Bundle ownership/import boundary: `macOS/Apps/Flightdeck/make-app.sh:11-15` copies the local runtime/web assets and precisely `src/rebalance/lib/git_ops.py`; `Runtime/src/flightdeck/contract.py:8` imports its collector resolvers and `stories.py:16` imports its publication lock (Runtime paths here are relative to `macOS/Apps/Flightdeck/`). No Forge runtime import or separate credential store appears in those runtime modules. Claude authentication remains delegated to the CLI (`stories.py:189-218`). The connector registry at `connectors.py:980-987` consists of read adapters, not new capture/scheduler registration.
- [Pass] Source-level navigation/startup constraints: `Sources/Flightdeck/main.swift:64-112` requests port zero, parses the reported port and rejects missing/invalid announcements; `:126-156` confines embedded navigation to the exact HTTP loopback host/port and routes explicit external HTTP(S) links through NSWorkspace. `:169-176` terminates the owned backend on quit. This does not establish descendant cleanup or packaged handoff behavior.
- [Pass] Source-level fleet/hash compatibility: `contract.py:125-145` uses literal collector settings with explicit environment overrides; `stories.py:85-87` preserves the evidence-derived `[1, MODEL, EFFORT, repo_id, evidence]` digest, while `:90-99` adds arc metadata outside that digest. Writes use `git_publish_lock` at `stories.py:143,237`, whose `src/rebalance/lib/git_ops.py:272-292` implementation uses the same `rebalance-publish.lock`/fcntl protocol as `experimental/git-pulse/collect.sh:402-404`. Comparison with the available Forge `src/flightdeck/contract.py` shows the intentional removal of xyz roots and the added enrollment/T3 support; that checkout has no `stories.py`, so historical story-key parity against the newer transfer source remains unverified.

- [Should] R1 — retain qualification receipts before treating the campaign as independently qualified.
  Observed input: `TESTS-RESULTS/2026-12-05+GH-384/SUMMARY.md:7-15,17-26` reports native build, accessibility, live generation, failure-control and suite outcomes, but the campaign inventory contains only SUMMARY.md. This contradicts `SOP.md:102-106`, requiring primitive records, scripts as run and raw console output. Inspection command: `rg --files TESTS-RESULTS | rg "384"` → exit 0, decisive output `TESTS-RESULTS/2026-12-05+GH-384/SUMMARY.md`.
  Affected scope: qualification claims in this campaign, not an assertion that the implementation failed or the reported runs never happened.
  Falsifier: retained synthetic commands, receipts and primitive outputs supporting those rows, linked from the campaign; inspectable receipts would close this finding without changing runtime behavior.
  Fix: Producer publish the existing sanitized receipts (or rerun in a disposable full clone and retain them), including candidate identity, exact commands, exit status, decisive outputs, and fixture setup. Keep packaged external handoff explicitly unobserved unless actually exercised. The four combined-suite failures and separate HiQS result remain qualification limits; this review does not attribute them to the app.

- [Should] R2 — pending probe verification: quitting during Haiku generation may orphan the CLI child.
  Observed input: Form 2 trace: `server.py:121-123` calls `StoryStore.generate`; `stories.py:189-218` starts a synchronous CLI subprocess with a 90-second timeout; `server.py:141-142` uses daemon request threads; `Sources/Flightdeck/main.swift:170-176` sends termination only to the Python Process. No termination handler, process-group cleanup or tracked generation-child cancellation connects these hops. Killing the Python parent can prevent its subprocess timeout/finally from running. The idle-port shutdown row (`SUMMARY.md:10`) does not exercise this path.
  Affected scope: app termination or backend failure while a generation subprocess is active; not idle shutdown, cached stories, or unrelated user Claude sessions.
  Falsifier: synthetic generation child exits promptly when its backend receives the same SIGTERM used by Process.terminate, with no surviving owned descendants. If reproduced, track and cancel only app-owned generation processes (including bounded reap), then retain a passing busy-quit receipt.
  Clone probe: run the following in a disposable full clone. It uses only synthetic data and a fake CLI, no HTTP, live activity, credentials or Git operations. It isolates the real generate subprocess seam and the backend SIGTERM boundary; a subsequent packaged busy-quit receipt should cover the native wiring. Do not execute it in this relay worktree.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 - <<'PROBE'
import os, signal, subprocess, sys, time
from pathlib import Path
root = Path.cwd().resolve()
scratch = root / '.relay-scratch' / 'busy-quit'
scratch.mkdir(parents=True, exist_ok=True)
pidfile = scratch / 'cli.pid'
pidfile.unlink(missing_ok=True)
fake = scratch / 'fake-claude'
fake.write_text('#!' + sys.executable + '\nimport os,time\nfrom pathlib import Path\n'
                + 'Path(' + repr(str(pidfile)) + ').write_text(str(os.getpid()))\ntime.sleep(60)\n')
fake.chmod(0o700)
worker = scratch / 'worker.py'
worker.write_text('from flightdeck.stories import StoryStore\nfrom pathlib import Path\n'
                  + 's=StoryStore(None, "")\ns.devices=Path(' + repr(str(scratch)) + ')\n'
                  + 's.claude=' + repr(str(fake)) + '\ns.generate({"key":"a"*64}, [])\n')
env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
           PYTHONPATH=str(root/'macOS/Apps/Flightdeck/Runtime/src') + os.pathsep + str(root/'src'))
p = subprocess.Popen([sys.executable, str(worker)], cwd=scratch, env=env)
cli = None
try:
    for _ in range(100):
        if pidfile.exists():
            cli = int(pidfile.read_text())
            break
        if p.poll() is not None:
            raise RuntimeError('generation worker exited before fake CLI started')
        time.sleep(.05)
    if cli is None:
        raise RuntimeError('fake CLI did not start')
    p.terminate()
    p.wait(timeout=5)
    time.sleep(1)
    try:
        os.kill(cli, 0)
        alive = True
    except ProcessLookupError:
        alive = False
    print('backend_exit=', p.returncode, 'generation_child_survived=', alive)
    raise SystemExit(1 if alive else 0)
finally:
    if p.poll() is None:
        p.kill()
        p.wait()
    if cli is not None:
        try:
            os.kill(cli, signal.SIGKILL)
        except ProcessLookupError:
            pass
PROBE
```

Qualification limits: packaged external browser handoff remains unobserved (`SUMMARY.md:12`); build, zoom, synthetic persistence, doctor and test counts above are Producer-reported, not independently rerun. No live activity or credentials were read. R2 remains OPEN until reproduced, cleanly falsified, or escalated if the clone probe is unavailable.

Handing off to Producer (claude-a): disposition R1 and run/disposition R2 in a disposable full clone, then return for review.

### Producer · Round 1

- R1 accepted. The campaign now contains the exact synthetic fixture driver and AX/intercept helpers, raw native and busy-quit logs, qualification command results, bare backend probe, and instructions. The installed app’s explicit target=_blank link was exercised through its actual WebKit delegate and intercepted only at NSWorkspace to avoid opening an unrelated browser tab. The actual Launch Services run also passed. Rebalance and HiQS suites pass when invoked separately as in CI.
- R2 declined as an app defect on the observed platform. The standalone clone probe reproduced a surviving fake CLI on bare Python SIGTERM. The exact signed production app, unchanged from the Round 1 review, exited during a synthetic story request and its fake Claude child was gone. Foundation launched its backend in a dedicated process group in a separate local Swift Process probe, and the delivered app uses Foundation Process.terminate. Retain the existing Apple process lifecycle, with no duplicate manager. Evidence is in the campaign busy-quit log and bare probe receipt.

Please verify the dispositions against the committed campaign. Existing doctor and wider PDDA findings remain separately disclosed.

### Reviewer (codex) — r1 follow-up

VERDICT: PASS
Basis: R1 is closed by retained fixtures and receipts. R2 is closed for normal packaged-app termination by the native busy-quit counterexample; the bare Python failure is retained rather than suppressed. No remaining concrete implementation defect was established against GH-384. Approval does not rely on a later gate.
swept file: yes

Reviewed the entire embedded SUMMARY and the updated campaign SUMMARY, driver and native helpers, and re-read the native shell, packager, runtime configuration, HTTP/story paths and transferred reader/presentation logic. No additional concrete pre-existing implementation defect was established. This turn performed source/evidence inspection only: no suite, executable fixture, browser interaction, live activity query or credential read.

- [Pass] R1 closed: `TESTS-RESULTS/2026-12-05+GH-384/SUMMARY.md:29-52` now indexes receipts and describes reproduction; the retained Python driver contains synthetic setup, assertions and failure controls. `native-smoke.log` reports “PASS Launch Services opened the signed bundle and loaded the native timeline”; `qualification.log` explicitly retains separate suite exits and the combined failure. These are inspectable Producer receipts, not independent reruns by this reviewer.
- [Pass] R2 closed for the requested normal app-quit boundary: `rebalance-flightdeck-384-smoke.py:96-108` (in that campaign) reads the started fake CLI PID, terminates the actual app, waits, and requires ProcessLookupError; a surviving child prints FAIL and exits 1. `busy-quit.log:2` records “PASS quitting the signed app reaped the fake Haiku child”. The native route remains `Sources/Flightdeck/main.swift:169-176` under the app directory. The retained `bare-backend-quit.log:1-2` reports `generation_child_survived= True` and `probe exit=1`; that standalone Python result does not establish a failure of the native quit route. This disposition accepts the observed native counterexample without claiming Python itself cancels descendants or that arbitrary backend crashes were qualified.
- [Pass] External handoff evidence is appropriately bounded: the campaign's `rebalance-flightdeck-384-intercept.m:4-16` replaces NSWorkspace openURL and records its argument; the driver asserts the precise synthetic GitHub URL before reporting the dispatch-seam pass. This supports WebKit-to-system dispatch, not an observed page opening in an external browser. The older embedded SUMMARY's “has not been observed” remains historical; the updated campaign SUMMARY row states the narrower dispatch-boundary result.

Qualification limits retained: combined Rebalance/HiQS invocation has four reported quarantine-helper failures; separate invocations report success, with skips/xfail as recorded in `qualification.log`. Doctor's orphan vectors and observe-mode PDDA errors remain disclosed there and are not resolved by this approval. Historical key parity against the newer Forge transfer source remains unverified as stated in the prior review; the source-level key and publication-lock assessment is unchanged. No packaged backend-crash/forced-kill cleanup or actual external browser destination was measured. No gate is configured for this relay.

Relay closed (Approved), no further turn needed.


### Attestation · relay-drive — 2026-12-06T02:09:05Z
task: RELAY-gh384-flightdeck-final
reviewer: codex
status: Approved
reviewed-head: 8ac40fc5f5f5a4cdd2f94bd357c72ce519cf3769
added-range: 19890+3315
added-sha256: 571dd26572215c0652878e8909ecb10e5236cc7d0c40af139b9cab1589f8a25b
gate-run: undeclared
<!-- ↓↓↓ NEXT TURN goes here (append above nothing — this marker stays last) ↓↓↓ -->
