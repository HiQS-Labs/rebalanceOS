"""Per-device start delay for the hourly GitHub refresh, and the quota log command (GH-373).

The delay is what lets devices that share one GitHub quota stop starting in the same
minute. It is read from device-local config and applies to exactly one caller: the
scheduled hourly narrow-window refresh. The quota log is the operator's timeline of that
shared quota between runs.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from rebalance.cli import app
from rebalance.ingest import config as config_module
from rebalance.ingest import index_ops
from rebalance.ingest.config import (
    get_github_sync_conditional_requests_enabled,
    get_github_sync_device_delay_minutes,
    get_github_sync_metadata_max_age_hours,
    set_github_sync_conditional_requests_enabled,
    set_github_sync_device_delay_minutes,
    set_github_sync_metadata_max_age_hours,
)
from rebalance.ingest.db.github_http_cache import GithubHttpCache
from rebalance.ingest.github_knowledge import GitHubKnowledgeSyncResult

runner = CliRunner()


def _config(monkeypatch, tmp_path: Path, **values) -> None:
    path = tmp_path / "rbos.config"
    path.write_text(json.dumps(values), encoding="utf-8")
    monkeypatch.setattr(config_module, "CONFIG_PATH", path)


# ---------------------------------------------------------------- the settings themselves


def test_device_delay_defaults_to_zero_and_clamps_to_30(monkeypatch, tmp_path: Path) -> None:
    _config(monkeypatch, tmp_path)
    assert get_github_sync_device_delay_minutes() == 0
    for raw, expected in ((15, 15), (90, 30), (-5, 0), ("soon", 0), (None, 0), ("30", 30)):
        _config(monkeypatch, tmp_path, github_sync_device_delay_minutes=raw)
        assert get_github_sync_device_delay_minutes() == expected, raw


def test_device_delay_setter_round_trips_and_rejects_out_of_range(monkeypatch, tmp_path: Path) -> None:
    _config(monkeypatch, tmp_path)
    set_github_sync_device_delay_minutes(30)
    assert get_github_sync_device_delay_minutes() == 30
    for bad in (31, -1, "soon"):
        with pytest.raises(ValueError):
            set_github_sync_device_delay_minutes(bad)
    assert get_github_sync_device_delay_minutes() == 30  # a refused write changes nothing


def test_metadata_max_age_defaults_to_24_hours(monkeypatch, tmp_path: Path) -> None:
    _config(monkeypatch, tmp_path)
    assert get_github_sync_metadata_max_age_hours() == 24.0
    _config(monkeypatch, tmp_path, github_sync_metadata_max_age_hours=6)
    assert get_github_sync_metadata_max_age_hours() == 6.0
    _config(monkeypatch, tmp_path, github_sync_metadata_max_age_hours="soon")
    assert get_github_sync_metadata_max_age_hours() == 24.0
    set_github_sync_metadata_max_age_hours(0)
    assert get_github_sync_metadata_max_age_hours() == 0.0
    for bad in (-1, float("inf"), float("nan")):  # an unbounded age would never revalidate
        with pytest.raises(ValueError):
            set_github_sync_metadata_max_age_hours(bad)


def test_conditional_requests_default_on_and_can_be_switched_off(monkeypatch, tmp_path: Path) -> None:
    _config(monkeypatch, tmp_path)
    assert get_github_sync_conditional_requests_enabled() is True
    set_github_sync_conditional_requests_enabled(False)
    assert get_github_sync_conditional_requests_enabled() is False


def test_setters_refuse_to_overwrite_an_unreadable_settings_file(monkeypatch, tmp_path: Path) -> None:
    # rbos.config can hold other settings and credential fallbacks. A setter that read a
    # truncated file as "{}" and wrote one key back would erase all of them.
    path = tmp_path / "rbos.config"
    mangled = b'{"github_login": "someone", "pulse_fleet_en'  # truncated mid-write
    path.write_bytes(mangled)
    monkeypatch.setattr(config_module, "CONFIG_PATH", path)

    for setter, value in (
        (set_github_sync_device_delay_minutes, 30),
        (set_github_sync_metadata_max_age_hours, 6),
        (set_github_sync_conditional_requests_enabled, False),
    ):
        with pytest.raises(ValueError, match="Cannot read settings"):
            setter(value)
        assert path.read_bytes() == mangled, setter.__name__


# ---------------------------------------------------------------- A7: when the delay applies


@pytest.mark.parametrize(
    ("artifact_sync_days", "github_in_scope", "dry_run", "expected"),
    [
        (7, True, False, 1800),  # the hourly narrow-window refresh, key set to 30
        (None, True, False, 0),  # daily refresh, CLI, MCP tool: never wait
        (7, False, False, 0),  # GitHub not in scope
        (7, True, True, 0),  # a dry run touches nothing and waits for nothing
    ],
)
def test_device_delay_only_applies_to_the_scheduled_hourly_refresh(
    monkeypatch, tmp_path: Path, artifact_sync_days, github_in_scope, dry_run, expected
) -> None:
    _config(monkeypatch, tmp_path, github_sync_device_delay_minutes=30)
    delay = index_ops.github_device_delay_seconds(
        artifact_sync_days=artifact_sync_days, github_in_scope=github_in_scope, dry_run=dry_run
    )
    assert delay == expected


def test_device_delay_is_zero_when_the_key_is_unset(monkeypatch, tmp_path: Path) -> None:
    _config(monkeypatch, tmp_path)
    assert index_ops.github_device_delay_seconds(artifact_sync_days=7, github_in_scope=True, dry_run=False) == 0


class _Stop(Exception):
    """Raised by the first-HTTP spy so the refresh stops the moment it would reach GitHub."""


def _refresh_until_first_http(monkeypatch, tmp_path: Path, events: list[str], token: str = "ghp_test", **kwargs):
    """refresh_index up to its first GitHub request, with every step recorded in order.

    ``token`` is the local credential lookup (no network). ``http`` is the token validation
    request, the function's first contact with GitHub, which raises to stop the run before
    any collector or network is reached.
    """
    sleeps: list[float] = []
    monkeypatch.setattr(index_ops.time, "sleep", lambda seconds: (sleeps.append(seconds), events.append("sleep")))
    monkeypatch.setattr(index_ops, "get_github_token", lambda: events.append("token") or token)

    def _first_http(resolved: str) -> str:
        events.append("http")
        raise _Stop

    monkeypatch.setattr("rebalance.ingest.github_scan.resolve_working_token", _first_http)
    try:
        index_ops.refresh_index(
            tmp_path / "rebalance.db",
            scope=["github"],
            update_dashboard_note=False,
            precompute_next_actions=False,
            **kwargs,
        )
    except _Stop:
        pass  # a dry run never validates the token, so it completes without reaching "http"
    return sleeps


def test_hourly_refresh_waits_after_the_local_token_lookup_and_before_its_first_github_request(
    monkeypatch, tmp_path: Path
) -> None:
    _config(monkeypatch, tmp_path, github_sync_device_delay_minutes=2)
    events: list[str] = []

    sleeps = _refresh_until_first_http(monkeypatch, tmp_path, events, artifact_sync_days=7)

    assert sleeps == [120]
    assert events == ["token", "sleep", "http"]  # a missing token is reported at once, not N minutes late


def test_other_callers_of_refresh_index_never_wait(monkeypatch, tmp_path: Path) -> None:
    _config(monkeypatch, tmp_path, github_sync_device_delay_minutes=2)
    events: list[str] = []

    for kwargs, expected_events in (
        ({"since_days": 30}, ["token", "http"]),  # the daily refresh, CLI and MCP shape
        ({"artifact_sync_days": 7, "dry_run": True}, ["token"]),  # a dry run never contacts GitHub
    ):
        events.clear()
        sleeps = _refresh_until_first_http(monkeypatch, tmp_path, events, **kwargs)
        assert sleeps == [], kwargs
        assert events == expected_events, kwargs


def test_a_missing_token_is_reported_without_waiting(monkeypatch, tmp_path: Path) -> None:
    _config(monkeypatch, tmp_path, github_sync_device_delay_minutes=2)
    events: list[str] = []
    monkeypatch.setattr(index_ops.time, "sleep", lambda seconds: events.append("sleep"))
    monkeypatch.setattr(index_ops, "get_github_token", lambda: events.append("token") or "")
    monkeypatch.setattr("rebalance.ingest.github_scan.resolve_working_token", lambda token: token)
    monkeypatch.setattr(index_ops, "run_migrations", lambda conn: 11)

    summary = index_ops.refresh_index(
        tmp_path / "rebalance.db",
        scope=["github"],
        artifact_sync_days=7,
        update_dashboard_note=False,
        precompute_next_actions=False,
    )

    assert events == ["token"]
    assert [error["scope"] for error in summary["errors"]] == ["github"]


# ---------------------------------------------------------------- the orchestrator hands over one cache


def _sync_result(repo: str = "example/repo") -> GitHubKnowledgeSyncResult:
    return GitHubKnowledgeSyncResult(
        repo_full_name=repo,
        branches_synced=0,
        issues_synced=0,
        prs_synced=0,
        comments_synced=0,
        commits_synced=0,
        checks_synced=0,
        docs_built=0,
        milestones_synced=0,
        labels_synced=0,
        releases_synced=0,
        elapsed_seconds=0.0,
    )


def _run_github_refresh(monkeypatch, tmp_path: Path):
    from rebalance.ingest.project_inference import AutoPromoteSummary

    with (
        patch("rebalance.ingest.index_ops._resolve_repos_for_refresh", return_value=["example/repo", "example/other"]),
        patch("rebalance.ingest.index_ops._external_repos", return_value=[]),
        patch("rebalance.ingest.github_scan.sync_pushed_repos"),
        patch("rebalance.ingest.github_scan.scan_github") as mock_scan,
        patch("rebalance.ingest.github_scan.filter_ignored_repo_activity", return_value=[]),
        patch("rebalance.ingest.github_scan.upsert_github_activity"),
        patch(
            "rebalance.ingest.github_knowledge.sync_github_repo",
            side_effect=lambda **kw: _sync_result(kw["repo_full_name"]),
        ) as mock_sync_repo,
        patch("rebalance.ingest.github_direct_commits.capture_direct_commits"),
        patch("rebalance.ingest.github_commit_backfill.backfill_repos", return_value=[]),
        patch("rebalance.ingest.github_direct_commits.sync_direct_commit_documents", return_value={}),
        patch("rebalance.ingest.semantic_index.sync_github_documents", return_value={}),
        patch("rebalance.ingest.github_knowledge.embed_github_documents"),
        patch("rebalance.ingest.watchlist_guard.snapshot_and_detect", return_value={"ok": True}),
        patch("rebalance.ingest.project_inference.sync_commit_threshold_promotions") as mock_auto_promote,
    ):
        mock_scan.return_value.login = "tester"
        mock_scan.return_value.total_events = 0
        mock_scan.return_value.repo_activity = []
        mock_scan.return_value.events = []
        mock_auto_promote.return_value = AutoPromoteSummary(
            enabled=False, threshold=3, candidates_evaluated=0, promoted=[]
        )
        index_ops._refresh_github(
            tmp_path / "rebalance.db", token="ghp_test", since_days=30, repos=[], dry_run=False, artifact_sync_days=7
        )
    return mock_sync_repo


def test_refresh_hands_the_same_cache_to_every_repo_sync(monkeypatch, tmp_path: Path) -> None:
    _config(monkeypatch, tmp_path)
    mock_sync_repo = _run_github_refresh(monkeypatch, tmp_path)
    calls = mock_sync_repo.call_args_list

    assert [call.kwargs["repo_full_name"] for call in calls] == ["example/repo", "example/other"]
    first, second = (call.kwargs["etag_cache"] for call in calls)
    assert isinstance(first, GithubHttpCache)
    assert first is second  # one store per run, not one per repo
    assert {call.kwargs["slow_metadata_max_age_seconds"] for call in calls} == {24 * 3600}


def test_switching_conditional_requests_off_hands_over_no_cache(monkeypatch, tmp_path: Path) -> None:
    _config(monkeypatch, tmp_path, github_sync_conditional_requests_enabled=False, github_sync_metadata_max_age_hours=0)
    mock_sync_repo = _run_github_refresh(monkeypatch, tmp_path)

    for call in mock_sync_repo.call_args_list:
        assert call.kwargs["etag_cache"] is None
        assert call.kwargs["slow_metadata_max_age_seconds"] == 0.0


# ---------------------------------------------------------------- A8: the quota log command

_RATE_LIMIT = {
    "resources": {
        "core": {"limit": 5000, "remaining": 4321, "used": 679, "reset": 1900000000},
        "graphql": {"limit": 5000, "remaining": 4900, "used": 100, "reset": 1900003600},
        "search": {"limit": 30, "remaining": 30, "used": 0, "reset": 1899999900},
    }
}


class _RateLimitResponse:
    status = 200
    headers = {"x-ratelimit-remaining": "4999"}

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def read(self):
        return json.dumps(_RATE_LIMIT).encode()


def _quota_log_env(monkeypatch, tmp_path: Path, token: str = "ghp_test") -> Path:
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("REBALANCE_AUTH_LOG_DIR", str(log_dir))
    monkeypatch.setattr(config_module, "get_github_token", lambda: token)
    return log_dir / "github_quota.jsonl"


def test_quota_log_appends_one_json_line_per_sample(monkeypatch, tmp_path: Path) -> None:
    log_path = _quota_log_env(monkeypatch, tmp_path)
    with patch("urllib.request.urlopen", lambda req, timeout=None: _RateLimitResponse()):
        result = runner.invoke(app, ["github-quota-log"])

    assert result.exit_code == 0, result.output
    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert set(record) == {"ts", "resources"}
    assert record["resources"]["core"] == {"limit": 5000, "remaining": 4321, "used": 679, "reset": 1900000000}
    assert set(record["resources"]) == {"core", "graphql", "search"}
    assert "core 4321/5000" in result.output
    assert "Appended 1 sample" in result.output
    assert "github_http_job_summary" not in result.output


def test_quota_log_honours_count_and_interval(monkeypatch, tmp_path: Path) -> None:
    log_path = _quota_log_env(monkeypatch, tmp_path)
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    with patch("urllib.request.urlopen", lambda req, timeout=None: _RateLimitResponse()):
        result = runner.invoke(app, ["github-quota-log", "--count", "3", "--interval", "5"])

    assert result.exit_code == 0, result.output
    assert len(log_path.read_text(encoding="utf-8").splitlines()) == 3
    assert sleeps == [5.0, 5.0]  # between samples, not before the first or after the last


def test_quota_log_can_append_to_a_chosen_file(monkeypatch, tmp_path: Path) -> None:
    _quota_log_env(monkeypatch, tmp_path)
    chosen = tmp_path / "elsewhere" / "quota.jsonl"
    with patch("urllib.request.urlopen", lambda req, timeout=None: _RateLimitResponse()):
        result = runner.invoke(app, ["github-quota-log", "--log-file", str(chosen)])

    assert result.exit_code == 0, result.output
    assert chosen.exists()


def test_quota_log_without_a_token_exits_with_a_message_and_writes_nothing(monkeypatch, tmp_path: Path) -> None:
    log_path = _quota_log_env(monkeypatch, tmp_path, token="")

    result = runner.invoke(app, ["github-quota-log"])

    assert result.exit_code == 2
    assert "GitHub token not configured" in result.output
    assert not log_path.exists()


def test_quota_log_reports_a_github_failure(monkeypatch, tmp_path: Path) -> None:
    _quota_log_env(monkeypatch, tmp_path)

    def _unauthorized(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", hdrs={}, fp=None)

    with patch("urllib.request.urlopen", _unauthorized):
        result = runner.invoke(app, ["github-quota-log"])

    assert result.exit_code == 1
    assert "401" in result.output


def test_quota_log_streams_each_sample_and_ends_with_a_count(monkeypatch, tmp_path: Path) -> None:
    _quota_log_env(monkeypatch, tmp_path)
    with patch("urllib.request.urlopen", lambda req, timeout=None: _RateLimitResponse()):
        result = runner.invoke(app, ["github-quota-log", "--count", "3", "--interval", "1"])

    lines = [line for line in result.output.splitlines() if line.strip()]
    assert len(lines) == 4  # three sample lines, each printed as it was taken, then the count
    assert lines[-1] == "Appended 3 sample(s) to " + lines[-1].split(" to ", 1)[1]
    assert all("core 4321/5000" in line for line in lines[:3])


def test_an_interrupted_open_ended_run_keeps_what_it_sampled_and_prints_no_history(monkeypatch, tmp_path: Path) -> None:
    log_path = _quota_log_env(monkeypatch, tmp_path)
    taken = 0

    def _sample(token: str) -> dict:
        nonlocal taken
        taken += 1
        if taken > 250:
            raise KeyboardInterrupt  # the operator stops an open-ended run
        return {"ts": "2026-11-30T12:00:00+00:00", "resources": {}}

    monkeypatch.setattr("rebalance.ingest.github_quota.sample_github_quota", _sample)
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    result = runner.invoke(app, ["github-quota-log", "--count", "0", "--interval", "1"])

    assert result.exit_code == 0, result.output
    assert len(log_path.read_text(encoding="utf-8").splitlines()) == 250
    assert len(result.output.splitlines()) == 250 + 1  # a line per sample as taken, then the count


def test_quota_log_prints_no_job_summary_even_at_process_exit(tmp_path: Path) -> None:
    # The job summary is emitted by an atexit hook. An in-process test cannot see that hook,
    # so run the command in a fresh interpreter and read everything it wrote on the way out.
    script = """
