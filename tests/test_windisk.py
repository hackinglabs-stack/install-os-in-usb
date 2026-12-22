"""Tests for core.windisk, the raw writing of a whole Windows disk.

No disk is touched.  The structures Windows returns are built by hand and
read by the pure functions; the locking is checked with stand-ins for the
kernel32 calls.  On Windows the unbuffered reads and writes also run for real,
on a temporary file.
"""

from __future__ import annotations

import os
import struct

import pytest

from install_os_in_usb.backends.base import BackendError
from install_os_in_usb.core import windisk

on_windows = pytest.mark.skipif(os.name != "nt", reason="calls kernel32")


# ----------------------------------------------------------------------
# Constants and structures
# ----------------------------------------------------------------------
def test_the_control_codes_are_the_ones_in_winioctl_h():
    assert windisk.IOCTL_DISK_GET_DRIVE_GEOMETRY_EX == 0x000700A0
    assert windisk.IOCTL_DISK_UPDATE_PROPERTIES == 0x00070140
    assert windisk.IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS == 0x00560000
    assert windisk.FSCTL_LOCK_VOLUME == 0x00090018
    assert windisk.FSCTL_UNLOCK_VOLUME == 0x0009001C
    assert windisk.FSCTL_DISMOUNT_VOLUME == 0x00090020
    assert windisk.IOCTL_DISK_GET_DISK_ATTRIBUTES == 0x000700F0
    assert windisk.IOCTL_STORAGE_QUERY_PROPERTY == 0x002D1400


def extents(*disks: int) -> bytes:
    """A VOLUME_DISK_EXTENTS as DeviceIoControl returns it on x64."""
    data = struct.pack("<I4x", len(disks))
    for index, number in enumerate(disks):
        data += struct.pack("<I4xqq", number, index * 1_048_576, 1_048_576)
    return data


def test_the_disks_of_a_volume_are_read_from_its_extents():
    assert windisk.extent_disks(extents(3)) == [3]
    assert windisk.extent_disks(extents(1, 4)) == [1, 4]
    assert windisk.extent_disks(b"") == []
    # Cut short: only the whole extents count.
    assert windisk.extent_disks(extents(2, 5)[:-1]) == [2]


def geometry(bytes_per_sector: int) -> bytes:
    """A DISK_GEOMETRY_EX: DISK_GEOMETRY, then DiskSize."""
    return struct.pack("<qIIII", 1000, 11, 255, 63, bytes_per_sector) + struct.pack(
        "<q", 16_000_000_000
    )


@pytest.mark.parametrize("size", [512, 4096])
def test_the_sector_size_is_read_from_the_geometry(size):
    assert windisk.sector_size(geometry(size)) == size


@pytest.mark.parametrize("size", [0, 256, 520, 1 << 20])
def test_an_unbelievable_sector_size_is_refused(size):
    with pytest.raises(OSError):
        windisk.sector_size(geometry(size))


def test_the_size_is_read_from_the_geometry_and_a_short_answer_refused():
    assert windisk.disk_size(geometry(512)) == 16_000_000_000
    with pytest.raises(OSError):
        windisk.disk_size(geometry(512)[:24])


def descriptor(removable: int) -> bytes:
    """The start of a STORAGE_DEVICE_DESCRIPTOR, then BusType USB (7)."""
    return struct.pack("<IIBBBB", 1, 64, 0, 0, removable, 0) + struct.pack(
        "<IIIII", 0, 0, 0, 0, 7
    )


def test_removable_media_is_read_from_the_device_descriptor():
    assert windisk.removable_media(descriptor(1)) is True
    assert windisk.removable_media(descriptor(0)) is False
    with pytest.raises(OSError):
        windisk.removable_media(descriptor(1)[:10])


@pytest.mark.parametrize(
    ("attributes", "offline", "read_only"),
    [(0, False, False), (1, True, False), (2, False, True), (3, True, True)],
)
def test_offline_and_read_only_are_read_from_the_disk_attributes(attributes, offline, read_only):
    reply = struct.pack("<IIQ", 16, 0, attributes)
    assert windisk.attributes_offline(reply) is offline
    assert windisk.attributes_read_only(reply) is read_only
    with pytest.raises(OSError):
        windisk.attributes_offline(reply[:12])
    with pytest.raises(OSError):
        windisk.attributes_read_only(reply[:12])


