"""The GH-373 Phase 0 spike's classifier must be able to say pass, fail AND inconclusive.

A spike whose rule can only answer "pass" is not an instrument. Each fixture under the
campaign's ``scripts/fixtures/`` is a synthetic sequence of the six recorded samples; the
classifier is run as a script on each so the tested code is exactly the code that ran.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPIKE = ROOT / "TESTS-RESULTS" / "2026-11-30+GH-373" / "scripts" / "spike.py"
FIXTURES = SPIKE.parent / "fixtures"


def _classify(fixture: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SPIKE), "--classify", str(FIXTURES / f"spike-{fixture}.jsonl")],
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.parametrize(
    ("fixture", "outcome", "exit_code"),
    [
        ("pass", "PASS", 0),
        ("charged-304", "FAIL", 1),
        ("validator-unstable", "FAIL", 1),
        ("no-etag", "FAIL", 1),
        ("concurrent-client", "INCONCLUSIVE", 2),
        ("window-rolled", "INCONCLUSIVE", 2),
    ],
)
def test_each_outcome_is_reached_for_its_own_reason(fixture: str, outcome: str, exit_code: int) -> None:
    result = _classify(fixture)

    assert result.returncode == exit_code, result.stdout + result.stderr
    assert result.stdout.splitlines()[0] == outcome
    if outcome != "PASS":
        assert result.stdout.splitlines()[1].strip().startswith("- ")


def test_a_charged_304_and_a_concurrent_client_are_told_apart() -> None:
    # Both move the counter; only the charged 304 moves it after each conditional request.
    assert _classify("charged-304").stdout.splitlines()[0] == "FAIL"
    assert _classify("concurrent-client").stdout.splitlines()[0] == "INCONCLUSIVE"


def test_incomplete_records_are_never_a_pass(tmp_path: Path) -> None:
    truncated = tmp_path / "truncated.jsonl"
    truncated.write_text(
        (FIXTURES / "spike-pass.jsonl").read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8"
    )

    result = subprocess.run(
        [sys.executable, str(SPIKE), "--classify", str(truncated)], capture_output=True, text=True, timeout=60
    )

    assert result.returncode == 2
    assert result.stdout.startswith("INCONCLUSIVE")
