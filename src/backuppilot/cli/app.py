from __future__ import annotations

import signal
import sys
from pathlib import Path
from typing import Annotated

import click
import typer

from backuppilot.backup.diff import compare_entries
from backuppilot.backup.service import BackupService
from backuppilot.cli.render import console, err_console, print_json, snapshots_table, to_jsonable
from backuppilot.common.errors import BackupPilotError, ExitCode
from backuppilot.config.loader import merge_config
from backuppilot.config.models import BackupPilotConfig
from backuppilot.domain.enums import CompressionMode, OverwriteMode
from backuppilot.domain.models import RetentionPolicy
from backuppilot.restore.drill import run_drill
from backuppilot.restore.service import RestoreService
from backuppilot.retention.gc import GarbageCollector
from backuppilot.retention.service import RetentionService
from backuppilot.scanning.scanner import Scanner
from backuppilot.storage.lock import RepositoryLock
from backuppilot.storage.repository import Repository
from backuppilot.verification.verifier import Verifier
from backuppilot.version import __version__

app = typer.Typer(no_args_is_help=True, add_completion=False)


RepoOption = Annotated[Path, typer.Option("--repo", help="Repository path")]


def _repo(repo: Path) -> Repository:
    return Repository(repo)


def _config(repo: Repository) -> BackupPilotConfig:
    try:
        return repo.load_config()
    except Exception:
        return BackupPilotConfig()


@app.command()
def init(
    repo: RepoOption,
    source: Annotated[Path | None, typer.Option("--source")] = None,
    compression: Annotated[CompressionMode, typer.Option("--compression")] = CompressionMode.NONE,
    include: Annotated[list[str] | None, typer.Option("--include")] = None,
    exclude: Annotated[list[str] | None, typer.Option("--exclude")] = None,
) -> None:
    config = BackupPilotConfig(
        source=source,
        compression=compression,
        includes=include or [],
        excludes=exclude or [],
    )
    _repo(repo).create(config)
    console.print("Repository initialized")


