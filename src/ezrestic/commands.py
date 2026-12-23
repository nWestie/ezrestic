import sys
from pathlib import Path

import click

import ezrestic.ez_restic as ez


@click.group(name="EZ-Restic", no_args_is_help=True)
@click.version_option(prog_name="EZ-Restic", message="%(prog)s  v%(version)s")
@click.option(
    "-c",
    "--config-file",
    type=click.Path(path_type=Path, dir_okay=False),
    help="Path to the backup configuration.",
)
@click.pass_context
def app(ctx: click.Context, config_file: Path | None) -> None:
    """Configure and run backups with Restic."""
    ctx.ensure_object(dict)
    ctx.obj["config_file"] = config_file


def _load_backup_list(ctx: click.Context) -> ez.BackupList:
    config_file: Path | None = ctx.obj["config_file"]
    if config_file is None:
        config_file = Path("backups.toml")
        print("Warn: falling back to default config file:")
        print(" ", config_file.absolute())
    try:
        backups = ez.BackupList.from_config_file(config_file)
    except ez.BackupList.LoadingError as e:
        print(e.message, file=sys.stderr)
        raise click.exceptions.Exit(1) from e
    return backups


@app.command("backup")
@click.option(
    "--source",
    "-s",
    help="Back up only a single source from the configuration.",
)
@click.option(
    "--all",
    "-a",
    "all_sources",
    is_flag=True,
    help="Back up all sources listed in the configuration.",
)
@click.option(
    "--no-prune",
    is_flag=True,
    help="Skip the pruning stage after backup.",
)
@click.pass_context
def backup_command(
    ctx: click.Context,
    source: str | None,
    all_sources: bool,
    no_prune: bool,
) -> None:
    """Run a backup."""
    if source is not None and all_sources:
        raise click.UsageError(
            "--source and --all cannot be used together",
        )
    if source is None and not all_sources:
        raise click.UsageError(
            "exactly one of --source or --all is required",
        )
    backups = _load_backup_list(ctx)
    if all_sources:
        backups.run_all_backups(prune = not no_prune)
    elif source not in backups.sources:
        raise click.BadParameter(f"unknown source: {source}", param_hint="--source")
    else:
        assert source is not None
        backups.sources[source].run_backups(prune=not no_prune)


@app.command("status")
@click.option(
    "--source",
    "-s",
    help="Status of all destinations for a source.",
)
@click.option(
    "--dest",
    "-d",
    help="Status of a single repository.",
)
@click.option(
    "--pass-file",
    "-p",
    "pass_file",
    type=click.Path(path_type=Path, dir_okay=False),
    help="Path to the repository password file.",
)
@click.option("--verbose", "-v", is_flag=True)
@click.pass_context
def status_command(
    ctx: click.Context,
    source: str | None,
    dest: str | None,
    pass_file: Path | None,
    verbose: bool,
) -> None:
    """Print status for a configured source or a single destination."""
    if source is None and dest is None:
        raise click.UsageError("exactly one of --source or --dest is required")
    if source is not None and dest is not None:
        raise click.UsageError(
            "--source and --dest cannot be used together",
        )
    if dest is not None and pass_file is None:
        raise click.UsageError(
            "--pass-file is required with --dest",
        )

    backups = _load_backup_list(ctx)
    if source is not None:
        source_obj = backups.sources.get(source)
        if source_obj is None:
            raise click.BadParameter(f"unknown source: {source}", param_hint="--source")
        ez.get_source_status(source_obj, verbose)
    else:
        assert dest is not None
        assert pass_file is not None
        repo = ez.Repository(dest, pass_file, backups.restic_inst)
        ez.get_dest_status(repo, verbose)
