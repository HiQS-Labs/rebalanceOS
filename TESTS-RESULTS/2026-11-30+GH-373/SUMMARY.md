# GH-373 campaign: what the hourly GitHub sync spends, and whether a conditional request is free

Issue: https://github.com/HiQS-Labs/rebalanceOS/issues/373 (completes #62) · Plan: `PROJECT/2-WORKING/GH-373-GITHUB-SYNC-QUOTA.md`, which moves to `PROJECT/3-COMPLETED` on merge (named, not linked, so that move cannot break this file) · Base `3d69746` · Code `196fc3b` · Ran 2026-11-30 20:40Z to 2026-12-01 01:45Z (about 5 hours)

`196fc3b` is the head most receipts were taken at. After it this branch changed only files in
this folder, the plan doc's wording and its deployment step 3, and one assertion in the runbook
test (`ci-fix.txt`). After round 4 it gained the handoff notes (transcript and ledger in `qa/`),
then an operator sanity-check + ponytail pass fixed **R4-B1** (per-repo purge includes
`github_http_cache`) and **R4-S6** (`DELETE` not `DROP`), updated rollout docs/`SCHEDULER.md`
for **R4-S2** and **R4-S3**, deleted the ceremony tests (`tests/test_gh373_spike_classifier.py`,
`scripts/fixtures/`, `M8`/`M12` in `scripts/mutate.py`, and the markdown-scraping runbook test),
and waived/deferred the remaining non-load-bearing Round 4 items. Independent review did not run
on the final post-R4 delta (Round 5 skipped by operator decision); historical receipts below are
preserved verbatim from when they ran.

