"""`rebalance config *` commands — credentials, ignore/related repos, priorities.

Extracted from the cli monolith (Phase 5). Registers on the shared `config_app`
sub-Typer from `_core`.
"""

from __future__ import annotations

from pathlib import Path

import typer

from rebalance.cli._core import config_app
from rebalance.ingest.audit import append_audit_entry
from rebalance.ingest.config import (
    add_focus5_hidden_repo,
    add_focus5_scan_root,
    add_github_ignored_repo,
    add_github_related_repo,
    add_health_notice_pattern,
    clear_github_token,
    get_config_path,
    get_focus5_hidden_repos,
    get_focus5_scan_roots,
    get_gemini_api_key,
    get_github_ignored_repos,
    get_github_related_repos,
    get_github_token_with_source,
    get_health_notice_patterns,
    get_project_priority_rules,
    get_sleuth_credentials,
    get_vault_path,
    normalize_github_repo_name,
    remove_focus5_hidden_repo,
    remove_focus5_scan_root,
    remove_github_ignored_repo,
    remove_github_related_repo,
    remove_health_notice_pattern,
    remove_project_priority_rule,
    set_github_token,
    set_gmail_ingest_method,
    set_project_priority_rule,
    set_vault_path,
)
from rebalance.paths import DatabaseNotFoundError, DBOption, resolve_database_path


def _format_purge_counts(row_counts: dict[str, int]) -> str:
    parts = [f"{name}={count}" for name, count in row_counts.items() if count]
    return ", ".join(parts) if parts else "no matching rows"


@config_app.command("add-github-ignored-repo")
def config_add_github_ignored_repo(
    repo: str = typer.Argument(..., help="GitHub repo in owner/name form"),
    purge: bool = typer.Option(False, help="Purge existing local GitHub rows for this repo"),
    dry_run: bool = typer.Option(False, help="Preview purge counts without deleting"),
    confirm: bool = typer.Option(False, help="Confirm destructive purge execution"),
    database: Path | None = DBOption(help="SQLite database path for purge operations (resolves via layered chain)"),
) -> None:
    """Add one repo to the local GitHub ingest ignore list, with optional purge."""
    from rebalance.ingest.github_knowledge import purge_github_repo_data

    normalized_repo = normalize_github_repo_name(repo)
    added = add_github_ignored_repo(normalized_repo)
    if added:
        typer.echo(f"✓ Added ignored GitHub repo: {normalized_repo}")
    else:
        typer.echo(f"✓ GitHub repo already ignored: {normalized_repo}")

    if not purge and not dry_run:
        return

    # Validate destructive-flag combination before touching the DB so missing
    # databases don't mask user-facing argument errors.
    if purge and not dry_run and not confirm:
        typer.echo("Use --confirm with --purge to execute the destructive delete.")
        raise typer.Exit(code=2)

    try:
        db_path = resolve_database_path(database)
    except DatabaseNotFoundError as exc:
        typer.echo(str(exc))
        raise typer.Exit(2) from exc
    if dry_run:
        purge_result = purge_github_repo_data(db_path, normalized_repo, dry_run=True)
        append_audit_entry(
            "github_repo_purge",
            normalized_repo,
            dry_run=True,
            confirmed=False,
            database_path=str(db_path),
            row_counts=purge_result.row_counts,
            total_rows=purge_result.total_rows,
            deleted_rows=purge_result.deleted_rows,
        )
        typer.echo(
            f"Dry run: {normalized_repo} would purge {purge_result.total_rows} rows "
            f"({_format_purge_counts(purge_result.row_counts)})"
        )
        return

    purge_result = purge_github_repo_data(db_path, normalized_repo, dry_run=False)
    append_audit_entry(
        "github_repo_purge",
        normalized_repo,
        dry_run=False,
        confirmed=True,
        database_path=str(db_path),
        row_counts=purge_result.row_counts,
        total_rows=purge_result.total_rows,
        deleted_rows=purge_result.deleted_rows,
    )
    typer.echo(
        f"Purged {purge_result.deleted_rows} rows for {normalized_repo} "
        f"({_format_purge_counts(purge_result.row_counts)})"
    )


@config_app.command("remove-github-ignored-repo")
def config_remove_github_ignored_repo(
    repo: str = typer.Argument(..., help="GitHub repo in owner/name form"),
) -> None:
    """Remove one repo from the local GitHub ingest ignore list."""
    normalized_repo = normalize_github_repo_name(repo)
    removed = remove_github_ignored_repo(normalized_repo)
    if removed:
        typer.echo(f"✓ Removed ignored GitHub repo: {normalized_repo}")
    else:
        typer.echo(f"✓ GitHub repo was not ignored: {normalized_repo}")


@config_app.command("list-github-ignored-repos")
def config_list_github_ignored_repos() -> None:
    """List the operator-local GitHub repos excluded from ingest."""
    repos = get_github_ignored_repos()
    if not repos:
        typer.echo("No ignored GitHub repos configured.")
        return
    for repo in repos:
        typer.echo(repo)