import json
from unittest.mock import patch
from typer.testing import CliRunner
from rebalance.cli import app
from rebalance.ingest import config

class Response:
    status = 200
    headers = {"x-ratelimit-remaining": "4999"}
    def __enter__(self): return self
    def __exit__(self, *exc): return False
    def read(self): return json.dumps({"resources": {"core": {"limit": 5000, "remaining": 4321, "used": 679, "reset": 1}}}).encode()

config.get_github_token = lambda: "ghp_test"
with patch("urllib.request.urlopen", lambda req, timeout=None: Response()):
    result = CliRunner().invoke(app, ["github-quota-log"])
raise SystemExit(result.exit_code)
"""
    completed = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "REBALANCE_AUTH_LOG_DIR": str(tmp_path / "logs")},
    )

    assert completed.returncode == 0, completed.stderr
    assert "github_http_job_summary" not in completed.stderr + completed.stdout


# ---------------------------------------------------------------- the runbook's commands are the CLI's


def _plan_doc() -> Path:
    for folder in ("PROJECT/2-WORKING", "PROJECT/3-COMPLETED"):
        candidate = Path(folder) / "GH-373-GITHUB-SYNC-QUOTA.md"
        if candidate.exists():
            return candidate
    pytest.fail("the GH-373 plan doc is in neither 2-WORKING nor 3-COMPLETED")


def _as_displayed(output: str) -> str:
    """Output with its colour codes removed. With colour on and no TERM set, as on the hosted
    runner, the help renders an option name as two coloured runs with a code between its dashes."""
    return re.sub(r"\x1b\[[0-9;]*m", "", output)


def test_every_command_in_the_plan_doc_runs(monkeypatch, tmp_path: Path) -> None:
    _config(monkeypatch, tmp_path)
    _quota_log_env(monkeypatch, tmp_path)
    doc = _plan_doc().read_text(encoding="utf-8")  # found wherever the post-merge move puts it
    commands = sorted(
        set(re.findall(r"rebalance (?:config (?:get|set)-github-sync-[a-z-]+|github-quota-log)[^`\n]*", doc))
    )

    assert len(commands) >= 8, commands  # stagger values, the rollback switch, the quota log, getters
    for command in commands:
        args = command.split()[1:]
        if args[0] == "github-quota-log":
            # An open-ended run would never return; check its options against the command's help.
            help_text = _as_displayed(runner.invoke(app, ["github-quota-log", "--help"]).output)
            for option in re.findall(r"--[a-z-]+", command):
                assert option in help_text, (command, option)
            continue
        with patch("urllib.request.urlopen", lambda req, timeout=None: _RateLimitResponse()):
            result = runner.invoke(app, args)
        assert result.exit_code == 0, (command, result.output)


def test_the_rollback_commands_in_the_plan_doc_restore_the_defaults(monkeypatch, tmp_path: Path) -> None:
    _config(monkeypatch, tmp_path, github_sync_device_delay_minutes=30)
    set_github_sync_device_delay_minutes(30)

    assert runner.invoke(app, ["config", "set-github-sync-conditional-requests", "false"]).exit_code == 0
    assert get_github_sync_conditional_requests_enabled() is False
    assert runner.invoke(app, ["config", "set-github-sync-device-delay", "0"]).exit_code == 0
    assert get_github_sync_device_delay_minutes() == 0


# ---------------------------------------------------------------- the config commands


def test_config_commands_set_and_print_the_github_sync_settings(monkeypatch, tmp_path: Path) -> None:
    _config(monkeypatch, tmp_path)

    assert runner.invoke(app, ["config", "set-github-sync-device-delay", "30"]).exit_code == 0
    assert runner.invoke(app, ["config", "get-github-sync-device-delay"]).output.strip().endswith("30")
    assert runner.invoke(app, ["config", "set-github-sync-device-delay", "31"]).exit_code != 0

    assert runner.invoke(app, ["config", "set-github-sync-metadata-max-age", "6"]).exit_code == 0
    assert runner.invoke(app, ["config", "get-github-sync-metadata-max-age"]).output.strip().endswith("6.0")

    ok = runner.invoke(app, ["config", "set-github-sync-conditional-requests", "false"])
    assert ok.exit_code == 0, ok.output
    assert runner.invoke(app, ["config", "get-github-sync-conditional-requests"]).output.strip().endswith("False")

    saved = json.loads((tmp_path / "rbos.config").read_text(encoding="utf-8"))
    assert saved["github_sync_device_delay_minutes"] == 30
    assert saved["github_sync_metadata_max_age_hours"] == 6.0
    assert saved["github_sync_conditional_requests_enabled"] is False


# ---------------------------------------------------------------- round 2: independent review findings


def test_each_settings_command_reports_a_damaged_file_cleanly(monkeypatch, tmp_path: Path) -> None:
    path = tmp_path / "rbos.config"
    mangled = b'{"github_login": "someone", "pulse_fleet_en'
    for command in (
        ["config", "set-github-sync-device-delay", "15"],
        ["config", "set-github-sync-metadata-max-age", "6"],
        ["config", "set-github-sync-conditional-requests", "false"],
    ):
        path.write_bytes(mangled)
        monkeypatch.setattr(config_module, "CONFIG_PATH", path)

        result = runner.invoke(app, command)

        assert result.exit_code != 0, (command, result.output)
        assert "Cannot read settings" in result.output, (command, result.output)
        assert "Traceback" not in result.output, (command, result.output)
        assert path.read_bytes() == mangled, command


def test_the_quota_log_prints_its_first_sample_before_the_second_is_taken(tmp_path: Path) -> None:
    # Streaming means the first line is on stdout while the command is still waiting for its
    # next sample. That can only be seen on a real pipe, so this runs the real console entry
    # point in a subprocess; a sitecustomize on its path stands in for the network and the token.
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text(
        """
import json
from unittest.mock import patch
from rebalance.ingest import config

class Response:
    status = 200
    headers = {"x-ratelimit-remaining": "4999"}
    def __enter__(self): return self
    def __exit__(self, *exc): return False
    def read(self):
        return json.dumps({"resources": {"core": {"limit": 5000, "remaining": 4321, "used": 679, "reset": 1}}}).encode()

config.get_github_token = lambda: "ghp_test"
patch("urllib.request.urlopen", lambda req, timeout=None: Response()).start()
""",
        encoding="utf-8",
    )
    env = {
        **os.environ,
        "REBALANCE_AUTH_LOG_DIR": str(tmp_path / "logs"),
        "PYTHONPATH": str(site) + os.pathsep + str(Path("src").resolve()),
    }
    process = subprocess.Popen(
        [sys.executable, "-u", "-m", "rebalance", "github-quota-log", "--count", "2", "--interval", "4"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        first_line = process.stdout.readline()
        still_running = process.poll() is None
        process.wait(timeout=60)
    finally:
        if process.poll() is None:
            process.kill()
    rest = process.stdout.read()

    assert "core 4321/5000" in first_line
    assert still_running  # the second sample had not been taken yet (a 4 s interval)
    assert "Appended 2 sample(s)" in rest
