import subprocess
from pathlib import Path

import pytest

from ezrestic.available_space import (
    DriveStats,
    rclone_get_drivestats,
    sftp_get_drivestats,
)


def test_sftp_get_drivestats_runs_df_over_sftp(monkeypatch):
    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(
            args,
            0,
            stdout=(
                'sftp> df "/mnt/backups/zotero"\n'
                "        Size         Used        Avail       (root)    %Capacity\n"
                "   104792064     40862336     63929728     63929728          38%\n"
            ),
            stderr="",
        )

    monkeypatch.setattr("ezrestic.available_space.subprocess.run", fake_run)

    stats = sftp_get_drivestats("opc_backups", Path("/mnt/backups/zotero"))

    assert stats == DriveStats(
        path="/mnt/backups/zotero",
        fsused=40862336 * 1024,
        fssize=104792064 * 1024,
        fsfree=63929728 * 1024,
    )
    assert calls == [
        (
            [
                "sftp",
                "-q",
                "-b",
                "-",
                "-oBatchMode=yes",
                "opc_backups",
            ],
            {
                "capture_output": True,
                "check": True,
                "text": True,
                "input": 'df "/mnt/backups/zotero"\n',
            },
        )
    ]


@pytest.mark.parametrize(
    "output", ["", "header only\n", "sftp> df /backup\nNo stats\n"]
)
def test_sftp_get_drivestats_rejects_malformed_df_output(monkeypatch, output):
    def fake_run(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, stdout=output, stderr="")

    monkeypatch.setattr("ezrestic.available_space.subprocess.run", fake_run)

    with pytest.raises(RuntimeError, match="Failed to retrieve stats from opc_backups"):
        sftp_get_drivestats("opc_backups", Path("/backup"))


def test_sftp_get_drivestats_reports_connection_failure(monkeypatch):
    def fake_run(args, **kwargs):
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr("ezrestic.available_space.subprocess.run", fake_run)

    with pytest.raises(RuntimeError, match="Failed to reach endpoint opc_backups"):
        sftp_get_drivestats("opc_backups", Path("/backup"))


def test_rclone_get_drivestats_parses_about_json(monkeypatch):
    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(
            args,
            0,
            stdout='{"used": 42, "total": 100, "free": 58}',
            stderr="",
        )

    monkeypatch.setattr("ezrestic.available_space.subprocess.run", fake_run)

    stats = rclone_get_drivestats("opcbackup", "immich")

    assert stats == DriveStats(
        path="opcbackup:immich",
        fsused=42,
        fssize=100,
        fsfree=58,
    )
    assert calls == [
        (
            ["rclone", "about", "opcbackup:immich", "--json"],
            {"capture_output": True, "check": True, "text": True},
        )
    ]


def test_rclone_get_drivestats_reports_missing_quota_field(monkeypatch):
    def fake_run(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, stdout='{"used": 42}', stderr="")

    monkeypatch.setattr("ezrestic.available_space.subprocess.run", fake_run)

    with pytest.raises(RuntimeError, match="Failed to retrieve stats from remote"):
        rclone_get_drivestats("remote", "backup")


def test_rclone_get_drivestats_reports_invalid_json(monkeypatch):
    def fake_run(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, stdout="not json", stderr="")

    monkeypatch.setattr("ezrestic.available_space.subprocess.run", fake_run)

    with pytest.raises(RuntimeError, match="Failed to retrieve stats from remote"):
        rclone_get_drivestats("remote", "backup")


def test_rclone_get_drivestats_reports_command_failure(monkeypatch):
    def fake_run(args, **kwargs):
        raise FileNotFoundError("rclone not found")

    monkeypatch.setattr("ezrestic.available_space.subprocess.run", fake_run)

    with pytest.raises(RuntimeError, match="Failed to reach endpoint remote"):
        rclone_get_drivestats("remote", "backup")
