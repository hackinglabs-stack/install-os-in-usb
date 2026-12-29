"""The launcher's refusal to open an image this Linux PC is already running from.

Everything here runs on synthetic ``/sys`` trees and ``mountinfo`` text in a
temporary folder: no loop device, device-mapper table or block device is
touched.  The same cases were also tried by hand with real loop and
device-mapper devices (see the pull request), which needs root and is not part
of the suite.
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from install_os_in_usb.core import self_use
from install_os_in_usb.core.self_use import SelfUse, linux_self_use, parse_mountinfo

if sys.platform != "linux":
    # Device numbers (os.makedev) and /sys exist only on Linux, as does the check.
    pytest.skip("Linux-only check", allow_module_level=True)

USB_PART = os.makedev(8, 17)  # sdb1, the exFAT volume holding the images
SYSTEM_PART = os.makedev(259, 2)  # nvme0n1p2, the PC's own disk


class FakeSys:
    """A small ``/sys`` with block devices, loop backing files and holders."""

    def __init__(self, root: Path) -> None:
        self.block = root / "sys" / "block"
        self.dev_block = root / "sys" / "dev" / "block"
        self.devices = root / "sys" / "devices"
        self.mountinfo = root / "mountinfo"
        for folder in (self.block, self.dev_block, self.devices):
            folder.mkdir(parents=True)
        self.mountinfo.write_text("")

    def disk(self, name: str, dev: int) -> Path:
        node = self.devices / name
        (node / "holders").mkdir(parents=True)
        (self.dev_block / f"{os.major(dev)}:{os.minor(dev)}").symlink_to(node)
        (self.block / name).symlink_to(node)
        return node

    def partition(self, disk: Path, name: str, dev: int) -> Path:
        node = disk / name
        (node / "holders").mkdir(parents=True)
        (node / "partition").write_text("1\n")
        (self.dev_block / f"{os.major(dev)}:{os.minor(dev)}").symlink_to(node)
        return node

    def loop(self, name: str, backing: str | None) -> Path:
        node = self.devices / "virtual" / name
        (node / "holders").mkdir(parents=True)
        if backing is not None:
            (node / "loop").mkdir()
            (node / "loop" / "backing_file").write_text(backing + "\n")
        (self.block / name).symlink_to(node)
        return node

    def hold(self, node: Path, holder: str) -> None:
        (node / "holders" / holder).mkdir()

    def check(self, image: Path) -> self_use.SelfUseResult:
        return linux_self_use(
            image,
            sys_block=self.block,
            sys_dev_block=self.dev_block,
            mountinfo=self.mountinfo,
        )


@pytest.fixture
def sysfs(tmp_path):
    return FakeSys(tmp_path)


@pytest.fixture
def image(tmp_path):
    folder = tmp_path / "Volume with spaces" / "imàges"
    folder.mkdir(parents=True)
    path = folder / "system.vtoy"
    path.write_bytes(b"raw")
    return path


@pytest.fixture
def on_usb(monkeypatch):
    """Pretend the temporary folder is on ``sdb1``."""
    monkeypatch.setattr(self_use, "_block_device_of", lambda dev, mounts: USB_PART)


@pytest.fixture
def usb(sysfs):
    disk = sysfs.disk("sdb", os.makedev(8, 16))
    return disk, sysfs.partition(disk, "sdb1", USB_PART)


def test_a_pc_with_nothing_on_the_stick_may_launch(sysfs, image, on_usb, usb, tmp_path):
    other = tmp_path / "snap.squashfs"
    other.write_bytes(b"snap")
    sysfs.loop("loop0", str(other))
    sysfs.loop("loop1", None)  # a free loop device has no backing file
    result = sysfs.check(image)
    assert result.state is SelfUse.CLEAR
    assert result.allows_launch


def test_a_loop_device_backed_by_the_image_refuses(sysfs, image, on_usb, usb):
    sysfs.loop("loop3", str(image))
    result = sysfs.check(image)
    assert result.state is SelfUse.IMAGE_ATTACHED
    assert result.devices == ("loop3",)
    assert not result.allows_launch


def test_the_same_file_through_another_path_is_still_the_image(
    sysfs, image, on_usb, usb, tmp_path
):
    # The initramfs may have attached it through a bind mount or a hard link:
    # only the device and inode numbers matter.
    alias = tmp_path / "hard link"
    os.link(image, alias)
    sysfs.loop("loop0", str(alias))
    assert sysfs.check(image).state is SelfUse.IMAGE_ATTACHED


def test_a_deleted_backing_file_is_not_the_current_image(sysfs, image, on_usb, usb):
    sysfs.loop("loop0", f"{image} (deleted)")
    assert sysfs.check(image).state is SelfUse.CLEAR


def test_a_previous_version_attached_by_name_is_not_the_active_image(
    sysfs, image, on_usb, usb
):
    previous = image.with_name("system-previous.vtoy")
    previous.write_bytes(b"old")
    sysfs.loop("loop0", str(previous))
    assert sysfs.check(image).state is SelfUse.CLEAR


def test_a_backing_file_not_visible_from_here_fails_closed(sysfs, image, on_usb, usb):
    sysfs.loop("loop7", "/isodata/images/system.vtoy")
    result = sysfs.check(image)
    assert result.state is SelfUse.UNVERIFIED
    assert result.devices == ("loop7",)
    assert not result.allows_launch


def test_device_mapper_on_the_volume_refuses(sysfs, image, on_usb, usb):
    # vtoyboot maps the file's extents with a linear table on the partition.
    _disk, part = usb
    sysfs.hold(part, "dm-0")
    result = sysfs.check(image)
    assert result.state is SelfUse.VOLUME_MAPPED
    assert result.devices == ("sdb1", "dm-0")


def test_device_mapper_on_the_whole_disk_refuses(sysfs, image, on_usb, usb):
    # Ventoy's own map uses absolute sectors of the disk, not the partition.
    disk, _part = usb
    sysfs.hold(disk, "dm-1")
    result = sysfs.check(image)
    assert result.state is SelfUse.VOLUME_MAPPED
    assert result.devices == ("sdb1", "dm-1")


def test_a_mapped_volume_outranks_an_unknown_loop(sysfs, image, on_usb, usb):
    _disk, part = usb
    sysfs.hold(part, "dm-0")
    sysfs.loop("loop7", "/not/visible")
    assert sysfs.check(image).state is SelfUse.VOLUME_MAPPED


def test_device_mapper_on_the_pc_own_disk_does_not_matter(sysfs, image, on_usb, usb):
    # LUKS or LVM on the internal disk is ordinary and unrelated to the stick.
    nvme = sysfs.disk("nvme0n1", os.makedev(259, 0))
    sysfs.hold(sysfs.partition(nvme, "nvme0n1p2", SYSTEM_PART), "dm-0")
    assert sysfs.check(image).state is SelfUse.CLEAR


def test_a_volume_missing_from_sys_fails_closed(sysfs, image, on_usb):
    sysfs.disk("nvme0n1", os.makedev(259, 0))  # the inventory itself is readable
    assert sysfs.check(image).state is SelfUse.UNVERIFIED


# A restricted view of /sys must never read as "no loop devices" (review of
# d78f8c2 on #102): the stick is visible, the loop inventory is not.
def test_a_missing_block_inventory_fails_closed(sysfs, image, on_usb, usb):
    for entry in sysfs.block.iterdir():
        entry.unlink()
    sysfs.block.rmdir()
    assert sysfs.check(image).state is SelfUse.UNVERIFIED


def test_an_error_while_listing_the_inventory_fails_closed(
    sysfs, image, on_usb, usb, monkeypatch
):
    real = Path.iterdir

    def refuse(self):
        if self == sysfs.block:
            raise PermissionError(13, "Permission denied")
        return real(self)

    monkeypatch.setattr(Path, "iterdir", refuse)
    assert sysfs.check(image).state is SelfUse.UNVERIFIED


def test_an_empty_inventory_fails_closed(sysfs, image, on_usb, usb):
    (sysfs.block / "sdb").unlink()
    assert sysfs.check(image).state is SelfUse.UNVERIFIED


def test_an_inventory_without_the_stick_disk_fails_closed(sysfs, image, on_usb, usb):
    # Only part of /sys/block is visible: an unrelated loop device, not sdb.
    (sysfs.block / "sdb").unlink()
    sysfs.loop("loop0", None)
    assert sysfs.check(image).state is SelfUse.UNVERIFIED


def test_an_unreadable_backing_file_fails_closed(sysfs, image, on_usb, usb):
    node = sysfs.loop("loop4", "/somewhere")
    (node / "loop" / "backing_file").chmod(0)
    if os.access(node / "loop" / "backing_file", os.R_OK):
        pytest.skip("Running as root: permissions do not stop the read")
    result = sysfs.check(image)
    assert result.state is SelfUse.UNVERIFIED
    assert result.devices == ("loop4",)


def test_an_unreadable_backing_file_fails_closed_even_as_root(
    sysfs, image, on_usb, usb, monkeypatch
):
    sysfs.loop("loop4", "/somewhere")
    real = Path.read_text

    def refuse(self, *args, **kwargs):
        if self.name == "backing_file":
            raise PermissionError(13, "Permission denied")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", refuse)
    result = sysfs.check(image)
    assert result.state is SelfUse.UNVERIFIED
    assert result.devices == ("loop4",)


def test_a_missing_image_fails_closed(sysfs, tmp_path):
    assert sysfs.check(tmp_path / "system.vtoy").state is SelfUse.UNVERIFIED


def test_an_image_on_tmpfs_has_no_volume_to_map(sysfs, image, monkeypatch):
    monkeypatch.setattr(self_use, "_block_device_of", lambda dev, mounts: None)
    sysfs.disk("nvme0n1", os.makedev(259, 0))
    assert sysfs.check(image).state is SelfUse.CLEAR


# ----------------------------------------------------------------------
# mountinfo and the block device under a filesystem
# ----------------------------------------------------------------------
MOUNTINFO = """\
22 1 259:2 / / rw,relatime shared:1 - ext4 /dev/nvme0n1p2 rw
40 22 0:45 / /media/ann/USB\\040DATA rw,nosuid shared:20 - fuseblk /dev/sdb1 rw,user_id=0
41 22 0:46 / /home rw shared:21 - btrfs /dev/sda3[/@home] rw
42 22 0:47 / /tmp rw shared:22 - tmpfs tmpfs rw
43 22 0:48 / /mnt/odd rw shared:23 - fuse.sshfs ann@host:/srv rw
not a mountinfo line
"""


def test_mountinfo_is_parsed_with_escapes_and_optional_fields():
    mounts = parse_mountinfo(MOUNTINFO)
    assert [(os.major(m.dev), os.minor(m.dev)) for m in mounts] == [
        (259, 2), (0, 45), (0, 46), (0, 47), (0, 48)
    ]
    assert mounts[1].fstype == "fuseblk"
    assert mounts[1].source == "/dev/sdb1"
    assert parse_mountinfo("1 2 3:4 / /a\\040b rw - ext4 /dev/x\\040y rw")[0].source == (
        "/dev/x y"
    )


def test_a_real_device_number_is_its_own_block_device():
    assert self_use._block_device_of(SYSTEM_PART, []) == SYSTEM_PART


def _fake_stat(monkeypatch, nodes):
    real = os.stat

    def fake(path, *args, **kwargs):
        if path in nodes:
            return SimpleNamespace(st_mode=stat.S_IFBLK | 0o660, st_rdev=nodes[path])
        return real(path, *args, **kwargs)

    monkeypatch.setattr(self_use.os, "stat", fake)


def test_fuse_and_btrfs_are_followed_to_their_source(monkeypatch):
    _fake_stat(monkeypatch, {"/dev/sdb1": USB_PART, "/dev/sda3": os.makedev(8, 3)})
    mounts = parse_mountinfo(MOUNTINFO)
    assert self_use._block_device_of(os.makedev(0, 45), mounts) == USB_PART
    assert self_use._block_device_of(os.makedev(0, 46), mounts) == os.makedev(8, 3)


def test_tmpfs_is_not_on_a_block_device():
    assert self_use._block_device_of(os.makedev(0, 47), parse_mountinfo(MOUNTINFO)) is None


@pytest.mark.parametrize("minor", [48, 99])
def test_an_unknown_source_is_unresolved(minor):
    with pytest.raises(self_use._Unresolved):
        self_use._block_device_of(os.makedev(0, minor), parse_mountinfo(MOUNTINFO))


def test_an_unresolved_volume_fails_closed(sysfs, image, monkeypatch):
    def unresolved(dev, mounts):
        raise self_use._Unresolved

    monkeypatch.setattr(self_use, "_block_device_of", unresolved)
    result = sysfs.check(image)
    assert result.state is SelfUse.UNVERIFIED
    assert result.devices == ()
    assert "()" not in result.message()


# ----------------------------------------------------------------------
# What the launcher window shows
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("state", "fragment"),
    [
        (SelfUse.CLEAR, "non sta usando"),
        (SelfUse.IMAGE_ATTACHED, "sta già usando"),
        (SelfUse.VOLUME_MAPPED, "avviato dalla chiavetta USB"),
        (SelfUse.UNVERIFIED, "Non è stato possibile confermare"),
    ],
)
def test_each_outcome_has_a_message_with_device_names_only(state, fragment):
    # The suite runs in the language the program ships with (conftest.py).
    message = self_use.SelfUseResult(state, ("loop3",)).message()
    assert fragment in message
    if state is not SelfUse.CLEAR:
        assert "(loop3)" in message
    assert "/" not in message


def test_the_check_reads_only(sysfs, image, on_usb, usb):
    # Nothing in the synthetic tree changes, image included.
    before = sorted(str(p) for p in sysfs.block.parent.rglob("*"))
    sysfs.check(image)
    assert sorted(str(p) for p in sysfs.block.parent.rglob("*")) == before
    assert image.read_bytes() == b"raw"


def test_messages_are_written_in_english_in_the_source():
    from install_os_in_usb.core import i18n

    i18n.install("en")
    message = self_use.SelfUseResult(SelfUse.VOLUME_MAPPED, ("sdb1", "dm-0")).message()
    assert message.startswith("This PC is running from the USB drive")
    assert "(sdb1, dm-0)" in message