class QueryKernel:
    """kernel32 answering the two questions about disk 5."""

    def __init__(self, monkeypatch, answer: bytes):
        self.answer = answer
        self.opened: list[tuple[str, int]] = []
        self.asked: list[tuple[int, bytes]] = []
        self.closed = 0
        monkeypatch.setattr(windisk, "_open", self.open)
        monkeypatch.setattr(windisk, "_ioctl", self.ioctl)
        monkeypatch.setattr(windisk, "_close", self.close)

    def open(self, path, access, flags=0):
        self.opened.append((path, access))
        return 7

    def ioctl(self, handle, code, out_size=0, data=b""):
        self.asked.append((code, data))
        if isinstance(self.answer, OSError):
            raise self.answer
        return self.answer

    def close(self, handle):
        self.closed += 1


def test_the_questions_open_the_drive_with_no_access_right(monkeypatch):
    # Asked as anyone, and leaving no handle that could keep QEMU out.
    kernel = QueryKernel(monkeypatch, descriptor(1))
    assert windisk.is_removable(5) is True
    assert kernel.opened == [(r"\\.\PhysicalDrive5", 0)]
    code, query = kernel.asked[0]
    assert code == windisk.IOCTL_STORAGE_QUERY_PROPERTY
    # StorageDeviceProperty, PropertyStandardQuery.
    assert query == bytes(12)
    kernel.answer = struct.pack("<IIQ", 16, 0, 3)
    assert windisk.is_offline(5) is True
    assert windisk.is_read_only(5) is True
    assert kernel.asked[1:] == [(windisk.IOCTL_DISK_GET_DISK_ATTRIBUTES, b"")] * 2
    assert kernel.opened == [(r"\\.\PhysicalDrive5", 0)] * 3
    assert kernel.closed == 3


def test_a_question_windows_refuses_still_closes_the_drive(monkeypatch):
    kernel = QueryKernel(monkeypatch, OSError(1, "Incorrect function"))
    with pytest.raises(OSError):
        windisk.is_removable(5)
    with pytest.raises(OSError):
        windisk.is_offline(5)
    assert kernel.closed == 2


def test_refreshing_the_layout_never_raises(monkeypatch):
    def gone(path, access, flags=0):
        raise OSError(2, "The system cannot find the file specified")

    monkeypatch.setattr(windisk, "_open", gone)
    windisk.refresh_layout(5)
    kernel = QueryKernel(monkeypatch, b"")
    windisk.refresh_layout(5)
    assert kernel.asked == [(windisk.IOCTL_DISK_UPDATE_PROPERTIES, b"")]
    # Read access only: QEMU has gone, and nothing is written.
    assert kernel.opened == [(r"\\.\PhysicalDrive5", windisk.GENERIC_READ)]
    assert kernel.closed == 1
    kernel.answer = OSError(1, "Incorrect function")
    windisk.refresh_layout(5)
    assert kernel.closed == 2


# ----------------------------------------------------------------------
# Locking the volumes, with stand-ins for kernel32
# ----------------------------------------------------------------------
class FakeKernel:
    """Volumes, their disks, and what was done to them."""

    def __init__(
        self,
        volumes: dict[str, list[int]],
        busy: dict[str, int] | None = None,
        no_dismount: tuple[str, ...] = (),
    ):
        self.volumes = volumes
        self.no_dismount = no_dismount
        # How many lock attempts fail before one succeeds; -1 for never.
        self.busy = dict(busy or {})
        self.calls: list[tuple[str, str]] = []
        self.handles: dict[int, str] = {}
        self.closed: list[str] = []

    def install(self, monkeypatch):
        monkeypatch.setattr(windisk, "volume_names", lambda: list(self.volumes))
        monkeypatch.setattr(windisk, "volume_disks", lambda volume: self.volumes[volume])
        monkeypatch.setattr(windisk, "volume_label", lambda volume: f"label-of-{volume}")
        monkeypatch.setattr(windisk, "_open", self.open)
        monkeypatch.setattr(windisk, "_close", lambda handle: self.closed.append(
            self.handles[handle]
        ))
        monkeypatch.setattr(windisk, "_ioctl", self.ioctl)
        monkeypatch.setattr(windisk.time, "sleep", lambda seconds: None)

    def open(self, path, access, flags=0):
        handle = len(self.handles) + 100
        self.handles[handle] = path
        return handle

    def ioctl(self, handle, code, out_size=0, data=b""):
        volume = self.handles[handle] + "\\"
        name = {
            windisk.FSCTL_LOCK_VOLUME: "lock",
            windisk.FSCTL_UNLOCK_VOLUME: "unlock",
            windisk.FSCTL_DISMOUNT_VOLUME: "dismount",
        }[code]
        self.calls.append((name, volume))
        if name == "lock" and self.busy.get(volume, 0):
            self.busy[volume] -= 1
            raise PermissionError(13, "Access denied")
        if name == "dismount" and volume in self.no_dismount:
            raise OSError(50, "The request is not supported")
        return b""


