"""The GH-373 Phase 0 spike's classifier must be strict: pass only a clean trace, fail only on
proof, and say "inconclusive" for everything it cannot tell apart.

Each fixture under the campaign's ``scripts/fixtures/`` is a synthetic sequence of the six
recorded samples. The classifier is run as a script on each, so the tested code is exactly the
code that will run against the live API.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPIKE = ROOT / "TESTS-RESULTS" / "2026-11-30+GH-373" / "scripts" / "spike.py"
FIXTURES = SPIKE.parent / "fixtures"
SAMPLES = (
    "pre_control",
    "repo_root",
    "labels_page_1",
    "repo_root_conditional",
    "labels_page_1_conditional",
    "post_control",
)


def _classify(path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SPIKE), "--classify", str(path)], capture_output=True, text=True, timeout=60
    )


def _fixture(name: str) -> subprocess.CompletedProcess[str]:
    return _classify(FIXTURES / f"spike-{name}.jsonl")


def _write(tmp_path: Path, records: list[dict]) -> Path:
    path = tmp_path / "records.jsonl"
    path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in records), encoding="utf-8")
    return path


def test_a_clean_trace_passes() -> None:
    result = _fixture("pass")

    assert (result.returncode, result.stdout.splitlines()) == (0, ["PASS"])


def test_a_repeat_that_need_not_echo_the_validator_still_passes() -> None:
    assert _fixture("etag-missing-on-repeat").stdout.startswith("PASS")


def test_a_one_second_skew_between_the_reported_and_the_enforced_reset_is_one_window() -> None:
    # Seen live: /rate_limit reported the reset one second after the response headers did.
    assert _fixture("reset-skew-one-second").stdout.startswith("PASS")


@pytest.mark.parametrize("fixture", ["validator-unstable", "no-etag"])
def test_fail_only_where_the_validator_itself_is_shown_unusable(fixture: str) -> None:
    result = _fixture(fixture)

    assert result.returncode == 1, result.stdout + result.stderr
    lines = result.stdout.splitlines()
    assert lines[0] == "FAIL"
    assert lines[1].strip().startswith("- ")


@pytest.mark.parametrize(
    ("fixture", "words"),
    [
        ("charged-304", "cannot tell which"),
        ("external-before", "cannot tell which"),
        ("concurrent-client", "cannot tell which"),
        ("window-rolled", "rolled"),
        ("resets-missing", "no integer reset"),
        ("resources-missing", "not read"),
        ("reversed", "in that order"),
        ("wrong-validator", "does not repeat"),
        ("request-failed", "the request failed"),
        ("no-credential", "credential"),
        ("truncated", "in that order"),
    ],
)
def test_anything_it_cannot_explain_is_inconclusive_and_says_why(fixture: str, words: str) -> None:
    result = _fixture(fixture)

    assert result.returncode == 2, result.stdout + result.stderr
    lines = result.stdout.splitlines()
    assert lines[0] == "INCONCLUSIVE"
    assert words in " ".join(lines[1:]), result.stdout


def test_a_charged_304_and_another_clients_requests_produce_the_same_verdict() -> None:
    # The numbers are identical, so the classifier must not pretend to tell them apart.
    assert _fixture("charged-304").stdout.splitlines()[0] == "INCONCLUSIVE"
    assert _fixture("external-before").stdout.splitlines()[0] == "INCONCLUSIVE"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("reset", None),
        ("resource", "graphql"),
        ("used", 999),
        ("etag", '"other"'),
        ("url", "https://api.github.com/other"),
    ],
)
def test_editing_any_request_of_the_passing_trace_ends_the_pass(tmp_path: Path, field: str, value) -> None:
    clean = [json.loads(line) for line in (FIXTURES / "spike-pass.jsonl").read_text(encoding="utf-8").splitlines()]

    for index in range(1, 5):  # each of the four requests
        edited = [
            dict(record, **{field: value}) if position == index else record for position, record in enumerate(clean)
        ]
        lines = _classify(_write(tmp_path, edited)).stdout.splitlines()
        assert lines[0] != "PASS", (SAMPLES[index], field, value)


def test_reordering_or_dropping_records_ends_the_pass(tmp_path: Path) -> None:
    clean = [json.loads(line) for line in (FIXTURES / "spike-pass.jsonl").read_text(encoding="utf-8").splitlines()]

    assert _classify(_write(tmp_path, list(reversed(clean)))).stdout.startswith("INCONCLUSIVE")
    assert _classify(_write(tmp_path, clean[:3])).stdout.startswith("INCONCLUSIVE")
    assert _classify(_write(tmp_path, clean + [clean[-1]])).stdout.startswith("INCONCLUSIVE")


def _clean() -> list[dict]:
    return [json.loads(line) for line in (FIXTURES / "spike-pass.jsonl").read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize(
    ("label", "edit"),
    [
        ("schema_version true (True == 1 in Python)", lambda r: {**r, "schema_version": True}),
        (
            "a reset as the numerically equal float",
            lambda r: {**r, "reset": float(r["reset"])} if isinstance(r.get("reset"), int) else r,
        ),
        ("every URL removed", lambda r: {k: v for k, v in r.items() if k != "url"}),
        (
            "every URL the same wrong one",
            lambda r: {**r, "url": "https://api.github.com/repos/someone/else/issues?state=all"},
        ),
        (
            "the second request is not the labels list",
            lambda r: (
                {**r, "url": r["url"].replace("/labels?per_page=100&page=1", "/milestones?per_page=100&page=1")}
                if r["name"] == "labels_page_1"
                else r
            ),
        ),
        (
            "the labels page is not the first page",
            lambda r: (
                {**r, "url": r["url"].replace("page=1", "page=2")}
                if r["name"] in ("labels_page_1", "labels_page_1_conditional")
                else r
            ),
        ),
    ],
)
def test_a_trace_that_is_not_the_frozen_experiment_is_inconclusive(tmp_path: Path, label: str, edit) -> None:
    edited = [edit(record) for record in _clean()]

    lines = _classify(_write(tmp_path, edited)).stdout.splitlines()

    assert lines[0] == "INCONCLUSIVE", (label, lines)
