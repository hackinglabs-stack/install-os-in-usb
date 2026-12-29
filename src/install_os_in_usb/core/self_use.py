"""Refuse to start the portable image while this Linux PC is already using it.

A PC started natively from the stick runs Debian from ``images/system.vtoy``
and never takes the launcher's session lock (#78).  If "Start my system" were
then opened inside that same Debian, QEMU would write to the image the running
system is using, and both would corrupt it.  The same happens when the image is
attached as a loop device for any other reason.

This module only reads ``/sys`` and ``/proc/self/mountinfo``: it needs no
privileges, opens no block device and writes nothing.  It looks for the two
ways Linux can run from a file on the stick:

* **a loop device backed by the image** (an initramfs that loop-mounts the
  file, or ``losetup`` by hand), found through each loop device's
  ``loop/backing_file``, compared by device and inode number;
* **a device-mapper or md device on the volume that holds the image** (Ventoy's
  ``vtoyboot`` maps the file's extents with a linear device-mapper table),
  found through the ``holders`` of the volume's partition and of its disk.

When the answer cannot be established, for example because a loop device's
backing file is not visible from here, the result is :attr:`SelfUse.UNVERIFIED`
and the launcher must refuse as well: this check fails closed.

The launcher runs it after taking the session lock and before starting QEMU.
It is not a lock: it reports the state at the moment it runs.

Limits, so that a CLEAR is read for what it is:

* A loop device's ``backing_file`` is the file's path as seen from here.  A
  backing file this user cannot reach (another user's private folder, a mount
  outside this mount namespace) gives UNVERIFIED, never CLEAR.  A path that
  happens to name a *different* existing file is taken at face value.
* Only this PC is checked, and the session lock likewise only coordinates the
  launchers running on its own host.  A stick moved to another PC while a
  session on the first one was still using it is detected by neither.
* A view of ``/sys`` that cannot be listed, or that does not show the disk the
  volume is on, gives UNVERIFIED: a restricted view must not read as "no loop
  devices".
* Windows hosts are not covered: a Windows PC cannot be running the Debian
  image natively, and Windows as the installed system is a later phase.
"""

from __future__ import annotations

import enum
import os
import stat
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from install_os_in_usb.core.i18n import translate

SYS_BLOCK = Path("/sys/block")
SYS_DEV_BLOCK = Path("/sys/dev/block")
MOUNTINFO = Path("/proc/self/mountinfo")

# Filesystems that never sit on a block device of this PC.  An image on one of
# them cannot be on a volume that a device-mapper device maps.
_NOT_ON_A_BLOCK_DEVICE: frozenset[str] = frozenset(
    {"tmpfs", "ramfs", "nfs", "nfs4", "cifs", "smb3", "9p", "virtiofs", "afs"}
)
_DELETED_SUFFIX = " (deleted)"
_OCTAL_ESCAPE_DIGITS = 3
# Before " - ": mount ID, parent ID, major:minor, root, mount point, ...
# After it: filesystem type, source, super options.
_MOUNTINFO_FIELDS = 5
_MOUNTINFO_TAIL = 2


class SelfUse(enum.Enum):
    """Whether the launcher may open the image."""

    CLEAR = "clear"
    IMAGE_ATTACHED = "image-attached"
    VOLUME_MAPPED = "volume-mapped"
    UNVERIFIED = "unverified"


@dataclass(frozen=True)
class SelfUseResult:
    """The outcome, with the device names that decided it (never file paths)."""

    state: SelfUse
    devices: tuple[str, ...] = field(default_factory=tuple)

    @property
    def allows_launch(self) -> bool:
        return self.state is SelfUse.CLEAR

    def message(self) -> str:
        """One sentence for the launcher window, in the interface language."""
        names = ", ".join(self.devices)
        if self.state is SelfUse.IMAGE_ATTACHED:
            return translate(
                "self_use",
                "This PC is already using the system image ({devices}). If you "
                "started this PC from the USB drive, use the system directly "
                "instead of opening it in a window.",
            ).format(devices=names)
        if self.state is SelfUse.VOLUME_MAPPED:
            return translate(
                "self_use",
                "This PC is running from the USB drive that holds the system "
                "image ({devices}). Opening it in a window could damage it.",
            ).format(devices=names)
        if self.state is SelfUse.UNVERIFIED and not names:
            return translate(
                "self_use",
                "Could not confirm that this PC is not using the system image. "
                "It was not opened, to keep it safe.",
            )
        if self.state is SelfUse.UNVERIFIED:
            return translate(
                "self_use",
                "Could not confirm that this PC is not using the system image "
                "({devices}). It was not opened, to keep it safe.",
            ).format(devices=names)
        return translate("self_use", "This PC is not using the system image.")


@dataclass(frozen=True)
class _Mount:
    dev: int
    fstype: str
    source: str


def _unescape(text: str) -> str:
    """Undo the octal escapes of ``mountinfo`` (``\\040`` for a space)."""
    out, i = [], 0
    while i < len(text):
        chunk = text[i + 1 : i + 1 + _OCTAL_ESCAPE_DIGITS]
        octal = len(chunk) == _OCTAL_ESCAPE_DIGITS and all(c in "01234567" for c in chunk)
        if text[i] == "\\" and octal:
            out.append(chr(int(chunk, 8)))
            i += 1 + _OCTAL_ESCAPE_DIGITS
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def parse_mountinfo(text: str) -> list[_Mount]:
    """The device number, type and source of each line of ``mountinfo``."""
    mounts = []
    for line in text.splitlines():
        before, sep, after = line.partition(" - ")
        fields, tail = before.split(), after.split()
        if not sep or len(fields) < _MOUNTINFO_FIELDS or len(tail) < _MOUNTINFO_TAIL:
            continue
        major, _, minor = fields[2].partition(":")
        if not (major.isdigit() and minor.isdigit()):
            continue
        mounts.append(
            _Mount(os.makedev(int(major), int(minor)), tail[0], _unescape(tail[1]))
        )
    return mounts


