import subprocess as subp
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path, PureWindowsPath
from types import MappingProxyType

import ezrestic.restic_types as rt
from ezrestic import available_space


@dataclass(frozen=True)
class Restic:
    """Wraps Restic CLI, parsing the CLI's JSON output into clean objects"""

    class RepoType(Enum):
        LOCAL = auto()
        SFTP = auto()
        RCLONE = auto()
        OTHER = auto()

    restic_path: str

    @staticmethod
    def get_repo_type(locator: str) -> "Restic.RepoType":
        if Path(locator).is_absolute() or PureWindowsPath(locator).drive:
            return Restic.RepoType.LOCAL

        scheme, separator, _ = locator.partition(":")
        if not separator:
            return Restic.RepoType.LOCAL
        return {
            "sftp": Restic.RepoType.SFTP,
            "rclone": Restic.RepoType.RCLONE,
        }.get(scheme.lower(), Restic.RepoType.OTHER)

    def _call_on_repo(self, repo: "Repository", cmd: list[str] | str):
        if isinstance(cmd, str):
            cmd = [cmd]
        full_cmd = [
            self.restic_path,
            *cmd,
            "--password-file",
            str(repo.password_file),
            "--repo",
            repo.locator,
            "--json",
        ]
        try:
            res = subp.run(full_cmd, capture_output=True, check=False)
        except OSError as e:
            raise rt.ResticCommandError(
                f"Failed to invoke Restic executable: {self.restic_path}", str(e)
            ) from e
        if res.returncode != 0:
            raise rt.ResticError.from_process(res)
        return res


@dataclass(frozen=True)
class Repository:
    locator: str
    password_file: Path
    restic: Restic
    repo_type: Restic.RepoType = field(init=False)

    def __post_init__(self):
        object.__setattr__(self, "repo_type", self.restic.get_repo_type(self.locator))

    def init_repo(self) -> bool:
        """Builds the remote repo. Returns True if successful, errors if it fails"""
        _ = self.restic._call_on_repo(self, ["init"])
        # Result:
        # {'message_type': 'initialized',
        # 'id': 'ce25a3a09a...',
        # 'repository': './example'}
        print(f"Successfully initiated repo at {self.locator}")
        return True

    def get_snapshots(self, filters=None) -> list[rt.Snapshot]:
        """Fetches Snapshots stored on the specified repo"""
        if not filters:
            filters = []
        res = self.restic._call_on_repo(self, ["snapshots", *filters])
        return rt.Snapshot.list_from_output(res.stdout)

    def get_stats(self) -> rt.RepoStatsResult:
        res = self.restic._call_on_repo(self, ["stats"])
        res_size = self.restic._call_on_repo(self, ["stats", "--mode", "raw-data"])
        return rt.RepoStatsResult.from_stats_output(res.stdout, res_size.stdout)

    def backup(
        self, source_dir: Path, ignore_file: Path | None = None
    ) -> rt.SnapshotStats:
        """Calls restic to backup a source to a single destination"""
        self._check_repo_exists()
        cmd = ["backup", str(source_dir.absolute())]
        if ignore_file:
            cmd.extend(["--exclude-file", str(ignore_file)])
        res = self.restic._call_on_repo(self, cmd)
        return rt.SnapshotStats.from_backup_output(res.stdout)

    def check(self) -> rt.CheckResult:
        """Check repo status, returns suggusted prune/repair. May throw ResticError"""
        res = self.restic._call_on_repo(self, ["check"])
        return rt.CheckResult.from_output(res.stdout)

    def forget(self, weekly=4, monthly=6) -> rt.ForgetResult:
        """Delete old backups according to a keep-scheme"""
        # NOTE: grouping by host removes path grouping.
        # Restic seems to expect backups from multiple sources to be dumped in 1 repo,
        # I have seperate repos for each and don't want them seperated by path
        # (mostly to make immich prune properly)
        res = self.restic._call_on_repo(
            self,
            [
                "forget",
                "--keep-weekly",
                str(weekly),
                "--keep-monthly",
                str(monthly),
                "--group-by",
                "host",
            ],
        )
        return rt.ForgetResult.from_output(res.stdout)

    def prune(self) -> str:
        """Runs prune - returns raw output. TODO: No good way to parse it currently."""
        res = self.restic._call_on_repo(self, ["prune"])
        return res.stdout.decode("utf-8")

    def driveStats(self) -> available_space.DriveStats:
        match self.repo_type:
            # case Restic.RepoType.LOCAL:
            #     stats = available_space.local_get_drivestats()
            case Restic.RepoType.SFTP:
                parts = self.locator.split(":")
                return available_space.sftp_get_drivestats(parts[1], Path(parts[2]))
            case Restic.RepoType.RCLONE:
                parts = self.locator.split(":")
                return available_space.rclone_get_drivestats(parts[1], parts[2])
            case _:
                raise RuntimeError(
                    f"Cannot fetch DriveStats for repo Type {self.repo_type}"
                )

    # def restore(self, dest_folder: Path, snap_id="latest"):
    #     res = self.restic._call_on_repo(
    #         self,
    #         [
    #             "restore",
    #             "--target",
    #             str(dest_folder.resolve()),
    #         ],
    #     )

    def repo_stats_printout(self, include_recent_snaps: bool | int = True) -> str:
        res = f"--- Repo: {self.locator} ---\n"
        try:
            stats = self.get_stats()
            # can be true or non-zero int
            if include_recent_snaps:
                snaps = self.get_snapshots()
            else:
                snaps = []
        except rt.ResticError as e:
            return res + str(e)

        res += str(stats)
        if type(include_recent_snaps) == int:
            snaps = snaps[-include_recent_snaps:]
            snaps.reverse()
        res += "\n".join(str(s) for s in snaps)
        return res

    def _check_repo_exists(self) -> bool:
        """Raises exception if repo does not exist"""
        try:
            _ = self.restic._call_on_repo(self, ["cat", "config"])
        except rt.ResticError as e:
            if e.code == 10:
                return False
            raise
        return True