def _focus5_rerank_after_change() -> None:
    """Best-effort re-rank from cache so a Focus 5 hide/un-hide takes effect on the
    next page load without a manual refresh. Silent when no database exists yet."""
    try:
        from rebalance.ingest.focus5_scan import rerank_focus5_from_cache
        from rebalance.paths import DatabaseNotFoundError, resolve_database_path

        try:
            db = resolve_database_path()
        except DatabaseNotFoundError:
            return
        rerank_focus5_from_cache(db)
    except Exception:  # noqa: BLE001 — the config change stuck; re-rank is a nicety
        pass


@config_app.command("add-focus5-hidden-repo")
def config_add_focus5_hidden_repo(
    repo: str = typer.Argument(..., help="Repo identity: owner/name (remote) or device-local path"),
) -> None:
    """Hide one repo from the Focus 5 roster (display-only; does not affect ingest)."""
    added = add_focus5_hidden_repo(repo)
    _focus5_rerank_after_change()
    if added:
        typer.echo(f"✓ Hidden from Focus 5: {repo.strip()}")
    else:
        typer.echo(f"✓ Already hidden from Focus 5: {repo.strip()}")


@config_app.command("remove-focus5-hidden-repo")
def config_remove_focus5_hidden_repo(
    repo: str = typer.Argument(..., help="Repo identity to un-hide"),
) -> None:
    """Un-hide one repo so it can re-enter the Focus 5 roster."""
    removed = remove_focus5_hidden_repo(repo)
    _focus5_rerank_after_change()
    if removed:
        typer.echo(f"✓ Un-hidden from Focus 5: {repo.strip()}")
    else:
        typer.echo(f"✓ Repo was not hidden from Focus 5: {repo.strip()}")


@config_app.command("list-focus5-hidden-repos")
def config_list_focus5_hidden_repos() -> None:
    """List the repos hidden from the Focus 5 roster."""
    repos = get_focus5_hidden_repos()
    if not repos:
        typer.echo("No repos hidden from Focus 5.")
        return
    for repo in repos:
        typer.echo(repo)


@config_app.command("add-focus5-scan-root")
def config_add_focus5_scan_root(
    path: str = typer.Argument(..., help="Directory the Focus 5 collector should walk for git repos"),
) -> None:
    """Add one directory to the Focus 5 scan roots (a root may itself be a repo)."""
    expanded = str(Path(path.strip()).expanduser())
    added = add_focus5_scan_root(path)
    _focus5_rerank_after_change()
    if added:
        typer.echo(f"✓ Added Focus 5 scan root: {expanded}")
        typer.echo("  Run `rebalance refresh --scope focus5` to discover repos under it.")
    else:
        typer.echo(f"✓ Already a Focus 5 scan root: {expanded}")


@config_app.command("remove-focus5-scan-root")
def config_remove_focus5_scan_root(
    path: str = typer.Argument(..., help="Scan-root directory to stop walking"),
) -> None:
    """Remove one directory from the Focus 5 scan roots."""
    expanded = str(Path(path.strip()).expanduser())
    removed = remove_focus5_scan_root(path)
    _focus5_rerank_after_change()
    if removed:
        typer.echo(f"✓ Removed Focus 5 scan root: {expanded}")
    else:
        typer.echo(f"✓ Not a Focus 5 scan root: {expanded}")


@config_app.command("list-focus5-scan-roots")
def config_list_focus5_scan_roots() -> None:
    """List the directories the Focus 5 collector walks (effective, incl. defaults)."""
    for root in get_focus5_scan_roots():
        typer.echo(root)


@config_app.command("add-github-related-repo")
def config_add_github_related_repo(
    repo: str = typer.Argument(..., help="Central tracker repo in owner/name form"),
    related_repo: str = typer.Argument(..., help="Related implementation repo in owner/name form"),
) -> None:
    """Add an affiliate implementation repo for a central GitHub tracker repo."""
    normalized_repo = normalize_github_repo_name(repo)
    normalized_related = normalize_github_repo_name(related_repo)
    added = add_github_related_repo(normalized_repo, normalized_related)
    if added:
        typer.echo(f"✓ Added related GitHub repo for {normalized_repo}: {normalized_related}")
    else:
        typer.echo(f"✓ Related GitHub repo already configured for {normalized_repo}: {normalized_related}")


@config_app.command("remove-github-related-repo")
def config_remove_github_related_repo(
    repo: str = typer.Argument(..., help="Central tracker repo in owner/name form"),
    related_repo: str = typer.Argument(..., help="Related implementation repo in owner/name form"),
) -> None:
    """Remove an affiliate implementation repo from a central tracker repo."""
    normalized_repo = normalize_github_repo_name(repo)
    normalized_related = normalize_github_repo_name(related_repo)
    removed = remove_github_related_repo(normalized_repo, normalized_related)
    if removed:
        typer.echo(f"✓ Removed related GitHub repo for {normalized_repo}: {normalized_related}")
    else:
        typer.echo(f"✓ Related GitHub repo was not configured for {normalized_repo}: {normalized_related}")


@config_app.command("list-github-related-repos")
def config_list_github_related_repos(
    repo: str = typer.Argument(..., help="Central tracker repo in owner/name form"),
) -> None:
    """List affiliate implementation repos for a central GitHub tracker repo."""
    normalized_repo = normalize_github_repo_name(repo)
    repos = get_github_related_repos(normalized_repo)
    if not repos:
        typer.echo(f"No related GitHub repos configured for {normalized_repo}.")
        return
    for related_repo in repos:
        typer.echo(related_repo)