class _Unresolved(Exception):
    """The block device under a filesystem could not be established."""


def _block_device_of(dev: int, mounts: Iterable[_Mount]) -> int | None:
    """The block device number holding the filesystem ``dev``, or ``None``.

    ``None`` means "not on a block device of this PC" (tmpfs, a network share).
    Filesystems without a real device number (btrfs, FUSE drivers such as
    exfat-fuse) are resolved through the source named in ``mountinfo``.
    """
    if os.major(dev) != 0:
        return dev
    for mount in mounts:
        if mount.dev != dev:
            continue
        if mount.fstype in _NOT_ON_A_BLOCK_DEVICE:
            return None
        source = mount.source.split("[", 1)[0]  # btrfs adds "[/subvolume]"
        if source.startswith("/dev/"):
            try:
                info = os.stat(source)
            except OSError:
                break
            if stat.S_ISBLK(info.st_mode):
                return info.st_rdev
        break
    raise _Unresolved


def _name(dev: int, sys_dev_block: Path) -> str:
    return Path(os.path.realpath(sys_dev_block / f"{os.major(dev)}:{os.minor(dev)}")).name


def _holders(dev: int, sys_dev_block: Path) -> list[str]:
    """Devices stacked on ``dev`` or on the disk it is a partition of."""
    node = Path(os.path.realpath(sys_dev_block / f"{os.major(dev)}:{os.minor(dev)}"))
    if not node.exists():
        raise _Unresolved
    nodes = [node]
    if (node / "partition").exists():
        nodes.append(node.parent)
    found = []
    for each in nodes:
        holders = each / "holders"
        if holders.is_dir():
            found.extend(sorted(entry.name for entry in holders.iterdir()))
    return found


def _block_inventory(sys_block: Path) -> dict[str, Path]:
    """Every entry of ``/sys/block``, by name.

    An inventory that is missing, cannot be listed or is empty is a restricted
    view of ``/sys``, not a PC without block devices: it raises ``_Unresolved``.
    """
    try:
        entries = {entry.name: entry for entry in sys_block.iterdir()}
    except OSError as exc:
        raise _Unresolved from exc
    if not entries:
        raise _Unresolved
    return entries


def _loop_backing_files(inventory: dict[str, Path]) -> Iterable[tuple[str, str]]:
    """``(loop device, backing file path)`` for every attached loop device.

    An attached loop device whose backing file cannot be read yields an empty
    path, which the caller cannot resolve and so counts as unknown.
    """
    for name in sorted(inventory):
        backing = inventory[name] / "loop" / "backing_file"
        if not name.startswith("loop") or not backing.exists():
            continue
        try:
            path = backing.read_text(encoding="utf-8", errors="surrogateescape").rstrip("\n")
        except OSError:
            yield name, ""
            continue
        if path:
            yield name, path


def _disk_name(dev: int, sys_dev_block: Path) -> str:
    """The whole disk ``dev`` belongs to, as named in ``/sys/block``."""
    node = Path(os.path.realpath(sys_dev_block / f"{os.major(dev)}:{os.minor(dev)}"))
    return node.parent.name if (node / "partition").exists() else node.name


def linux_self_use(
    image: Path,
    *,
    sys_block: Path = SYS_BLOCK,
    sys_dev_block: Path = SYS_DEV_BLOCK,
    mountinfo: Path = MOUNTINFO,
) -> SelfUseResult:
    """Whether this Linux PC is already using ``image``; see the module docstring."""
    try:
        info = os.stat(image)
        inventory = _block_inventory(sys_block)
    except (OSError, _Unresolved):
        return SelfUseResult(SelfUse.UNVERIFIED)
    key = (info.st_dev, info.st_ino)

    attached, unknown = [], []
    for loop, path in _loop_backing_files(inventory):
        if path.endswith(_DELETED_SUFFIX):
            # The file it holds was removed: it is not the image visible now.
            continue
        try:
            backing = os.stat(path)
        except (OSError, ValueError):
            unknown.append(loop)
            continue
        if (backing.st_dev, backing.st_ino) == key:
            attached.append(loop)
    if attached:
        return SelfUseResult(SelfUse.IMAGE_ATTACHED, tuple(attached))

    try:
        mounts = parse_mountinfo(mountinfo.read_text(encoding="utf-8", errors="replace"))
        volume = _block_device_of(info.st_dev, mounts)
        holders = [] if volume is None else _holders(volume, sys_dev_block)
        if volume is not None and _disk_name(volume, sys_dev_block) not in inventory:
            # The two views of /sys disagree: the loop inventory is partial.
            raise _Unresolved
    except (OSError, _Unresolved):
        return SelfUseResult(SelfUse.UNVERIFIED)
    if holders:
        return SelfUseResult(
            SelfUse.VOLUME_MAPPED, (_name(volume, sys_dev_block), *holders)
        )
    if unknown:
        return SelfUseResult(SelfUse.UNVERIFIED, tuple(unknown))
    return SelfUseResult(SelfUse.CLEAR)