@dataclass(frozen=True)
class Source:
    """Represents a backup to be done, as stored in config.
    One source, multiple desitnations, with pre/post actions"""

    name: str
    dests: tuple[Repository, ...]
    source_dir: Path | None = None
    ignore_file: Path | None = None
    preaction: list[str] | None = None
    postaction: list[str] | None = None

    def run_backups(self, prune=False):
        """Runs preaction, backups, and postaction for this source.
        Pre/post actions are run with source dir as the working dir."""

        if self.source_dir is None:
            print(f"Cannot backup: {self.name} has no source folder")
            return

        try:
            if self.preaction:
                self._call_shell_action(self.preaction, self.source_dir)
            for dest in self.dests:
                try:
                    backup_snap_stats = dest.backup(self.source_dir, self.ignore_file)
                    print("Successful Backup:", dest.locator)
                    print(backup_snap_stats.short_print())
                    if prune:
                        prune_res = dest.forget()
                        dest.prune()
                        print(f"- pruned {len(prune_res.removed)} snapshots")
                    stats = dest.get_stats()
                    print("- Snapshots Stored:", stats.snapshots_count)
                    print("- Repo Size:", rt.size_fmt(stats.stored_size))
                except rt.ResticError as e:
                    print("FAILED to backup:", self.name)
                    print(e)
                print()
            if self.postaction:
                self._call_shell_action(self.postaction, self.source_dir)
        except subp.CalledProcessError as e:
            print(f"Error calling action: {e.args[1]}\n{e.returncode}: {e.output}")

    def all_repo_printouts(self, **kwargs) -> str:
        """returns a string printout of the status of each configured repo."""
        return "\n".join(d.repo_stats_printout(**kwargs) for d in self.dests)

    def _call_shell_action(
        self, action: list[str], working_dir: Path | None = None
    ) -> bool:
        """runs pre/post action (space delimited )"""
        subp.run(action, check=True, cwd=str(working_dir))
        return True


@dataclass(frozen=True)
class BackupList:
    # stored for late-init repos (ex. status)
    restic_inst: Restic
    sources: Mapping[str, Source]

    def __post_init__(self):
        object.__setattr__(
            self,
            "sources",
            MappingProxyType(dict(self.sources)),
        )

    @dataclass(frozen=True)
    class LoadingError(Exception):
        message: str

    @classmethod
    def from_config_file(cls, config_file: Path) -> "BackupList":
        try:
            # read config from file
            config_file = config_file.resolve()
            config = tomllib.loads(config_file.read_text())
            config_dir = config_file.parent

            # get global configs
            pass_file = cls._resolve_relative_to(
                config_dir, config.pop("restic_pass_file")
            )
            restic_path = config.pop("restic_path", "restic")
            if restic_path != "restic":
                restic_path = str(cls._resolve_relative_to(config_dir, restic_path))
            restic = Restic(str(restic_path))

            # load sources
            src: dict[str, dict] = config.pop("src")
            sources: dict[str, Source] = {}
            for src_name, data in src.items():
                src_dir = data.pop("source_dir", None)
                ignore_file = data.pop("ignore_file", None)
                if src_dir is not None:
                    src_dir = cls._resolve_relative_to(config_dir, src_dir)

                ignore_file = (
                    cls._resolve_relative_to(src_dir, ignore_file)
                    if (ignore_file and src_dir)
                    else None
                )

                repositories = [
                    Repository(
                        cls._resolve_repo_locator(locator, config_dir),
                        pass_file,
                        restic,
                    )
                    for locator in data.pop("dests")
                ]
                sources[src_name] = Source(
                    name=src_name,
                    source_dir=src_dir,
                    ignore_file=ignore_file,
                    dests=tuple(repositories),
                    **data,
                )
            return cls(restic, MappingProxyType(sources))
        except FileNotFoundError:
            raise BackupList.LoadingError(
                f"No config file found at {config_file.resolve()}"
            )
        except tomllib.TOMLDecodeError as e:
            raise BackupList.LoadingError(f"Failed to load config file:\n{e}")
        except KeyError as e:
            raise BackupList.LoadingError(
                f"Failed to load config file:\nMissing field: {e}"
            )

    @staticmethod
    def _resolve_relative_to(relative_to: Path, value: str | Path) -> Path:
        """If given a relative path as [value], resolve it as a child of [relative_to]"""
        path = Path(value)
        if path.is_absolute():
            return path
        return (relative_to / path).resolve()

    @staticmethod
    def _resolve_repo_locator(locator: str, config_dir: Path) -> str:
        if Restic.get_repo_type(locator) is Restic.RepoType.LOCAL:
            return str(BackupList._resolve_relative_to(config_dir, locator))
        return locator

    def run_all_backups(self, prune: bool = False):
        """called by 'run' command"""
        for source in self.sources.values():
            source.run_backups(prune)


def get_source_status(source: Source, verbose: bool) -> None:
    """Print the status of every repository configured for a source."""
    snapshot_ct = True if verbose else 3
    print(source.all_repo_printouts(include_recent_snaps=snapshot_ct))


def get_dest_status(repo: Repository, verbose: bool) -> None:
    """Print the status of one repository using the supplied password file."""
    snapshot_ct = True if verbose else 3
    print(repo.repo_stats_printout(include_recent_snaps=snapshot_ct))
