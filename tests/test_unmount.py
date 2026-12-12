"""Tests for releasing the target drive."""

from __future__ import annotations

import json
import subprocess

import pytest

from install_os_in_usb.backends.base import BackendError
from install_os_in_usb.core import unmount

LSBLK_TREE = {
    "blockdevices": [
        {
            "path": "/dev/sdz",
            "type": "disk",
            "mountpoint": None,
            "children": [
                {"path": "/dev/sdz1", "type": "part", "mountpoint": "/media/usb"},
                {"path": "/dev/sdz2", "type": "part", "mountpoint": None},
            ],
        }
    ]
}


def fake_lsblk(monkeypatch, tree=LSBLK_TREE):
    def run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(tree), stderr="")

    monkeypatch.setattr(unmount.subprocess, "run", run)
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")


# ----------------------------------------------------------------------
def test_partitions_of_lists_every_partition(monkeypatch):
    fake_lsblk(monkeypatch)
    assert unmount.partitions_of("/dev/sdz") == ["/dev/sdz1", "/dev/sdz2"]


def test_mounted_partitions_lists_only_the_mounted_ones(monkeypatch):
    fake_lsblk(monkeypatch)
    assert unmount.mounted_partitions("/dev/sdz") == ["/dev/sdz1"]


def test_partitions_of_survives_broken_json(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        unmount.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="not json", stderr=""),
    )
    assert unmount.partitions_of("/dev/sdz") == []


def test_partitions_of_survives_a_missing_lsblk(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")

    def missing(cmd, **kwargs):
        raise FileNotFoundError("lsblk")

    monkeypatch.setattr(unmount.subprocess, "run", missing)
    assert unmount.partitions_of("/dev/sdz") == []


def test_partitions_of_is_empty_off_linux(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")
    assert unmount.partitions_of("/dev/sdz") == []


# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("device", "expected"),
    [
        (r"\\.\PhysicalDrive0", 0),
        (r"\\.\PhysicalDrive12", 12),
        (r"\\.\physicaldrive3", 3),
        ("/dev/sdz", None),
        ("", None),
    ],
)
def test_windows_disk_number(device, expected):
    assert unmount.windows_disk_number(device) == expected


# ----------------------------------------------------------------------
def test_release_disk_reports_when_nothing_is_mounted(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")
    monkeypatch.setattr(unmount, "mounted_partitions", lambda device: [])
    assert unmount.release_disk("/dev/sdz") == ["Nessuna partizione montata su /dev/sdz."]


def test_release_disk_unmounts_every_mounted_partition(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")
    monkeypatch.setattr(unmount, "mounted_partitions", lambda device: ["/dev/sdz1", "/dev/sdz2"])
    monkeypatch.setattr(unmount, "_unmount_linux_partition", lambda part: True)
    messages = unmount.release_disk("/dev/sdz")
    assert messages == ["Smontata /dev/sdz1.", "Smontata /dev/sdz2."]


def test_release_disk_raises_when_a_partition_stays_mounted(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")
    monkeypatch.setattr(unmount, "mounted_partitions", lambda device: ["/dev/sdz1"])
    monkeypatch.setattr(unmount, "_unmount_linux_partition", lambda part: False)
    with pytest.raises(BackendError, match="/dev/sdz1"):
        unmount.release_disk("/dev/sdz")


def test_unmount_falls_back_from_udisksctl_to_umount(monkeypatch):
    attempted: list[list[str]] = []

    def run(cmd, **kwargs):
        attempted.append(cmd)
        code = 1 if cmd[0] == "udisksctl" else 0
        return subprocess.CompletedProcess(cmd, code, stdout="", stderr="")

    monkeypatch.setattr(unmount.subprocess, "run", run)
    assert unmount._unmount_linux_partition("/dev/sdz1") is True
    assert attempted[0][0] == "udisksctl"
    assert attempted[1][0] == "umount"


def test_unmount_reports_failure_when_every_tool_fails(monkeypatch):
    monkeypatch.setattr(
        unmount.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="busy"),
    )
    assert unmount._unmount_linux_partition("/dev/sdz1") is False


# ----------------------------------------------------------------------
def test_release_disk_takes_a_windows_disk_offline(monkeypatch):
    calls: list[list[str]] = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")
    monkeypatch.setattr(unmount.subprocess, "run", run)
    messages = unmount.release_disk(r"\\.\PhysicalDrive4")
    assert messages == ["Disco 4 messo offline."]
    assert "Set-Disk -Number 4 -IsOffline $true" in calls[0][-1]


def test_release_disk_rejects_an_unknown_windows_device(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")
    with pytest.raises(BackendError, match="non riconosciuto"):
        unmount.release_disk("D:")


def test_release_disk_reports_a_failing_powershell(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")
    monkeypatch.setattr(
        unmount.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Accesso negato"),
    )
    with pytest.raises(BackendError, match="amministratore"):
        unmount.release_disk(r"\\.\PhysicalDrive1")


def test_release_disk_rejects_other_systems(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Darwin")
    with pytest.raises(BackendError, match="non supportato"):
        unmount.release_disk("/dev/disk2")


# ----------------------------------------------------------------------
# Putting the drive back
# ----------------------------------------------------------------------
def test_restore_disk_does_nothing_on_linux(monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")
    monkeypatch.setattr(unmount.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    assert unmount.restore_disk("/dev/sdz") == []
    assert calls == []


def test_restore_disk_brings_a_windows_disk_back_online(monkeypatch):
    calls: list[list[str]] = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")
    monkeypatch.setattr(unmount.subprocess, "run", run)
    assert unmount.restore_disk(r"\\.\PhysicalDrive2") == ["Disco 2 rimesso online."]
    assert "Set-Disk -Number 2 -IsOffline $false" in calls[0][-1]


def test_restore_disk_warns_instead_of_raising(monkeypatch):
    # It runs in a finally block: a failure here must not hide the real result.
    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")
    monkeypatch.setattr(
        unmount.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="denied"),
    )
    messages = unmount.restore_disk(r"\\.\PhysicalDrive2")
    assert messages and "rimasto offline" in messages[0]


def test_restore_disk_survives_a_missing_powershell(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")

    def missing(cmd, **kwargs):
        raise FileNotFoundError("powershell")

    monkeypatch.setattr(unmount.subprocess, "run", missing)
    assert unmount.restore_disk(r"\\.\PhysicalDrive2")[0].startswith("Attenzione")


def test_restore_disk_ignores_an_unknown_device(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")
    assert unmount.restore_disk("D:") == []