A = "\\\\?\\Volume{a}\\"
B = "\\\\?\\Volume{b}\\"
C = "\\\\?\\Volume{c}\\"


def test_only_the_volumes_of_the_drive_are_locked_and_dismounted(monkeypatch):
    kernel = FakeKernel({A: [1], B: [2], C: [2]})
    kernel.install(monkeypatch)
    lines: list[str] = []
    locks = windisk.lock_volumes(2, lines.append)
    assert kernel.calls == [("lock", B), ("dismount", B), ("lock", C), ("dismount", C)]
    assert len(lines) == 2
    assert kernel.closed == []  # held until the image is written
    locks.release()
    assert kernel.calls[-2:] == [("unlock", C), ("unlock", B)]
    assert kernel.closed == [C.rstrip("\\"), B.rstrip("\\")]


def test_the_locks_say_which_volumes_they_hold(monkeypatch):
    kernel = FakeKernel({A: [2], B: [2], C: [1]})
    kernel.install(monkeypatch)
    locks = windisk.lock_volumes(2, lambda line: None)
    assert locks.volumes() == {A, B}
    locks.release()
    assert locks.volumes() == set()


def test_a_drive_letter_in_a_refusal_reads_as_one(monkeypatch):
    kernel = FakeKernel({A: [2]}, busy={A: -1})
    kernel.install(monkeypatch)
    monkeypatch.setattr(windisk, "volume_label", lambda volume: "E:")
    with pytest.raises(BackendError) as raised:
        windisk.lock_volumes(2, lambda line: None, attempts=2)
    assert "E: " in str(raised.value) and "E::" not in str(raised.value)

    def refused(path, access, flags=0):
        raise PermissionError(13, "Access is denied.")

    monkeypatch.setattr(windisk, "_open", refused)
    with pytest.raises(BackendError) as raised:
        windisk.lock_volumes(2, lambda line: None)
    assert "E::" not in str(raised.value) and ".)" not in str(raised.value)


def test_a_volume_held_for_a_moment_is_locked_after_a_retry(monkeypatch):
    kernel = FakeKernel({A: [2]}, busy={A: 3})
    kernel.install(monkeypatch)
    windisk.lock_volumes(2, lambda line: None).release()
    assert kernel.calls.count(("lock", A)) == 4
    assert ("dismount", A) in kernel.calls


def test_a_volume_in_use_stops_the_run_and_releases_the_others(monkeypatch):
    kernel = FakeKernel({A: [2], B: [2]}, busy={B: -1})
    kernel.install(monkeypatch)
    with pytest.raises(BackendError, match="label-of-"):
        windisk.lock_volumes(2, lambda line: None, attempts=3)
    assert kernel.calls.count(("lock", B)) == 3
    assert ("dismount", B) not in kernel.calls
    # A was locked first: it is unlocked again, and every handle closed.
    assert ("unlock", A) in kernel.calls
    assert sorted(kernel.closed) == sorted([A.rstrip("\\"), B.rstrip("\\")])