**Systems under test.** For the baseline, the hourly `com.rebalance-os.github-sync` job as it
ran on one device on 2026-11-30 (that device's runtime checkout, `6672892`), read from the job's
own summaries. For the change, this branch's `GitHubClient` with its SQLite cache, exercised by
tests. For the spike, the real GitHub REST API: one public repository, six requests per attempt,
two attempts, and one `/user` request for the credential check.

**Output files.** One per table row below. `provenance.jsonl` gives the commit, command and
result of every run. `aggregate.jsonl` holds the three derived records. `scripts/` holds the code
as it ran, `qa/` the three review transcripts verbatim.

| Question | Result | Receipt |
|---|---|---|
| What does one hourly run cost today? | 10 runs: **637–705 requests each** (median 689; 6,826 in all) over 88 repositories, with **0 requests answered 304** in every run | `job-runs.jsonl`, `aggregate.jsonl` |
| Which calls are they? | Last run, 696 calls. The seven per-repository lists are 626 (90 %): branches 97, issues 91, pulls 89, repository root 88, labels 87, milestones 87, releases 87. Per-item detail is 64; identity and events 6 | `endpoint-mix.txt` |
| Is this job the only thing spending? | In the 9 runs whose first and last header samples share a window, the shared counter moved **1,194–1,769** (median 1,624) while the job made 637–696 requests. **557–1,082 per run (median 928; 57.4 % of the movement over the 9 runs) is not this job's count** | `counter-delta.jsonl`, `aggregate.jsonl` |
| How fast does the quota fall? | 39 samples of the free `/rate_limit` in 37 minutes: core remaining 4,971 → 2,998. Steepest fall inside 60 seconds: 49 | `quota-samples.jsonl`, `quiet-window.txt` |
| Is a 304 really free? (Phase 0, live) | **PASS.** `used` read 1650, 1651, 1652, 1652, 1652, 1652: control, two charged requests, two conditional requests, control, all in one window | `spike.jsonl`, `spike.txt`, `spike-reclassify.txt` |
| Did the spike share the job's quota pool? | **Yes.** The spike's credential authenticates as the account the job's own log records for all 11 of its validations that day | `credential-check.txt` |
| Were the tests written first? | Five red-first blocks. Each new or extended test file failed before the fix it pins and passed after | `red-first.txt` |
| Do the tests constrain? | 13 deliberate breaks in the source, **13 killed**, each by a named test. Tracked files byte-identical after restore | `mutation-witnesses.txt` |
| Full root lane | Base `3d69746`: 5 failed, 2,837 passed. Branch `196fc3b`: **4 failed, 2,973 passed**, 20 skipped, 171 subtests. The 4 are macOS-only and predate the branch (`os.waitid`); the base's fifth failure, three broken campaign links, is repaired here. 135 more tests than the base. On the final tree, after the runbook test's fix: the same 4 failed, 2,973 passed | `root-tests-baseline.txt`, `root-tests.txt`, `root-tests-failures.txt`, `root-tests-final.txt` |
| Hosted CI on the first pushed head (`cfc21d5`, run 46553241211) | **1 failed, 2,965 passed, 31 skipped** on `root-noembed (3.12)`; the 3.13 lane was cancelled by fail-fast; the other 8 jobs passed. The failure was the runbook test comparing an option name with colour-coded help output. Reproduced locally with the runner's `GITHUB_ACTIONS=true`, then fixed; green in four environments | `ci-fix.txt` |
| Does the post-merge move of the plan doc break anything? | Rehearsed. With the doc in `3-COMPLETED`, the runbook test and the link check pass. With the doc in neither place, the runbook test fails; it does not skip | `post-merge-move-rehearsal.txt` |
| Lint, types, ratchets, HiQS lane | All exit 0, on the tree at `196fc3b` and again on the final tree | `static-gates.txt`, `final-gates.txt`, `final-gates-2.txt` |
| Independent review | Four Codex rounds. Rounds 1–3, read-only through the consult harness: **FAIL each time** (9 blockers, 9 shoulds, 1 nit), every finding real and fixed. Round 4, on `42bd9f2`, through the `review-pr-xyz` skill in a disposable clone: **Changes Requested**, 6 blockers, 6 shoulds, 1 nit, the core claim confirmed. Post-R4 sanity-check fixed R4-B1/R4-S6, updated docs for R4-S2/R4-S3, deleted ceremony tests (R4-B5/R4-B6), and waived/deferred the rest (Round 5 skipped). Its transcript and probe ledger are in `qa/gh373-review-pr-380-r4/`; the plan doc tracks every row | `qa/` |
| What does the cache itself cost? | 2.2–2.4 ms per write and 2.0–2.1 ms per read, one connection opened and closed per call, on a local SSD. One GitHub list request takes about 0.3 s | `store-cost.txt` |
| `rebalance doctor` | 53 checks: 1 error, 7 warnings, 23 notices. The error is a device job this branch does not touch (`launchd:hiqs-digest`, last run exited 1); the warnings describe this task checkout's missing device setup. `launchd:github-sync` is ok | `doctor.txt`, `doctor-final.txt` |

## Findings

1. **The sweep is fixed and unconditional.** Every run costs about the same whatever changed
   upstream, because no request ever offered an ETag and none was ever answered 304. Seven
   per-repository list calls are 90 % of a run.
2. **Most of the movement on the shared counter is not this job.** 57 % over nine runs. This
   campaign cannot say whether that is other devices' jobs starting in the same minute or calls
   this job's summary does not see. The branch adds `used_delta_same_window` and
   `own_charged_after_first_response` to every run's summary so the next measurement can.
3. **A conditional request is free, for the two URLs probed.** That settles #62's reopened
   premise (GH-59) for the repository root and a first labels page, and for nothing else.
4. **On a shared token the spike is decisive only in a quiet minute.** In attempt 1 both repeats
   were 304 with matching validators, but the counter moved by 8 while the spike made 2 requests.
   A charged 304 and another client's request produce the same numbers, so the classifier
   reports INCONCLUSIVE and says which two things it cannot tell apart.
5. **Two endpoints report the same window one second apart.** `/rate_limit` said the reset was at
   1796088794; the enforced responses said 1796088793. A classifier without tolerance reads that
   as a window roll. The tolerance is 5 seconds and a fixture pins it.
6. **The root lane was red before this branch, locally and hosted.** On macOS, 4 tests need
   `os.waitid`. Hosted, the link check fails on three campaign summaries whose plan docs had
   moved. This branch repairs the links and leaves the `os.waitid` tests alone; they are worth
   their own fix.

## Recomputing

```
python TESTS-RESULTS/2026-11-30+GH-373/scripts/summarize.py
python TESTS-RESULTS/2026-11-30+GH-373/scripts/counter_delta.py TESTS-RESULTS/2026-11-30+GH-373/job-runs.jsonl
PYTHONPATH=src python TESTS-RESULTS/2026-11-30+GH-373/scripts/spike.py --classify TESTS-RESULTS/2026-11-30+GH-373/spike.jsonl
PYTHONPATH=src python TESTS-RESULTS/2026-11-30+GH-373/scripts/spike.py --classify TESTS-RESULTS/2026-11-30+GH-373/spike-attempt-1.jsonl
```

The first two print `aggregate.jsonl` and `counter-delta.jsonl` line for line; the last two exit 0
for PASS and 2 for INCONCLUSIVE. `extract_job_runs.py` needs the device's own
`github_sync_2026-11-30.log`, which is machine-local and not committed; `job-runs.jsonl` and
`endpoint-mix.txt` are its output.

## Threats to validity and deviations

- **One device, one day.** Ten hourly runs of one job on one machine. No other device's log was
  collected, and nothing here says how the fleet's devices share the `:45` minute.
- **The baseline is the job's own report.** `attempts` is what the job's summary counted, not an
  independent count, and the campaign shows that something else moves the counter.
- **The counter delta rests on two header samples per run.** First and last `x-ratelimit-used` in
  one window, so it includes every client that fired during the job's HTTP phase and says nothing
  about the rest of the hour. Run 7 is left out because its samples are not both in one window.
- **The spike is one decisive attempt on two URLs of one public repository.** Private
  repositories, the other list families, pagination, an ETag that changes between hourly runs,
  and `If-Modified-Since` were not probed. GitHub can change this behaviour; the spike is true as
  of 2026-12-01.
- **The Phase 0 rule was amended between the two attempts.** After attempt 1 the window rule
  gained a 5-second tolerance, because the control and the enforced header disagreed by one
  second. The amended classifier still returns INCONCLUSIVE for attempt 1
  (`spike-reclassify.txt`), and the PASS came only after the amendment. Had the amendment been
  able to turn attempt 1 into a PASS, it would have been a rule fitted to the data.
- **The spike's token was read with the keychain bypassed** for a headless run. The account is
  confirmed against the job's log. The token values were not compared and the scheduled job may
  read a different stored copy for the same account.
- **Eight of the 39 quota samples were typed by hand** from `gh api rate_limit`; two carry a time
  approximate to the minute. The other 31 came from the 10-second sampler. Both sources are the
  reported window, which GH-59 records can differ from the window a refusal is enforced on.
- **Four tests give no signal locally.** The `os.waitid` tests fail on macOS before and after the
  branch. They pass on hosted Ubuntu (the base's run 43148926803 failed only on the link check).
- **The root lane excludes the embedder tests** (`test_embedder*.py`), as the hosted `root-noembed`
  lane does. They did not run here.
- **Round 4 disposition (post-`42bd9f2`).** Round 4 reported six blockers on `42bd9f2`. After a
  sanity-check + ponytail triage confirmed by a Claude Fable 5.2 relay: R4-B1 (per-repo purge of
  `github_http_cache`) and R4-S6 (`DELETE` not `DROP`) were fixed; R4-S2 and R4-S3 were addressed
  in rollout docs and `SCHEDULER.md`; R4-B5 and R4-B6 were closed by deleting the ceremony tests
  (`test_gh373_spike_classifier.py`, `scripts/fixtures/`, `M8`/`M12` in `scripts/mutate.py`, and
  the markdown-scraping runbook test); and the remaining Round 4 items (R4-B2, R4-B3, R4-B4,
  R4-S1, R4-S4, R4-S5, R4-N1) were explicitly waived/deferred. Independent review did not run on
  the final post-R4 delta (Round 5 skipped). The Round 4 reviewer could not repeat the live spike
  or the credential check.
- **The mutation witnesses ran at `00b5528`**, and the witness script's anchors were corrected
  after that run. `196fc3b` adds files under this folder only, so the mutated source is the same.
- **An earlier root-lane receipt was thrown out.** The mutation witnesses, which edit tracked
  files and restore them, ran in the same checkout while the suite was running and produced 22
  failures that were not the branch's. The committed `root-tests.txt` ran alone. One serial local
  pass says nothing about the hosted lanes' ordering.
- **`doctor` did not exercise the keychain or a configured device.** It ran in a task checkout
  with the keychain bypassed and the secret store and logs redirected, which is where its seven
  warnings come from. Its one error is a device job unrelated to this branch.
- **The store cost is not a production measurement.** One local SSD, no concurrent writer, one
  connection opened and closed per call, 400 operations, three repetitions.
- **A local pass did not predict the hosted runner.** The root lane was green locally, the four
  `os.waitid` tests aside, and failed one test hosted. The runner sets `GITHUB_ACTIONS=true`;
  with colour on and no `TERM`, the help carries colour codes that split an option name in two.
  That assertion now compares the help as displayed and passes in both environments. It is a
  reminder that a test comparing raw CLI output is environment-dependent until shown otherwise.
  The hosted result for the PR head is on the PR, not in this folder.
- **Captures are verbatim**, including the local checkout paths in `doctor.txt` and
  `red-first.txt`; the machine-path ratchet excludes this folder by design. Receipts written
  after their run replace a path with `<clone>` or `<tmp>` and say so in their header.
  `doctor-final.txt` names devices as `<device n>` and omits one check's digest of other
  repositories.
- **Deviations from the first plan, all from review round 1:** milestones were taken out of
  max-age serving, the device-delay ceiling went from 45 minutes to 30, automatic pruning was
  removed, and max-age serving was narrowed to a list that is provably one page (round 2 then
  required an explicit page size as well).
- **Deployment step 3 grew after the first push.** It now also has the version and drift
  checks, and says that settings are stored per checkout. Nothing in the code changed for it.
