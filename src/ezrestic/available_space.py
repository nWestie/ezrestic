import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class DriveStats:
    path: str
    fsused: int
    fssize: int
    fsfree: int

    @classmethod
    def from_dict(cls, json: dict[str, Any]) -> "DriveStats":
        return cls(**json)

    def free_percent(self)->float:
        return self.fsfree/self.fssize


def sftp_get_drivestats(remote: str, path: Path) -> DriveStats:
    remote_path = path.as_posix()
    if "\n" in remote_path or "\r" in remote_path:
        raise RuntimeError(f"Failed to retrieve stats from {remote}")
    quoted_path = '"' + remote_path.replace("\\", "\\\\").replace('"', '\\"') + '"'
    try:
        result = subprocess.run(
            [
                "sftp",
                "-q",
                "-b",
                "-",
                "-oBatchMode=yes",
                remote,
            ],
            capture_output=True,
            check=True,
            text=True,
            input=f"df {quoted_path}\n",
        )
        output_lines = result.stdout.splitlines()
        if not output_lines:
            raise ValueError("SFTP df output is empty")

        stats_fields = output_lines[-1].split()
        if len(stats_fields) != 5:
            raise ValueError("SFTP df output has an invalid stats row")

        size, s_used, s_free = (int(value) * 1024 for value in stats_fields[:3])
        return DriveStats.from_dict(
            {
                "path": remote_path,
                "fsused": s_used,
                "fssize": size,
                "fsfree": s_free,
            }
        )
    except (subprocess.CalledProcessError, OSError) as error:
        raise RuntimeError(f"Failed to reach endpoint {remote}") from error
    except ValueError as error:
        raise RuntimeError(f"Failed to retrieve stats from {remote}") from error


def rclone_get_drivestats(remote: str, path: str) -> DriveStats:
    target = f"{remote}:{path}"
    try:
        result = subprocess.run(
            ["rclone", "about", target, "--json"],
            capture_output=True,
            check=True,
            text=True,
        )
        data = json.loads(result.stdout)
        return DriveStats.from_dict(
            {
                "path": target,
                "fsused": data["used"],
                "fssize": data["total"],
                "fsfree": data["free"],
            }
        )
    except (subprocess.CalledProcessError, OSError) as error:
        raise RuntimeError(f"Failed to reach endpoint {remote}") from error
    except (json.JSONDecodeError, KeyError) as error:
        raise RuntimeError(f"Failed to retrieve stats from {remote}") from error