def test_a_cancel_stops_the_wait_for_a_busy_volume(monkeypatch):
    kernel = FakeKernel({A: [2], B: [2]}, busy={B: -1})
    kernel.install(monkeypatch)
    with pytest.raises(windisk.Cancelled):
        windisk.lock_volumes(2, lambda line: None, stop=lambda: True)
    assert kernel.calls.count(("lock", B)) == 1
    assert ("unlock", A) in kernel.calls
    assert sorted(kernel.closed) == sorted([A.rstrip("\\"), B.rstrip("\\")])


def test_a_volume_that_will_not_dismount_stays_locked_and_is_fine(monkeypatch):
    kernel = FakeKernel({A: [2]}, no_dismount=(A,))
    kernel.install(monkeypatch)
    locks = windisk.lock_volumes(2, lambda line: None)
    assert kernel.calls == [("lock", A), ("dismount", A)]
    assert kernel.closed == []
    locks.release()


def test_volumes_windows_cannot_list_stop_the_run_before_anything(monkeypatch):
    kernel = FakeKernel({A: [2]})
    kernel.install(monkeypatch)

    def broken():
        raise OSError(21, "The device is not ready")

    monkeypatch.setattr(windisk, "volume_names", broken)
    with pytest.raises(BackendError, match="2") as error:
        windisk.lock_volumes(2, lambda line: None)
    assert ".." not in str(error.value)
    assert kernel.calls == []


def test_a_volume_that_also_spans_another_disk_is_never_touched(monkeypatch):
    kernel = FakeKernel({A: [2], B: [0, 2]})
    kernel.install(monkeypatch)
    with pytest.raises(BackendError, match="label-of-"):
        windisk.lock_volumes(2, lambda line: None)
    assert kernel.calls == []


def test_a_drive_without_volumes_says_so(monkeypatch):
    kernel = FakeKernel({A: [0]})
    kernel.install(monkeypatch)
    lines: list[str] = []
    windisk.lock_volumes(2, lines.append).release()
    assert kernel.calls == []
    assert len(lines) == 1 and "2" in lines[0]


# ----------------------------------------------------------------------
# Claiming the drive
# ----------------------------------------------------------------------
class FakeDrive:
    def __init__(self, number: int, buffer_size: int, size: int = 16_000_000_000):
        self.size = size
        self.updated = False
        self.closed = False

    def update_properties(self):
        self.updated = True

    def close(self):
        self.closed = True


def test_a_drive_of_another_size_is_refused_with_the_volumes_released(monkeypatch):
    released: list[bool] = []
    monkeypatch.setattr(
        windisk, "lock_volumes", lambda number, log, stop: windisk.VolumeLocks([])
    )
    monkeypatch.setattr(windisk.VolumeLocks, "release", lambda self: released.append(True))
    opened: list[FakeDrive] = []

    def drive(number, buffer_size):
        opened.append(FakeDrive(number, buffer_size))
        return opened[-1]

    monkeypatch.setattr(windisk, "PhysicalDrive", drive)
    with pytest.raises(BackendError, match="PhysicalDrive3"), windisk.claim(
        3, 32_000_000_000, lambda line: None, 4096
    ):
        pytest.fail("the body must not run")
    assert opened[0].closed and released == [True]
    with windisk.claim(3, 16_000_000_000, lambda line: None, 4096) as claimed:
        assert claimed is opened[1]
    assert opened[1].updated and opened[1].closed and released == [True, True]


class NoMemoryKernel:
    """kernel32 with no memory left for the buffer."""

    def VirtualAlloc(self, *args):
        return None

    def VirtualFree(self, *args):
        pytest.fail("nothing was allocated")


def test_a_drive_whose_buffer_cannot_be_allocated_is_closed_again(monkeypatch):
    closed: list[int] = []
    monkeypatch.setattr(windisk, "_kernel32", NoMemoryKernel)
    monkeypatch.setattr(windisk, "_open", lambda path, access, flags=0: 42)
    monkeypatch.setattr(windisk, "_close", closed.append)
    monkeypatch.setattr(windisk, "_error", lambda: OSError(8, "Not enough memory"))
    with pytest.raises(OSError, match="memory"):
        windisk.RawFile("drive", 512, 4096)
    assert closed == [42]