@config_app.command("set-project-priority")
def config_set_project_priority(
    name: str = typer.Argument(..., help="Canonical project name"),
    alias: list[str] = typer.Option([], "--alias", help="Project/client alias. Repeat for multiple aliases."),
    client: str = typer.Option("", "--client", help="Client or account label"),
    priority_tier: int | None = typer.Option(
        None, "--priority-tier", min=1, max=5, help="Priority tier: 1 is highest, 5 is lowest"
    ),
    value_score: int | None = typer.Option(None, "--value-score", min=1, max=10, help="Value score: 10 is highest"),
    value_level: str = typer.Option("", "--value-level", help="Value level, e.g. strategic or revenue-generating"),
    risk_level: str = typer.Option("", "--risk-level", help="Risk level, e.g. high, medium, low"),
) -> None:
    """Set local project/client priority metadata used by dashboards."""
    try:
        rule = set_project_priority_rule(
            name=name,
            aliases=alias,
            client=client,
            priority_tier=priority_tier,
            value_score=value_score,
            value_level=value_level,
            risk_level=risk_level,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"✓ Set project priority: {rule['name']}")


@config_app.command("remove-project-priority")
def config_remove_project_priority(
    name: str = typer.Argument(..., help="Canonical project name"),
) -> None:
    """Remove local project/client priority metadata by project name."""
    removed = remove_project_priority_rule(name)
    if removed:
        typer.echo(f"✓ Removed project priority: {name}")
    else:
        typer.echo(f"✓ Project priority was not configured: {name}")


@config_app.command("list-project-priorities")
def config_list_project_priorities() -> None:
    """List local project/client priority metadata."""
    rules = get_project_priority_rules()
    if not rules:
        typer.echo("No project priorities configured.")
        return
    for rule in rules:
        pieces = [
            rule["name"],
            f"tier={rule.get('priority_tier', 'n/a')}",
            f"value={rule.get('value_score', 'n/a')}",
        ]
        if rule.get("client"):
            pieces.append(f"client={rule['client']}")
        if rule.get("aliases"):
            pieces.append(f"aliases={', '.join(rule['aliases'])}")
        typer.echo(" | ".join(pieces))


@config_app.command("doctor")
def config_doctor() -> None:
    """Show the status of every credential and config source — with live GitHub validation."""
    from rebalance.ingest.github_scan import validate_github_token
    from rebalance.paths import resolve_database_path, DatabaseNotFoundError, resolve_secret_path

    ok = "✓"
    missing = "✗"

    def row(label: str, status: bool, detail: str = "") -> None:
        sym = ok if status else missing
        line = f"  {sym}  {label}"
        if detail:
            line += f"  ({detail})"
        typer.echo(line)

    from rebalance.ingest.config import KEYRING_SERVICE

    typer.echo("\n── Config file ─────────────────────────────")
    cfg_path = get_config_path()
    row("temp/rbos.config", cfg_path.exists(), str(cfg_path))

    typer.echo("\n── Keyring ──────────────────────────────────")
    try:
        import keyring as _kr

        _kr.get_password(KEYRING_SERVICE, "__probe__")
        row("OS keyring", True, f"service={KEYRING_SERVICE}  backend={type(_kr.get_keyring()).__name__}")
    except Exception as exc:
        row("OS keyring", False, f"unavailable — secrets fall back to rbos.config ({exc})")

    typer.echo("\n── GitHub ───────────────────────────────────")
    token, source = get_github_token_with_source()
    if token:
        result = validate_github_token(token)
        if result["valid"]:
            row("GitHub token", True, f"source={source}  login={result.get('login')}  scopes={result.get('scopes')}")
        elif result.get("rate_limited"):
            # Not "invalid": GitHub throttled the check, so the token was never tested. Saying
            # otherwise sends the operator to reissue a credential that is probably fine.
            row("GitHub token", False, f"source={source}  could not verify — {result.get('error', '')}")
        else:
            row("GitHub token", False, f"source={source}  invalid — {result.get('error', 'unknown error')}")
    else:
        row("GitHub token", False, "not configured — run: rebalance config set-github-token <PAT>")

    typer.echo("\n── Calendar OAuth ───────────────────────────")
    from rebalance.ingest.config import get_calendar_oauth_token_json

    cal_token_json = get_calendar_oauth_token_json()
    row(
        "Calendar OAuth (keyring)",
        bool(cal_token_json),
        "token stored in keyring" if cal_token_json else "not in keyring — using pickle fallback",
    )

    typer.echo("\n── Vault & database ─────────────────────────")
    vault = get_vault_path()
    row("Vault path", bool(vault), vault or "not set — run: rebalance config set-vault-path <path>")
    try:
        db = resolve_database_path()
        row("Database", True, str(db))
    except DatabaseNotFoundError:
        row("Database", False, "not found — run: rebalance refresh")

    typer.echo("\n── LLM API keys (env vars) ──────────────────")
    row("GEMINI_API_KEY / GOOGLE_API_KEY", bool(get_gemini_api_key()), "used by RepairFSM and dashboard synthesis")

    typer.echo("\n── Sleuth credentials ───────────────────────")
    try:
        get_sleuth_credentials()
        sleuth_path = resolve_secret_path("sleuth-web-api-production.env")
        if not sleuth_path.exists():
            sleuth_path = resolve_secret_path("sleuth-web-api-development.env")
        row("Sleuth env file", True, str(sleuth_path))
    except FileNotFoundError as exc:
        row("Sleuth env file", False, str(exc))
    except ValueError as exc:
        row("Sleuth env file (found but invalid)", False, str(exc))

    typer.echo("\n── Google Calendar OAuth ────────────────────")
    cal_path = resolve_secret_path("google-calendar.env")
    row("google-calendar.env", cal_path.exists(), str(cal_path))

    typer.echo("\n── Auth activity (last event per collector) ─")
    from rebalance.ingest import auth_log

    latest = auth_log.latest_event_by_source()
    if not latest:
        typer.echo("  ·  no auth events logged yet (temp/logs/auth_activity.jsonl)")
    else:
        for src in sorted(latest):
            entry = latest[src]
            event = entry.get("event", "")
            ts = str(entry.get("ts", ""))[:19].replace("T", " ")
            failed = event in auth_log.FAILURE_EVENTS
            row(f"{src}", not failed, f"last: {event} at {ts} UTC")

    typer.echo("\n── Power source & hardware ──────────────────")
    from rebalance.lib.power_ops import power_source_name
    from rebalance.ingest.config import get_defer_embeddings_on_battery

    p_source = power_source_name()
    defer_bat = get_defer_embeddings_on_battery()
    row(
        "Power source",
        True,
        f"{p_source} (defer_embeddings_on_battery={defer_bat})",
    )

    typer.echo("")


