"""The checks before writing: read-only, one outcome per topic, no drive needed."""

from __future__ import annotations

import os
import zipfile

import pytest

from install_os_in_usb.backends import preflight
from install_os_in_usb.backends.base import InstallMode, Requirement
from install_os_in_usb.backends.preflight import Status, Topic
from install_os_in_usb.core.disks import Disk

DRIVE = Disk(device="/dev/sdz", model="Test Drive", size_gb=64.0, removable=True)
SMALL = Disk(device="/dev/sdy", model="Small", size_gb=4.0, removable=True)


@pytest.fixture(autouse=True)
def quiet_host(monkeypatch):
    monkeypatch.setattr(preflight.registry, "host_problem", lambda mode: "")
    monkeypatch.setattr(preflight.disks, "disks_holding", lambda path: set())
    monkeypatch.setattr(
        preflight.registry, "check_requirements", lambda mode: [Requirement("QEMU", True)]
    )


def iso(tmp_path, name: str = "système test.iso") -> str:
    path = tmp_path / name
    data = bytearray(16 * 2048 + 2048)
    data[16 * 2048 : 16 * 2048 + 6] = b"\x01CD001"
    path.write_bytes(bytes(data))
    return str(path)


def by_topic(checks):
    return {c.topic: c for c in checks}


def test_one_outcome_per_topic_in_order(tmp_path):
    checks = preflight.run(iso(tmp_path), DRIVE, InstallMode.VM)
    assert [c.topic for c in checks] == list(Topic)
    assert [c.status for c in checks] == [Status.OK] * 4
    assert not preflight.blocked(checks)


def test_the_checks_never_write(tmp_path, monkeypatch):
    path = iso(tmp_path)
    before = os.stat(path)
    real_open = open

    def read_only(file, mode="r", *args, **kwargs):
        assert not set(mode) & set("wax+"), f"opened {file} for writing"
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr("builtins.open", read_only)
    for mode in InstallMode:
        preflight.run(path, DRIVE, mode)
    after = os.stat(path)
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)


def test_missing_requirements_block(monkeypatch, tmp_path):
    monkeypatch.setattr(
        preflight.registry,
        "check_requirements",
        lambda mode: [Requirement("QEMU", False), Requirement("swtpm", False, optional=True)],
    )
    check = preflight.check_requirements(InstallMode.VM)
    assert check.status is Status.PROBLEM
    assert "QEMU" in check.detail
    assert "swtpm" not in check.detail


def test_a_missing_optional_tool_is_only_a_warning(monkeypatch):
    monkeypatch.setattr(
        preflight.registry,
        "check_requirements",
        lambda mode: [Requirement("QEMU", True), Requirement("swtpm", False, optional=True)],
    )
    check = preflight.check_requirements(InstallMode.VM)
    assert check.status is Status.WARNING
    assert "swtpm" in check.detail


@pytest.mark.parametrize(
    ("content", "status"),
    [(None, Status.PROBLEM), (b"", Status.PROBLEM), (b"x" * 40000, Status.WARNING)],
)
def test_image_problems(tmp_path, content, status):
    path = tmp_path / "file.iso"
    if content is not None:
        path.write_bytes(content)
    assert preflight.check_image(str(path), InstallMode.VM).status is status


def test_no_image_chosen_blocks():
    assert preflight.check_image("", InstallMode.VM).status is Status.PROBLEM


def test_a_disk_image_reports_its_unpacked_size(tmp_path):
    raw = tmp_path / "flex.bin"
    raw.write_bytes(b"\0" * 4096)
    packed = tmp_path / "flex.zip"
    with zipfile.ZipFile(packed, "w") as archive:
        archive.write(raw, "flex.bin")
    check = preflight.check_image(str(packed), InstallMode.IMAGE)
    assert check.status is Status.OK
    assert check.topic is Topic.IMAGE


def test_a_gzip_image_size_is_a_warning_not_a_guess(tmp_path):
    import gzip

    path = tmp_path / "flex.bin.gz"
    with gzip.open(path, "wb") as handle:
        handle.write(b"\0" * 4096)
    assert preflight.check_image(str(path), InstallMode.IMAGE).status is Status.WARNING
    space = preflight.check_space(str(path), DRIVE, InstallMode.IMAGE)
    assert space.status is Status.WARNING


def test_the_host_problem_blocks(monkeypatch, tmp_path):
    monkeypatch.setattr(preflight.registry, "host_problem", lambda mode: "Only from Windows.")
    check = preflight.check_compatibility(iso(tmp_path), DRIVE, InstallMode.WINDOWS_OFFLINE)
    assert (check.status, check.detail) == (Status.PROBLEM, "Only from Windows.")


def test_the_drive_holding_the_image_blocks(monkeypatch, tmp_path):
    monkeypatch.setattr(preflight.disks, "disks_holding", lambda path: {DRIVE.device})
    check = preflight.check_compatibility(iso(tmp_path), DRIVE, InstallMode.VM)
    assert check.status is Status.PROBLEM
    assert DRIVE.device in check.detail


@pytest.mark.parametrize(
    ("name", "mode"),
    [("flex.bin", InstallMode.VM), ("debian.iso", InstallMode.IMAGE)],
)
def test_an_image_of_the_other_kind_is_a_warning(tmp_path, name, mode):
    path = tmp_path / name
    path.write_bytes(b"\0" * 4096)
    assert preflight.check_compatibility(str(path), DRIVE, mode).status is Status.WARNING


def test_space_needs_a_drive_and_an_image(tmp_path):
    assert preflight.check_space(iso(tmp_path), None, InstallMode.VM).status is Status.PROBLEM
    assert preflight.check_space("", DRIVE, InstallMode.VM).status is Status.PROBLEM


def test_a_small_drive_blocks_with_the_backend_message(tmp_path):
    check = preflight.check_space(iso(tmp_path), SMALL, InstallMode.VM)
    assert check.status is Status.PROBLEM
    assert SMALL.device in check.detail


def test_a_disk_image_larger_than_the_drive_blocks(tmp_path):
    path = tmp_path / "big.img"
    with open(path, "wb") as handle:
        handle.truncate(5 * 10**9)
    check = preflight.check_space(str(path), SMALL, InstallMode.IMAGE)
    assert check.status is Status.PROBLEM


def test_unicode_and_spaces_in_the_path(tmp_path):
    folder = tmp_path / "Immagini di prova àèìòù"
    folder.mkdir()
    checks = preflight.run(iso(folder, "ubuntu 24.04 «test».iso"), DRIVE, InstallMode.VM)
    assert not preflight.blocked(checks)