# ----------------------------------------------------------------------
# For real, on Windows, on a file
# ----------------------------------------------------------------------
@on_windows
def test_unbuffered_writes_and_reads_reach_the_file(tmp_path):
    path = tmp_path / "drive.bin"
    path.write_bytes(b"\xff" * (1 << 20))
    data = os.urandom(8192)
    raw = windisk.RawFile(str(path), 4096, 1 << 16)
    try:
        raw.write_at(4096, data)
        raw.flush()
        assert raw.read_at(4096, 8192) == data
        assert raw.read_at(0, 4096) == b"\xff" * 4096
    finally:
        raw.close()
        raw.close()  # twice is harmless
    assert path.read_bytes()[4096:12288] == data


@on_windows
@pytest.mark.parametrize(("offset", "size"), [(100, 4096), (0, 100), (0, 1 << 17)])
def test_unaligned_or_oversized_transfers_are_refused_before_windows_sees_them(
    tmp_path, offset, size
):
    path = tmp_path / "drive.bin"
    path.write_bytes(b"\0" * (1 << 20))
    raw = windisk.RawFile(str(path), 4096, 1 << 16)
    try:
        with pytest.raises(ValueError):
            raw.write_at(offset, b"x" * size)
        with pytest.raises(ValueError):
            raw.read_at(offset, size)
    finally:
        raw.close()


@on_windows
def test_the_size_windows_gives_the_drive_is_the_one_get_disk_shows():
    """The user confirms Get-Disk's Size; the drive check compares DiskSize.

    A drive opened without any access right still answers the geometry, so
    this needs no administrator rights.
    """
    import json
    import subprocess

    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-Disk | Select-Object Number, Size | ConvertTo-Json -Compress"],
        capture_output=True, text=True, check=False, timeout=60,
    ).stdout.strip()
    listed = json.loads(out) if out else []
    listed = [listed] if isinstance(listed, dict) else listed
    if not listed:
        pytest.skip("Get-Disk lists no disk here")
    compared = 0
    for entry in listed:
        if not int(entry.get("Size") or 0):
            continue  # a card reader with no card in it
        try:
            handle = windisk._open(rf"\\.\PhysicalDrive{entry['Number']}", 0)
            try:
                geometry = windisk._ioctl(
                    handle, windisk.IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, windisk._GEOMETRY_BUFFER
                )
            finally:
                windisk._close(handle)
        except OSError as exc:
            if exc.winerror in (21, 1112):  # not ready, no medium
                continue
            raise
        assert windisk.disk_size(geometry) == int(entry["Size"])
        compared += 1
    if not compared:
        pytest.skip("no disk here answered with its geometry")


@on_windows
def test_the_disks_here_answer_as_get_disk_shows_them():
    """The questions, asked of the real disks: no access right, no change.

    Offline and read-only must be what Get-Disk shows, and the disk Windows
    runs from is not removable media.
    """
    import json
    import subprocess

    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-Disk | Select-Object Number, IsOffline, IsReadOnly | ConvertTo-Json -Compress"],
        capture_output=True, text=True, check=False, timeout=60,
    ).stdout.strip()
    listed = json.loads(out) if out else []
    listed = [listed] if isinstance(listed, dict) else listed
    asked = 0
    for entry in listed:
        number = entry["Number"]
        try:
            offline = windisk.is_offline(number)
            read_only = windisk.is_read_only(number)
            windisk.is_removable(number)
        except OSError as exc:
            if exc.winerror in (21, 1112):  # not ready, no medium
                continue
            raise
        assert offline is bool(entry["IsOffline"])
        assert read_only is bool(entry["IsReadOnly"])
        asked += 1
    if not asked:
        pytest.skip("no disk here answered")
    system = os.environ.get("SYSTEMDRIVE", "C:")
    volume = {windisk.volume_label(name): name for name in windisk.volume_names()}[system]
    for number in windisk.volume_disks(volume):
        assert windisk.is_removable(number) is False


@on_windows
def test_the_volumes_of_this_windows_are_listed_with_their_disks():
    names = windisk.volume_names()
    assert names and all(name.startswith("\\\\?\\Volume{") for name in names)
    system = os.environ.get("SYSTEMDRIVE", "C:")
    labelled = {windisk.volume_label(name): name for name in names}
    assert system in labelled
    assert windisk.volume_disks(labelled[system])
