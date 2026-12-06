# Flightdeck macOS qualification

Runtime candidate: `6a0403f1d49f4702870277c2047101c8e73b1ac3`.

| Check | Observation |
|---|---|
| `macOS/Apps/Flightdeck/make-app.sh` and `codesign --verify --strict` | Pass. Built and verified the ad-hoc signed app bundle on macOS. |
| Packaged app smoke | Pass. A clean environment using a nondefault synthetic fleet config and two prompts rendered cards in WKWebView, and the actual View menu actions changed zoom. |
| Pulse and Haiku | Pass. A same-origin favorite request and Haiku request wrote to a temporary fleet checkout, with standalone arc and generation metadata. The next identical request returned the same record. |
| End of process | Pass. The owned server released its port. A separate busy-quit replay confirmed that native Process termination also reaped an active fake Haiku child. |
| Missing interpreter and missing enrollment | Pass. The bundle showed the invalid-interpreter error without a child. With fleet mode disabled the timeline still rendered and the story API reported writes disabled. |
| External link handoff | Pass at the system browser dispatch boundary. The signed app opened the synthetic target=_blank link via NSWorkspace. A fixture intercepted the URL before external browsing. |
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


## Retained receipts

- `native-smoke.log` records the signed app, Launch Services, WebKit, zoom,
  external handoff, Pulse, and adjacent controls.
- `busy-quit.log` records the same signed app cancelling an active fake Claude
  process. The reviewer’s `bare-backend-quit.sh` probe in a disposable full
  clone confirmed that directly signalling a stand-alone Python process can
  leave its child alive. The packaged app uses Foundation Process termination,
  and the observed packaged outcome differs. No custom process tree manager
  was added.
- `qualification.log` retains the separate test results, baseline doctor
  finding, and static checks. The commonly combined pytest invocation collides
  on the two packages' conftest module names; the separate CI-style invocations
  pass.

Build with `macOS/Apps/Flightdeck/make-app.sh`, setting
`FLIGHTDECK_SMOKE_BUNDLE` to its emitted bundle path and
`FLIGHTDECK_SMOKE_HELPERS` to an empty scratch directory. Compile the
campaign's Swift helper to `ax` with `swiftc` and its Objective-C intercept to
`intercept.dylib` with `clang -dynamiclib -framework AppKit` in that
directory. Run the recorded Python driver with `TEST_EXTERNAL_LINK=1
TEST_FINDER_LAUNCH=1` for the package route, and separately with
`TEST_BUSY_QUIT=1` for the fake Claude cancellation control. Both passed
on the runtime candidate listed above.
