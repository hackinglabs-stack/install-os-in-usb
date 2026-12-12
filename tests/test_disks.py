"""Tests for removable drive detection."""

from __future__ import annotations

import json
import subprocess

from install_os_in_usb.core import disks

LSBLK_OUTPUT = {
    "blockdevices": [
        {"name": "sda", "model": "Samsung SSD", "size": "512110190592", "rm": False,
         "tran": "nvme", "type": "disk"},
        {"name": "sdb", "model": "SanDisk Ultra", "size": "64023257088", "rm": True,
         "tran": "usb", "type": "disk"},
        {"name": "sdb1", "model": None, "size": "64023257088", "rm": True,
         "tran": "usb", "type": "part"},
        {"name": "sdc", "model": None, "size": "32000000000", "rm": False,
         "tran": "usb", "type": "disk"},
    ]
}


def test_linux_lists_only_usb_or_removable_disks(monkeypatch):
    monkeypatch.setattr(disks.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        disks.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(LSBLK_OUTPUT), stderr=""
        ),
    )
    found = disks.list_removable_disks()
    devices = [d.device for d in found]
    assert devices == ["/dev/sdb", "/dev/sdc"]
    assert "/dev/sda" not in devices


def test_linux_converts_the_size_to_gigabytes(monkeypatch):
    monkeypatch.setattr(disks.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        disks.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(LSBLK_OUTPUT), stderr=""
        ),
    )
    sdb = next(d for d in disks.list_removable_disks() if d.device == "/dev/sdb")
    assert round(sdb.size_gb) == 64
    assert sdb.model == "SanDisk Ultra"


def test_linux_falls_back_when_the_model_is_missing(monkeypatch):
    monkeypatch.setattr(disks.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        disks.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(LSBLK_OUTPUT), stderr=""
        ),
    )
    sdc = next(d for d in disks.list_removable_disks() if d.device == "/dev/sdc")
    assert sdc.model == "Sconosciuto"


def test_linux_returns_nothing_when_lsblk_is_missing(monkeypatch):
    monkeypatch.setattr(disks.platform, "system", lambda: "Linux")

    def missing(cmd, **kwargs):
        raise FileNotFoundError("lsblk")

    monkeypatch.setattr(disks.subprocess, "run", missing)
    assert disks.list_removable_disks() == []


def test_unsupported_systems_report_no_disks(monkeypatch):
    monkeypatch.setattr(disks.platform, "system", lambda: "Darwin")
    assert disks.list_removable_disks() == []


def test_windows_parses_a_single_disk(monkeypatch):
    payload = {"Number": 2, "FriendlyName": "Kingston DataTraveler", "Size": 32000000000}
    monkeypatch.setattr(disks.platform, "system", lambda: "Windows")
    monkeypatch.setattr(
        disks.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(payload), stderr=""
        ),
    )
    found = disks.list_removable_disks()
    assert len(found) == 1
    assert found[0].device == r"\\.\PhysicalDrive2"
    assert found[0].model == "Kingston DataTraveler"


def test_windows_parses_several_disks(monkeypatch):
    payload = [
        {"Number": 1, "FriendlyName": "A", "Size": 16000000000},
        {"Number": 3, "FriendlyName": "B", "Size": 64000000000},
    ]
    monkeypatch.setattr(disks.platform, "system", lambda: "Windows")
    monkeypatch.setattr(
        disks.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(payload), stderr=""
        ),
    )
    assert [d.device for d in disks.list_removable_disks()] == [
        r"\\.\PhysicalDrive1",
        r"\\.\PhysicalDrive3",
    ]


def test_windows_handles_no_usb_disks(monkeypatch):
    monkeypatch.setattr(disks.platform, "system", lambda: "Windows")
    monkeypatch.setattr(
        disks.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="", stderr=""),
    )
    assert disks.list_removable_disks() == []


def test_disk_is_hashable_so_it_can_live_in_a_combo_box():
    disk = disks.Disk(device="/dev/sdz", model="Test", size_gb=8.0, removable=True)
    assert {disk, disk} == {disk}