@config_app.command("set-github-token")
def config_set_github_token(
    token: str = typer.Argument(..., help="GitHub Personal Access Token (ghp_...)"),
) -> None:
    """Store GitHub PAT in local config (temp/rbos.config, gitignored)."""
    set_github_token(token)
    typer.echo(f"✓ GitHub token stored in {get_config_path()}")
    typer.echo("  Keep this file secret and never commit it.")


@config_app.command("get-github-token")
def config_get_github_token() -> None:
    """Check if GitHub token is available (config first, gh CLI fallback)."""
    token, source = get_github_token_with_source()
    if token:
        masked = token[:10] + "..." + token[-4:] if len(token) > 14 else "***"
        label = {"config": "stored PAT", "gh-cli": "via `gh auth token`"}.get(source or "", source or "unknown")
        typer.echo(f"✓ GitHub token available: {masked}  (source: {label})")
    else:
        typer.echo("✗ No GitHub token available. Either:")
        typer.echo("  rebalance config set-github-token <PAT>")
        typer.echo("  — or —")
        typer.echo("  gh auth login   (then it'll be picked up automatically)")


@config_app.command("clear-github-token")
def config_clear_github_token() -> None:
    """Remove stored PAT so the gh CLI fallback takes over (`gh auth token`)."""
    clear_github_token()
    typer.echo("✓ Stored PAT cleared. `get-github-token` will now fall back to gh CLI.")