@app.command()
def backup(
    repo: RepoOption,
    source: Annotated[Path | None, typer.Option("--source")] = None,
    name: Annotated[str | None, typer.Option("--name")] = None,
    include: Annotated[list[str] | None, typer.Option("--include")] = None,
    exclude: Annotated[list[str] | None, typer.Option("--exclude")] = None,
    max_file_size: Annotated[int | None, typer.Option("--max-file-size")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    repository = _repo(repo)
    config = merge_config(
        _config(repository),
        {"includes": include, "excludes": exclude, "max_file_size": max_file_size},
    )
    chosen_source = source or config.source
    if chosen_source is None:
        raise typer.BadParameter("source is required")
    result = BackupService(repository, config).run(chosen_source, name, dry_run, quiet=json_output)
    print_json(result.data | {"message": result.message}) if json_output else console.print(result.message)


@app.command()
def snapshots(repo: RepoOption, json_output: Annotated[bool, typer.Option("--json")] = False) -> None:
    repository = _repo(repo)
    repository.open()
    rows = [to_jsonable(snapshot) for snapshot in repository.database.list_snapshots()]
    print_json(rows) if json_output else snapshots_table(rows)


@app.command()
def show(
    repo: RepoOption,
    snapshot: Annotated[str, typer.Argument()],
    files: Annotated[bool, typer.Option("--files")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    repository = _repo(repo)
    repository.open()
    snap = repository.database.get_snapshot(snapshot)
    data = to_jsonable(snap)
    if files:
        data = {"snapshot": data, "files": repository.database.entries_for_snapshot(snap.id)}
    print_json(data) if json_output else console.print_json(data=to_jsonable(data))


@app.command()
def restore(
    repo: RepoOption,
    snapshot: Annotated[str, typer.Argument()],
    destination: Annotated[Path, typer.Option("--destination")],
    path: Annotated[str | None, typer.Option("--path")] = None,
    overwrite: Annotated[OverwriteMode, typer.Option("--overwrite")] = OverwriteMode.NEVER,
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    preserve_permissions: Annotated[bool, typer.Option("--preserve-permissions/--no-preserve-permissions")] = True,
    preserve_times: Annotated[bool, typer.Option("--preserve-times/--no-preserve-times")] = True,
    allow_symlinks: Annotated[bool, typer.Option("--allow-symlinks")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    repository = _repo(repo)
    config = _config(repository)
    result = RestoreService(repository, config).restore(
        snapshot,
        path,
        destination,
        overwrite,
        dry_run,
        preserve_permissions,
        preserve_times,
        allow_symlinks,
    )
    print_json(result.data | {"message": result.message}) if json_output else console.print(result.message)


@app.command()
def diff(
    repo: RepoOption,
    left: Annotated[str, typer.Argument()],
    right: Annotated[str | None, typer.Argument()] = None,
    current: Annotated[Path | None, typer.Option("--current")] = None,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    repository = _repo(repo)
    config = _config(repository)
    repository.open()
    left_snapshot = repository.database.get_snapshot(left)
    old_entries = repository.database.entries_for_snapshot(left_snapshot.id)
    if current is not None:
        new_entries = Scanner(current, repository.root, config.includes, config.excludes, config.max_file_size, config.hash_buffer_size).scan()
    elif right is not None:
        new_entries = repository.database.entries_for_snapshot(repository.database.get_snapshot(right).id)
    else:
        raise typer.BadParameter("provide right snapshot or --current")
    changes = compare_entries(old_entries, new_entries)
    logical_delta = sum(change.size for change in changes if change.type.value in {"added", "modified"})
    data = {"changes": changes, "logical_delta": logical_delta}
    print_json(data) if json_output else console.print_json(data=to_jsonable(data))


@app.command()
def verify(
    repo: RepoOption,
    snapshot: Annotated[str | None, typer.Option("--snapshot")] = None,
    metadata_only: Annotated[bool, typer.Option("--metadata-only")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    issues = Verifier(_repo(repo)).verify(snapshot, full=not metadata_only)
    if json_output:
        print_json({"ok": not issues, "issues": issues})
    elif issues:
        for issue in issues:
            console.print(f"{issue.code}: {issue.detail}")
    else:
        console.print("verification passed")
    if issues:
        raise typer.Exit(ExitCode.INTEGRITY)


@app.command()
def drill(
    repo: RepoOption,
    max_age_hours: Annotated[
        float | None,
        typer.Option("--max-age-hours", help="Fail when the latest snapshot is older"),
    ] = None,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Restore the latest snapshot to a temporary directory and compare every file."""
    repository = _repo(repo)
    report = run_drill(repository, _config(repository), max_age_hours)
    print_json(report) if json_output else console.print(report.summary())
    if not report.ok:
        raise typer.Exit(ExitCode.INTEGRITY)


@app.command()
def prune(
    repo: RepoOption,
    keep_last: Annotated[int, typer.Option("--keep-last")] = 0,
    newer_days: Annotated[int, typer.Option("--newer-days")] = 0,
    keep_named: Annotated[bool, typer.Option("--keep-named/--no-keep-named")] = True,
    daily: Annotated[int, typer.Option("--daily")] = 0,
    weekly: Annotated[int, typer.Option("--weekly")] = 0,
    monthly: Annotated[int, typer.Option("--monthly")] = 0,
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    yes: Annotated[bool, typer.Option("--yes")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    if not dry_run and not yes:
        raise typer.BadParameter("prune requires --yes unless --dry-run is used")
    policy = RetentionPolicy(keep_last, newer_days, keep_named, daily, weekly, monthly)
    result = RetentionService(_repo(repo)).prune(policy, dry_run)
    print_json(result.data | {"message": result.message}) if json_output else console.print(result.data)


@app.command()
def gc(
    repo: RepoOption,
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    yes: Annotated[bool, typer.Option("--yes")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    if not dry_run and not yes:
        raise typer.BadParameter("gc requires --yes unless --dry-run is used")
    result = GarbageCollector(_repo(repo)).collect(dry_run)
    print_json(result.data | {"message": result.message}) if json_output else console.print(result.data)


@app.command()
def stats(repo: RepoOption, json_output: Annotated[bool, typer.Option("--json")] = False) -> None:
    repository = _repo(repo)
    repository.open()
    data = repository.database.stats()
    print_json(data) if json_output else console.print(data)


@app.command()
def unlock(
    repo: RepoOption,
    remove_stale: Annotated[bool, typer.Option("--remove-stale")] = False,
    yes: Annotated[bool, typer.Option("--yes")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    repository = _repo(repo)
    config = _config(repository)
    lock = RepositoryLock(repository.lock_path, config.lock_stale_seconds)
    if remove_stale:
        if not yes:
            raise typer.BadParameter("unlock --remove-stale requires --yes")
        data = lock.remove_stale()
    else:
        data = lock.inspect()
    print_json(data) if json_output else console.print(to_jsonable(data) if data else "not locked")


@app.command("version")
def version_command() -> None:
    console.print(__version__)


def _handle_signal(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


def main() -> None:
    signal.signal(signal.SIGINT, _handle_signal)
    # systemd stops a service with SIGTERM. Without this the repository would stay locked.
    signal.signal(signal.SIGTERM, _handle_signal)
    try:
        # Without standalone mode the code of typer.Exit is returned, not raised.
        raise SystemExit(app(standalone_mode=False) or ExitCode.OK)
    except KeyboardInterrupt:
        err_console.print("interrupted")
        raise SystemExit(ExitCode.INTERRUPTED) from None
    except BackupPilotError as exc:
        err_console.print(str(exc))
        raise SystemExit(exc.exit_code) from None
    except click.ClickException as exc:
        exc.show(file=sys.stderr)
        raise SystemExit(exc.exit_code) from None
    except click.exceptions.Exit as exc:
        raise SystemExit(exc.exit_code) from None
    except Exception as exc:
        err_console.print(str(exc))
        raise SystemExit(ExitCode.UNEXPECTED) from None


if __name__ == "__main__":
    main()