@config_app.command("refresh-pulse-clone")
def config_refresh_pulse_clone(
    path: Path = typer.Option(..., "--path", help="This Mac's existing fleet checkout"),
) -> None:
    """Refresh the fleet checkout under its shared writer lock; never autostash."""
    from rebalance.ingest.pulse import PulseReconcileError, reconcile_pulse_mirror
    from rebalance.lib.git_ops import GitPublishLockError, GitSubprocessError

    try:
        reconcile_pulse_mirror(path)
    except (PulseReconcileError, GitPublishLockError, *GitSubprocessError, OSError) as exc:
        typer.echo(f"✗ Cannot refresh fleet checkout: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo("✓ fleet checkout refreshed")


@config_app.command("set-pulse")
def config_set_pulse(
    github_login: str = typer.Option("", "--github-login", help="GitHub login the pulse attributes work to"),
    target_path: Path = typer.Option(None, "--target-path", help="This Mac's clone of the pulse repo"),
    timezone: str = typer.Option("", "--timezone", help="IANA timezone for today/yesterday boundaries"),
) -> None:
    """Set the pulse publisher keys doctor reports as missing (GH-246)."""
    from rebalance.ingest.config import set_pulse_config

    if not (github_login or target_path or timezone):
        raise typer.BadParameter("pass at least one of --github-login, --target-path, --timezone")
    target = None
    if target_path:
        resolved = target_path.expanduser().resolve()
        if not (resolved / ".git").exists():
            raise typer.BadParameter(f"not a git clone: {resolved}")
        target = str(resolved)
    try:
        set_pulse_config(github_login=github_login or None, pulse_target_path=target, pulse_timezone=timezone or None)
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo("✓ pulse config updated — run `rebalance doctor` to verify")


@config_app.command("fleet-enroll")
def config_fleet_enroll(
    apply: bool = typer.Option(False, "--apply", help="Write the changes (default: preview only)"),
    print_clone: bool = typer.Option(
        False,
        "--print-clone",
        help="Print this Mac's pulse clone and exit: 0 found, 2 invalid/ambiguous config, 3 nothing configured",
    ),
) -> None:
    """Enroll this Mac in fleet mode, or repair an enrolled Mac's config (GH-325).

    Reads the clone path from this Mac's own config, whatever the folder is
    called. Previews by default; re-running on an enrolled Mac is the repair path.
    """
    from rebalance.ingest.config import get_pulse_config, set_pulse_config
    from rebalance.lib.git_ops import (
        collector_config_dir,
        discover_pulse_clone,
        fleet_enrollment_changes,
        fleet_settings,
        set_collector_values,
    )

    try:
        cfg = get_pulse_config(strict=True)
    except (ValueError, OSError) as exc:
        typer.echo(f"✗ {exc}", err=True)
        raise typer.Exit(2 if print_clone else 1) from exc
    if print_clone:
        try:
            clone = discover_pulse_clone(cfg)
        except (ValueError, OSError) as exc:
            typer.echo(f"✗ {exc}", err=True)
            raise typer.Exit(2)
        if clone is None:
            typer.echo("✗ no pulse clone configured on this Mac", err=True)
            raise typer.Exit(3)
        typer.echo(str(clone))
        return

    try:
        collector, pulse = fleet_enrollment_changes(cfg)
    except FileNotFoundError:
        typer.echo(
            f"✗ collector config not found ({collector_config_dir() / 'config.sh'}); "
            "install the fleet check-in collector first: bash experimental/git-pulse/install.sh",
            err=True,
        )
        raise typer.Exit(1)
    except (ValueError, OSError) as exc:
        typer.echo(f"✗ {exc}", err=True)
        raise typer.Exit(1)
    if not collector and not pulse:
        typer.echo("✓ already enrolled — nothing to change")
        return
    for key, value in collector.items():
        typer.echo(f"  collector config.sh: {key}={value}")
    for key, value in pulse.items():
        typer.echo(f"  rebalance config:    {key}={value}" if value != "" else f"  rebalance config:    remove {key}")
    if not apply:
        typer.echo("Preview only. Re-run with --apply to write these changes.")
        return
    collector_attempted = False
    pulse_attempted = False
    try:
        if collector:
            collector_attempted = True
            set_collector_values(collector)
        if pulse:
            pulse_attempted = True
            set_pulse_config(**pulse)
        fleet = fleet_settings(get_pulse_config(strict=True))
        if fleet is None:
            raise ValueError("fleet settings missing after enrollment")
    except (ValueError, OSError) as exc:
        typer.echo(f"✗ Enrollment incomplete: {exc}", err=True)
        if collector_attempted:
            typer.echo(
                "Collector update was attempted; inspect its current state. Recovery backup: "
                f"{collector_config_dir() / 'config.sh.bak-gh325'}",
                err=True,
            )
        if pulse_attempted:
            typer.echo(
                f"Rebalance settings write was attempted; inspect {get_config_path()} before retrying.", err=True
            )
        raise typer.Exit(1) from exc
    typer.echo(f"✓ enrolled as {fleet['device_id']} — run `rebalance doctor` to verify")


@config_app.command("set-sleuth")
def config_set_sleuth(
    base_url: str = typer.Option("", "--base-url", help="Sleuth Web API base URL"),
    token: str = typer.Option("", "--token", help="Sleuth Web API token"),
    workspace: str = typer.Option("", "--workspace", help="Sleuth workspace name"),
    from_env: Path = typer.Option(
        None,
        "--from-env",
        help="Import all three values from an existing sleuth-web-api env file.",
    ),
) -> None:
    """Store Sleuth Web API credentials in the OS keyring + rbos.config (launchd-reachable).

    Consistent with the GitHub token: keyring is the interactive primary, the
    config copy is the launchd fallback. Run this once per machine. Logs a
    `token_set` auth-log event + sidecar first-added metadata.
    """
    from rebalance.ingest.config import set_sleuth_credentials

    if from_env:
        p = from_env.expanduser()
        if not p.exists():
            raise typer.BadParameter(f"env file not found: {p}")
        vals: dict[str, str] = {}
        for raw in p.read_text(encoding="utf-8").splitlines():
            raw = raw.strip()
            if not raw or raw.startswith("#") or "=" not in raw:
                continue
            k, v = raw.split("=", 1)
            vals[k.strip()] = v.strip()
        base_url = base_url or vals.get("SLEUTH_WEB_API_BASE_URL", "")
        token = token or vals.get("SLEUTH_WEB_API_TOKEN", "")
        workspace = workspace or vals.get("SLEUTH_WORKSPACE_NAME", "")

    missing = [
        name
        for name, value in (
            ("--base-url", base_url),
            ("--token", token),
            ("--workspace", workspace),
        )
        if not value.strip()
    ]
    if missing:
        raise typer.BadParameter(f"missing required value(s): {', '.join(missing)} (pass them or use --from-env)")

    set_sleuth_credentials(base_url, token, workspace, source="manual")
    typer.echo(f"✓ Sleuth credentials stored in keyring + config (workspace: {workspace.strip()})")
    typer.echo("  Token kept secret. Run the same command on your other machines to replicate.")


@config_app.command("clear-sleuth")
def config_clear_sleuth() -> None:
    """Remove Sleuth credentials from keyring + rbos.config (env file untouched)."""
    from rebalance.ingest.config import clear_sleuth_credentials

    clear_sleuth_credentials()
    typer.echo("✓ Sleuth credentials cleared from keyring + config.")


@config_app.command("add-health-notice")
def config_add_health_notice(
    pattern: str = typer.Argument(
        ..., help="Check-name substring to demote, e.g. 'email data' or 'fleet:noel’s MacBook'"
    ),
) -> None:
    """Demote a health WARN to a 'notice' (shown on the dashboard, but not
    counted as 'collector attention needed'). Matches the check name as a
    case-insensitive substring. FAIL checks are never demoted."""
    if add_health_notice_pattern(pattern):
        typer.echo(f"health notice added: {pattern!r} ✓")
    else:
        typer.echo(f"health notice unchanged (blank or already present): {pattern!r}")


@config_app.command("remove-health-notice")
def config_remove_health_notice(
    pattern: str = typer.Argument(..., help="Exact notice pattern to remove"),
) -> None:
    """Remove a health-notice pattern (re-promotes matching WARNs to problems)."""
    if remove_health_notice_pattern(pattern):
        typer.echo(f"health notice removed: {pattern!r} ✓")
    else:
        typer.echo(f"no such health notice: {pattern!r}")


@config_app.command("list-health-notices")
def config_list_health_notices() -> None:
    """List the configured health-notice patterns."""
    patterns = get_health_notice_patterns()
    if not patterns:
        typer.echo("no health-notice patterns configured")
        return
    for p in patterns:
        typer.echo(f"  • {p}")


@config_app.command("set-gmail-method")
def config_set_gmail_method(
    method: str = typer.Argument(..., help="'oauth' (desktop OAuth token) or 'mcp' (Gmail MCP connector)"),
) -> None:
    """Choose how Gmail is ingested.

    - oauth: autonomous — `sync_gmail` fetches via the desktop OAuth token
      (set up with scripts/setup_gmail_oauth.py, stored in keyring). Works under
      launchd.
    - mcp: email_messages is populated by an agent using the Gmail MCP connector.
      No local credential needed, but requires an agent to trigger ingest.
    """
    try:
        set_gmail_ingest_method(method)
    except ValueError as exc:
        typer.echo(f"❌ {exc}")
        raise typer.Exit(1)
    typer.echo(f"gmail ingest method → {method.strip().lower()} ✓")
    if method.strip().lower() == "oauth":
        typer.echo("  Ensure a token exists: scripts/setup_gmail_oauth.py → migrate-to-keyring")


def _refresh_token_of(token_json: str | None) -> str:
    """Pull the stable refresh_token out of a serialized Google OAuth blob."""
    if not token_json:
        return ""
    import json as _json

    try:
        return str((_json.loads(token_json) or {}).get("refresh_token") or "")
    except (ValueError, TypeError):
        return ""


def _migrate_google_pickle_to_keyring(
    *,
    label: str,
    token_path: Path,
    get_keyring,
    set_keyring,
    missing_hint: str,
) -> None:
    """Sync a Google OAuth pickle file into keyring.

    Unlike a naive "skip if keyring already set", this detects a *freshly
    re-authed* pickle (different refresh_token than the keyring copy) and updates
    keyring from it — so the documented `setup_*_oauth.py → migrate-to-keyring`
    re-auth flow actually takes effect on a device that already had a keyring
    entry, instead of silently keeping the stale token.
    """
    import pickle

    try:
        keyring_blob = get_keyring()
        if not token_path.exists():
            if keyring_blob:
                typer.echo(f"{label}: already in keyring ✓")
            else:
                typer.echo(f"{label}: no token found — {missing_hint}")
            return

        with open(token_path, "rb") as f:
            creds = pickle.load(f)
        pickle_json = creds.to_json()

        if not keyring_blob:
            set_keyring(pickle_json, source="migrate", record=True)
            typer.echo(f"{label}: migrated pickle file → keyring ✓")
        elif _refresh_token_of(pickle_json) != _refresh_token_of(keyring_blob):
            set_keyring(pickle_json, source="reauth", record=True)
            typer.echo(f"{label}: refreshed keyring from newer pickle (re-auth) ✓")
        else:
            typer.echo(f"{label}: already in keyring ✓")
    except Exception as exc:  # noqa: BLE001
        typer.echo(f"{label}: skipped ({type(exc).__name__}: {exc})")


@config_app.command("migrate-to-keyring")
def config_migrate_to_keyring() -> None:
    """One-shot: move local credentials (calendar pickle, sleuth env file) into keyring.

    Run on each device after `git pull` to adopt the keyring credential model.
    Idempotent. The GitHub PAT can't be auto-migrated (it's a value only you have)
    — set it with `rebalance config set-github-token <PAT>`.
    """
    from rebalance.ingest import config as cfg

    # calendar: pickle → keyring
    from rebalance.ingest.calendar import TOKEN_PATH as CALENDAR_TOKEN_PATH

    _migrate_google_pickle_to_keyring(
        label="calendar",
        token_path=CALENDAR_TOKEN_PATH,
        get_keyring=cfg.get_calendar_oauth_token_json,
        set_keyring=cfg.set_calendar_oauth_token_json,
        missing_hint="run scripts/setup_calendar_oauth.py",
    )

    # gmail: pickle → keyring (mirrors calendar)
    from rebalance.ingest.gmail import TOKEN_PATH as GMAIL_TOKEN_PATH

    _migrate_google_pickle_to_keyring(
        label="gmail",
        token_path=GMAIL_TOKEN_PATH,
        get_keyring=cfg.get_gmail_oauth_token_json,
        set_keyring=cfg.set_gmail_oauth_token_json,
        missing_hint="run scripts/setup_gmail_oauth.py (or stay on the Gmail MCP connector: gmail_ingest_method=mcp)",
    )

    # sleuth: env file → keyring
    try:
        if cfg._keyring_get(cfg.SLEUTH_KEYRING_KEY):
            typer.echo("sleuth: already in keyring ✓")
        else:
            try:
                creds = cfg.get_sleuth_credentials()  # falls back to the env file
                cfg.set_sleuth_credentials(
                    creds["SLEUTH_WEB_API_BASE_URL"],
                    creds["SLEUTH_WEB_API_TOKEN"],
                    creds["SLEUTH_WORKSPACE_NAME"],
                    source="migrate",
                )
                typer.echo("sleuth: migrated env file → keyring ✓")
            except FileNotFoundError:
                typer.echo("sleuth: no source found — run `rebalance config set-sleuth ...`")
    except Exception as exc:  # noqa: BLE001
        typer.echo(f"sleuth: skipped ({type(exc).__name__}: {exc})")

    # github: report only (can't auto-migrate a token value)
    token, source = cfg.get_github_token_with_source()
    if source == "keyring":
        typer.echo("github: in keyring ✓")
    elif token:
        typer.echo(f"github: resolves via '{source}' — run `rebalance config set-github-token <PAT>` to keyring it")
    else:
        typer.echo("github: not configured — run `rebalance config set-github-token <PAT>`")

    typer.echo("\nDone. Verify with `rebalance doctor`. (Keyring is per-machine — run this on each device.)")


@config_app.command("migrate-secrets")
def config_migrate_secrets() -> None:
    """Phase 2: lift secret keys (github/figma/sleuth) out of repo-local rbos.config
    into the out-of-repo secret store.

    Per-machine and idempotent — for each key still in rbos.config it writes the
    keyring + secret store, verifies, then deletes the repo-local copy. Run on
    each device after `git pull`, then verify with `rebalance doctor`.
    """
    from rebalance.ingest import config as cfg

    results = cfg.migrate_repo_local_secrets()
    for key, status in results.items():
        typer.echo(f"{key}: {status}")
    # Phase 3: also retire legacy Google OAuth pickle files (JSON fallback only).
    for service, status in cfg.migrate_oauth_pickles().items():
        typer.echo(f"google-{service}-oauth: {status}")
    leftover = cfg.repo_local_secret_keys_present()
    if leftover:
        typer.echo(f"\n⚠ still in temp/rbos.config: {', '.join(leftover)} — see FAILED lines above")
    else:
        typer.echo("\n✓ temp/rbos.config holds no live secrets. Verify with `rebalance doctor`.")


@config_app.command("set-vault")
def config_set_vault(
    path: Path = typer.Argument(
        ..., exists=True, file_okay=False, dir_okay=True, help="Absolute path to the Obsidian vault root"
    ),
) -> None:
    """Store Obsidian vault path in local config (temp/rbos.config). Canonical source for all ingest/sync workflows."""
    resolved = str(path.expanduser().resolve())
    set_vault_path(resolved)
    typer.echo(f"✓ Vault path stored in {get_config_path()}")
    typer.echo(f"  vault_path = {resolved}")


@config_app.command("get-vault")
def config_get_vault() -> None:
    """Show the configured Obsidian vault path."""
    path = get_vault_path()
    if path:
        typer.echo(f"✓ Vault path: {path}")
    else:
        typer.echo("✗ Vault path not configured. Set it with:")
        typer.echo("  rebalance config set-vault <absolute-path>")


@config_app.command("show-config-path")
def config_show_config_path() -> None:
    """Show where configuration is stored."""
    path = get_config_path()
    typer.echo(f"Config file: {path}")
    typer.echo(f"Gitignored:  {path.parent.name}/ is in .gitignore")


@config_app.command("set-default-database")
def config_set_default_database(
    path: Path = typer.Argument(..., help="Absolute path to rebalance.db"),
) -> None:
    """Set the user-level default database path.

    Writes ``database_path`` to ~/.config/rebalance-os/config.json so any
    `rebalance` command run from any directory on this machine resolves to
    the right database without needing REBALANCE_DB in the shell rc.

    Resolution order (highest priority first):
      1. --database flag
      2. REBALANCE_DB env var
      3. Walk-up from cwd for a project marker (.git / pyproject.toml)
      4. This user-level default
    """
    from rebalance.paths import set_user_config_value

    abs_path = path.expanduser().resolve()
    if not abs_path.exists():
        typer.echo(f"[error] {abs_path} does not exist; refusing to write default")
        raise typer.Exit(2)
    config_file = set_user_config_value("database_path", str(abs_path))
    typer.echo(f"[+] wrote database_path={abs_path}")
    typer.echo(f"    to {config_file}")


@config_app.command("set-secrets-dir")
def config_set_secrets_dir(
    path: Path = typer.Argument(..., help="Absolute path to secrets directory"),
) -> None:
    """Set the user-level secrets directory.

    Writes ``secrets_dir`` to ~/.config/rebalance-os/config.json. Used when
    resolving env files like google-calendar.env, sleuth-web-api-development.env,
    etc.

    Resolution order:
      1. REBALANCE_SECRETS_DIR env var
      2. This user-level default
      3. ~/secrets (legacy fallback)
    """
    from rebalance.paths import set_user_config_value

    abs_path = path.expanduser().resolve()
    if not abs_path.exists():
        typer.echo(f"[error] {abs_path} does not exist; refusing to write default")
        raise typer.Exit(2)
    if not abs_path.is_dir():
        typer.echo(f"[error] {abs_path} is not a directory")
        raise typer.Exit(2)
    config_file = set_user_config_value("secrets_dir", str(abs_path))
    typer.echo(f"[+] wrote secrets_dir={abs_path}")
    typer.echo(f"    to {config_file}")


@config_app.command("show-defaults")
def config_show_defaults() -> None:
    """Show the layered path-resolution state (debug helper).

    Prints what every layer of the resolver currently sees, so you can tell
    *why* a particular DB or secret path is being used.
    """
    from rebalance.paths import get_user_config_summary

    summary = get_user_config_summary()
    for k, v in summary.items():
        typer.echo(f"  {k}: {v}")


@config_app.command("get-defer-embeddings-on-battery")
def config_get_defer_embeddings_on_battery() -> None:
    """Print whether ML embeddings are deferred when running on battery power."""
    from rebalance.ingest.config import get_defer_embeddings_on_battery

    val = get_defer_embeddings_on_battery()
    typer.echo(f"defer_embeddings_on_battery: {val}")


@config_app.command("set-defer-embeddings-on-battery")
def config_set_defer_embeddings_on_battery(
    enabled: bool = typer.Argument(..., help="True to defer embeddings on battery, False to allow"),
) -> None:
    """Configure whether ML embeddings are deferred when running on battery power."""
    from rebalance.ingest.config import set_defer_embeddings_on_battery

    set_defer_embeddings_on_battery(enabled)
    typer.echo(f"[+] set defer_embeddings_on_battery={enabled}")


# --- GitHub sync quota settings (GH-373) ---------------------------------------
# Three device-local settings for what the GitHub refresh spends. Each prints the key it
# wrote so the operator can see the name to put in rbos.config on the next device.


@config_app.command("get-github-sync-device-delay")
def config_get_github_sync_device_delay() -> None:
    """Print how many minutes the hourly GitHub refresh waits before its first GitHub request."""
    from rebalance.ingest.config import get_github_sync_device_delay_minutes

    typer.echo(f"github_sync_device_delay_minutes: {get_github_sync_device_delay_minutes()}")


@config_app.command("set-github-sync-device-delay")
def config_set_github_sync_device_delay(
    minutes: int = typer.Argument(..., help="Minutes to wait, 0-30; 0 disables the delay"),
) -> None:
    """Stagger this device's hourly GitHub refresh from others that share its quota."""
    from rebalance.ingest.config import (
        GITHUB_SYNC_DEVICE_DELAY_MAX_MINUTES,
        set_github_sync_device_delay_minutes,
    )

    try:
        set_github_sync_device_delay_minutes(minutes)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"[+] set github_sync_device_delay_minutes={minutes}")
    if minutes:
        typer.echo(
            f"    applies from the next hourly run; give each device a different value "
            f"(0-{GITHUB_SYNC_DEVICE_DELAY_MAX_MINUTES}), a different one on each device that shares the quota"
        )


@config_app.command("get-github-sync-metadata-max-age")
def config_get_github_sync_metadata_max_age() -> None:
    """Print how many hours a cached labels list is served without a request."""
    from rebalance.ingest.config import get_github_sync_metadata_max_age_hours

    typer.echo(f"github_sync_metadata_max_age_hours: {get_github_sync_metadata_max_age_hours()}")


@config_app.command("set-github-sync-metadata-max-age")
def config_set_github_sync_metadata_max_age(
    hours: float = typer.Argument(..., help="Hours to serve a cached labels list, 0 to revalidate every refresh"),
) -> None:
    """Set how long the hourly GitHub refresh serves a cached labels list without asking."""
    from rebalance.ingest.config import set_github_sync_metadata_max_age_hours

    try:
        set_github_sync_metadata_max_age_hours(hours)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"[+] set github_sync_metadata_max_age_hours={float(hours)}")


@config_app.command("get-github-sync-conditional-requests")
def config_get_github_sync_conditional_requests() -> None:
    """Print whether the GitHub sync asks GitHub whether a list changed before downloading it."""
    from rebalance.ingest.config import get_github_sync_conditional_requests_enabled

    typer.echo(f"github_sync_conditional_requests_enabled: {get_github_sync_conditional_requests_enabled()}")


@config_app.command("set-github-sync-conditional-requests")
def config_set_github_sync_conditional_requests(
    enabled: bool = typer.Argument(..., help="True to send conditional requests, False to download every list in full"),
) -> None:
    """Turn conditional requests in the GitHub sync on or off."""
    from rebalance.ingest.config import set_github_sync_conditional_requests_enabled

    try:
        set_github_sync_conditional_requests_enabled(enabled)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"[+] set github_sync_conditional_requests_enabled={enabled}")
