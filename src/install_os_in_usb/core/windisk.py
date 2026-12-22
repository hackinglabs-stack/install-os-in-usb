"""Write a whole Windows disk directly: what disk image mode needs from Windows.

Since Windows Vista, a program that opens ``\\\\.\\PhysicalDriveN`` may not
write the sectors of a mounted volume (Microsoft KB 942448): those writes
fail with "access denied".  Writes to a volume that the program has locked or
dismounted are allowed.  So before the image is written, every volume with
space on the drive is locked (``FSCTL_LOCK_VOLUME``) and dismounted
(``FSCTL_DISMOUNT_VOLUME``), and the lock is kept until the image is written
and read back: while it is held, nothing else can mount the volume again.
A volume nobody can lock, because a program has a file open on it, stops
the run before anything is written, like a Linux partition that cannot be
unmounted.

The drive is opened with ``FILE_FLAG_NO_BUFFERING`` and
``FILE_FLAG_WRITE_THROUGH``: no Windows cache between the program and the
drive, so reading the bytes back reads the drive.  That flag asks for whole
sectors at sector-aligned offsets, from memory aligned to the sector, so
every transfer goes through one buffer from ``VirtualAlloc`` (page-aligned)
and the caller writes whole sectors.

VM mode uses the locks too, for a drive Windows will not take offline (a
USB stick reports itself as removable media, and Windows refuses to take
removable media offline): the volumes stay locked while QEMU, another
process, writes the drive.  The rule above looks at the state of the volume,
not at who writes, so the locks let QEMU's writes through as well.

Only ``kernel32`` through :mod:`ctypes`, so nothing new to install.  The
module imports anywhere; the calls work on Windows only.  The structures the
calls return are read by pure functions, which the tests check on every
platform.
"""

from __future__ import annotations

import ctypes
import functools
import ntpath
import struct
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass

from install_os_in_usb.backends.base import BackendError
from install_os_in_usb.core.i18n import translate

# winnt.h / fileapi.h
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
FILE_FLAG_WRITE_THROUGH = 0x80000000
FILE_FLAG_NO_BUFFERING = 0x20000000
FILE_BEGIN = 0
MEM_COMMIT = 0x00001000
MEM_RESERVE = 0x00002000
MEM_RELEASE = 0x00008000
PAGE_READWRITE = 0x04
ERROR_NO_MORE_FILES = 18


def ctl_code(device_type: int, function: int, method: int, access: int) -> int:
    """The ``CTL_CODE`` macro of winioctl.h."""
    return (device_type << 16) | (access << 14) | (function << 2) | method


_METHOD_BUFFERED = 0
_FILE_ANY_ACCESS = 0
_FILE_DEVICE_DISK = 0x07
_FILE_DEVICE_FILE_SYSTEM = 0x09
_IOCTL_STORAGE_BASE = 0x2D
_IOCTL_VOLUME_BASE = 0x56  # 'V'

IOCTL_DISK_GET_DRIVE_GEOMETRY_EX = ctl_code(
    _FILE_DEVICE_DISK, 0x0028, _METHOD_BUFFERED, _FILE_ANY_ACCESS
)
IOCTL_DISK_UPDATE_PROPERTIES = ctl_code(
    _FILE_DEVICE_DISK, 0x0050, _METHOD_BUFFERED, _FILE_ANY_ACCESS
)
IOCTL_DISK_GET_DISK_ATTRIBUTES = ctl_code(
    _FILE_DEVICE_DISK, 0x003C, _METHOD_BUFFERED, _FILE_ANY_ACCESS
)
IOCTL_STORAGE_QUERY_PROPERTY = ctl_code(
    _IOCTL_STORAGE_BASE, 0x0500, _METHOD_BUFFERED, _FILE_ANY_ACCESS
)
IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS = ctl_code(
    _IOCTL_VOLUME_BASE, 0, _METHOD_BUFFERED, _FILE_ANY_ACCESS
)
FSCTL_LOCK_VOLUME = ctl_code(_FILE_DEVICE_FILE_SYSTEM, 6, _METHOD_BUFFERED, _FILE_ANY_ACCESS)
FSCTL_UNLOCK_VOLUME = ctl_code(_FILE_DEVICE_FILE_SYSTEM, 7, _METHOD_BUFFERED, _FILE_ANY_ACCESS)
FSCTL_DISMOUNT_VOLUME = ctl_code(_FILE_DEVICE_FILE_SYSTEM, 8, _METHOD_BUFFERED, _FILE_ANY_ACCESS)

# VOLUME_DISK_EXTENTS: a DWORD count, padded to 8, then DISK_EXTENT entries of
# 24 bytes (DWORD DiskNumber, padding, LARGE_INTEGER StartingOffset,
# LARGE_INTEGER ExtentLength).  Room for 32 extents is far more than a volume
# on a USB drive has.
_EXTENTS_HEADER = 8
_EXTENT_SIZE = 24
_EXTENTS_BUFFER = _EXTENTS_HEADER + 32 * _EXTENT_SIZE
# DISK_GEOMETRY_EX starts with DISK_GEOMETRY: Cylinders (8), MediaType (4),
# TracksPerCylinder (4), SectorsPerTrack (4), BytesPerSector (4); then
# DiskSize (8), the size in bytes - the same number Get-Disk calls Size, which
# is what the user confirmed.
_BYTES_PER_SECTOR_OFFSET = 20
_DISK_SIZE_OFFSET = 24
_GEOMETRY_BUFFER = 256
_SECTOR_RANGE = (512, 64 * 1024)
# STORAGE_PROPERTY_QUERY asking for the STORAGE_DEVICE_DESCRIPTOR: PropertyId
# StorageDeviceProperty (0), QueryType PropertyStandardQuery (0), then one
# byte of AdditionalParameters, padded to 12.  The descriptor starts with
# Version (4), Size (4), DeviceType (1), DeviceTypeModifier (1), then the
# RemovableMedia byte.
_DEVICE_PROPERTY_QUERY = struct.pack("<II4x", 0, 0)
_REMOVABLE_MEDIA_OFFSET = 10
_DESCRIPTOR_BUFFER = 1024
# GET_DISK_ATTRIBUTES: Version (4), Reserved1 (4), then the Attributes (8).
_ATTRIBUTES_OFFSET = 8
_ATTRIBUTES_BUFFER = 16
DISK_ATTRIBUTE_OFFLINE = 0x1
DISK_ATTRIBUTE_READ_ONLY = 0x2
# A volume list name is \\?\Volume{GUID}\ (49 characters).
_NAME_BUFFER = 1024

# Explorer and antivirus programs let go of a newly plugged-in drive within a
# few seconds; a program with a file open on it does not.
LOCK_ATTEMPTS = 20
LOCK_DELAY_S = 0.5

_INVALID_HANDLE = ctypes.c_void_p(-1).value


def without_full_stop(error: object) -> str:
    """Windows ends its error texts with a full stop; a sentence that goes on does not."""
    return str(error).rstrip(" .")


class Cancelled(Exception):
    """The user cancelled while the volumes were being locked: nothing was written."""


# ----------------------------------------------------------------------
# What the calls return, as pure functions
# ----------------------------------------------------------------------
def extent_disks(data: bytes) -> list[int]:
    """The disk number of every extent in a ``VOLUME_DISK_EXTENTS``."""
    if len(data) < _EXTENTS_HEADER:
        return []
    (count,) = struct.unpack_from("<I", data, 0)
    found: list[int] = []
    for index in range(count):
        offset = _EXTENTS_HEADER + index * _EXTENT_SIZE
        if offset + _EXTENT_SIZE > len(data):
            break
        found.append(struct.unpack_from("<I", data, offset)[0])
    return found


def sector_size(geometry: bytes) -> int:
    """``BytesPerSector`` of a ``DISK_GEOMETRY_EX``; ``OSError`` if not believable."""
    if len(geometry) < _BYTES_PER_SECTOR_OFFSET + 4:
        raise OSError("the drive did not report its geometry")
    (size,) = struct.unpack_from("<I", geometry, _BYTES_PER_SECTOR_OFFSET)
    low, high = _SECTOR_RANGE
    if size < low or size > high or size & (size - 1):
        raise OSError(f"the drive reports sectors of {size} bytes")
    return size


def disk_size(geometry: bytes) -> int:
    """``DiskSize`` of a ``DISK_GEOMETRY_EX``, in bytes."""
    if len(geometry) < _DISK_SIZE_OFFSET + 8:
        raise OSError("the drive did not report its size")
    return struct.unpack_from("<q", geometry, _DISK_SIZE_OFFSET)[0]


def removable_media(descriptor: bytes) -> bool:
    """``RemovableMedia`` of a ``STORAGE_DEVICE_DESCRIPTOR``."""
    if len(descriptor) <= _REMOVABLE_MEDIA_OFFSET:
        raise OSError("the drive did not describe itself")
    return descriptor[_REMOVABLE_MEDIA_OFFSET] != 0


def _attribute_bits(attributes: bytes) -> int:
    if len(attributes) < _ATTRIBUTES_OFFSET + 8:
        raise OSError("the drive did not report its attributes")
    return struct.unpack_from("<Q", attributes, _ATTRIBUTES_OFFSET)[0]


def attributes_offline(attributes: bytes) -> bool:
    """Whether a ``GET_DISK_ATTRIBUTES`` has ``DISK_ATTRIBUTE_OFFLINE`` set."""
    return bool(_attribute_bits(attributes) & DISK_ATTRIBUTE_OFFLINE)


def attributes_read_only(attributes: bytes) -> bool:
    """Whether a ``GET_DISK_ATTRIBUTES`` has ``DISK_ATTRIBUTE_READ_ONLY`` set."""
    return bool(_attribute_bits(attributes) & DISK_ATTRIBUTE_READ_ONLY)


# ----------------------------------------------------------------------
# kernel32
# ----------------------------------------------------------------------
@functools.cache
def _kernel32():  # pragma: no cover - exercised on Windows only
    from ctypes import wintypes as w

    if not hasattr(ctypes, "WinDLL"):
        # Elsewhere every call fails the way a call Windows refuses does.
        raise OSError("kernel32 exists on Windows only")
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.argtypes = [
        w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE,
    ]
    k.CreateFileW.restype = w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    k.CloseHandle.restype = w.BOOL
    k.DeviceIoControl.argtypes = [
        w.HANDLE, w.DWORD, w.LPVOID, w.DWORD, w.LPVOID, w.DWORD,
        ctypes.POINTER(w.DWORD), w.LPVOID,
    ]
    k.DeviceIoControl.restype = w.BOOL
    k.SetFilePointerEx.argtypes = [
        w.HANDLE, ctypes.c_longlong, ctypes.POINTER(ctypes.c_longlong), w.DWORD,
    ]
    k.SetFilePointerEx.restype = w.BOOL
    k.WriteFile.argtypes = [w.HANDLE, w.LPCVOID, w.DWORD, ctypes.POINTER(w.DWORD), w.LPVOID]
    k.WriteFile.restype = w.BOOL
    k.ReadFile.argtypes = [w.HANDLE, w.LPVOID, w.DWORD, ctypes.POINTER(w.DWORD), w.LPVOID]
    k.ReadFile.restype = w.BOOL
    k.FlushFileBuffers.argtypes = [w.HANDLE]
    k.FlushFileBuffers.restype = w.BOOL
    k.VirtualAlloc.argtypes = [w.LPVOID, ctypes.c_size_t, w.DWORD, w.DWORD]
    k.VirtualAlloc.restype = w.LPVOID
    k.VirtualFree.argtypes = [w.LPVOID, ctypes.c_size_t, w.DWORD]
    k.VirtualFree.restype = w.BOOL
    k.FindFirstVolumeW.argtypes = [w.LPWSTR, w.DWORD]
    k.FindFirstVolumeW.restype = w.HANDLE
    k.FindNextVolumeW.argtypes = [w.HANDLE, w.LPWSTR, w.DWORD]
    k.FindNextVolumeW.restype = w.BOOL
    k.FindVolumeClose.argtypes = [w.HANDLE]
    k.FindVolumeClose.restype = w.BOOL
    k.GetVolumePathNamesForVolumeNameW.argtypes = [
        w.LPCWSTR, w.LPWSTR, w.DWORD, ctypes.POINTER(w.DWORD),
    ]
    k.GetVolumePathNamesForVolumeNameW.restype = w.BOOL
    return k


def _error() -> OSError:
    return ctypes.WinError(ctypes.get_last_error())


def _open(path: str, access: int, flags: int = 0) -> int:
    handle = _kernel32().CreateFileW(
        path, access, FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, flags, None
    )
    if handle is None or handle == _INVALID_HANDLE:
        raise _error()
    return handle


def _close(handle: int) -> None:
    _kernel32().CloseHandle(handle)


def _ioctl(handle: int, code: int, out_size: int = 0, data: bytes = b"") -> bytes:
    """``DeviceIoControl`` with ``data`` as its input; the bytes it returned."""
    from ctypes import wintypes as w

    out = ctypes.create_string_buffer(out_size) if out_size else None
    given = ctypes.create_string_buffer(data, len(data)) if data else None
    returned = w.DWORD()
    if not _kernel32().DeviceIoControl(
        handle, code, given, len(data), out, out_size, ctypes.byref(returned), None
    ):
        raise _error()
    return out.raw[: returned.value] if out is not None else b""


# ----------------------------------------------------------------------
# Questions about a disk, asked without opening it for reading or writing
# ----------------------------------------------------------------------
def drive_path(number: int) -> str:
    """``\\\\.\\PhysicalDriveN``, the whole of disk ``number``."""
    return rf"\\.\PhysicalDrive{number}"


def _ask(number: int, code: int, out_size: int, data: bytes = b"") -> bytes:
    """``DeviceIoControl`` on disk ``number`` opened with no access right.

    No administrator rights needed, and no write handle that would stop QEMU
    from opening the drive afterwards: QEMU shares it for reading only.
    """
    handle = _open(drive_path(number), 0)
    try:
        return _ioctl(handle, code, out_size, data)
    finally:
        _close(handle)


def is_removable(number: int) -> bool:
    """Whether disk ``number`` is removable media, which Windows never takes offline.

    Most USB sticks are; a USB enclosure with an SSD in it usually is not.
    Raises ``OSError`` when Windows cannot say.
    """
    return removable_media(
        _ask(number, IOCTL_STORAGE_QUERY_PROPERTY, _DESCRIPTOR_BUFFER, _DEVICE_PROPERTY_QUERY)
    )


def is_offline(number: int) -> bool:
    """Whether disk ``number`` is offline now; ``OSError`` when Windows cannot say."""
    return attributes_offline(_ask(number, IOCTL_DISK_GET_DISK_ATTRIBUTES, _ATTRIBUTES_BUFFER))


def is_read_only(number: int) -> bool:
    """Whether disk ``number`` has Windows's read-only attribute set now.

    The attribute ``Set-Disk -IsReadOnly`` sets and clears, not a switch on
    the stick.  ``OSError`` when Windows cannot say.
    """
    return attributes_read_only(
        _ask(number, IOCTL_DISK_GET_DISK_ATTRIBUTES, _ATTRIBUTES_BUFFER)
    )


def refresh_layout(number: int) -> None:
    """Have Windows read the partition table of disk ``number`` again; never raises.

    Done while the old volumes are still locked, so they go away without
    being mounted again on a layout that is no longer on the drive.
    """
    with suppress(OSError):
        handle = _open(drive_path(number), GENERIC_READ)
        try:
            _ioctl(handle, IOCTL_DISK_UPDATE_PROPERTIES)
        finally:
            _close(handle)


# ----------------------------------------------------------------------
# Volumes
# ----------------------------------------------------------------------
def volume_names() -> list[str]:
    """Every volume of this Windows, ``\\\\?\\Volume{GUID}\\``, letter or not."""
    from ctypes import wintypes as w

    k = _kernel32()
    buffer = ctypes.create_unicode_buffer(_NAME_BUFFER)
    find = k.FindFirstVolumeW(buffer, _NAME_BUFFER)
    if find is None or find == _INVALID_HANDLE:
        raise _error()
    names: list[str] = []
    try:
        while True:
            names.append(buffer.value)
            if not k.FindNextVolumeW(w.HANDLE(find), buffer, _NAME_BUFFER):
                code = ctypes.get_last_error()
                if code == ERROR_NO_MORE_FILES:
                    return names
                raise ctypes.WinError(code)
    finally:
        k.FindVolumeClose(w.HANDLE(find))


def _device_path(volume: str) -> str:
    """``CreateFileW`` opens the volume itself without the trailing backslash."""
    return volume.rstrip("\\")


def volume_disks(volume: str) -> list[int]:
    """The disks ``volume`` has space on; empty when Windows cannot say."""
    try:
        handle = _open(_device_path(volume), 0)
    except OSError:
        return []
    try:
        return extent_disks(_ioctl(handle, IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, _EXTENTS_BUFFER))
    except OSError:  # no medium, an optical drive...
        return []
    finally:
        _close(handle)


def volume_label(volume: str) -> str:
    """``E:`` (or the folder it is mounted on) when the volume has one, else its name."""
    from ctypes import wintypes as w

    buffer = ctypes.create_unicode_buffer(_NAME_BUFFER)
    needed = w.DWORD()
    if _kernel32().GetVolumePathNamesForVolumeNameW(
        volume, buffer, _NAME_BUFFER, ctypes.byref(needed)
    ):
        # A list of strings ending with an empty one.
        paths = ctypes.wstring_at(ctypes.addressof(buffer), needed.value).split("\0")
        for path in paths:
            if path:
                # "E:\\" reads better as "E:"; a folder stays as it is.
                return path[:2] if ntpath.splitdrive(path)[1] == "\\" else path
    return volume


@dataclass
class _Lock:
    volume: str
    label: str
    handle: int


@dataclass
class VolumeLocks:
    """The volumes of the drive, locked and dismounted until :meth:`release`."""

    locks: list[_Lock]

    def volumes(self) -> set[str]:
        """The volumes held, ``\\\\?\\Volume{GUID}\\``."""
        return {lock.volume for lock in self.locks}

    def release(self) -> None:
        """Unlock and close in reverse order; never raises."""
        while self.locks:
            lock = self.locks.pop()
            with suppress(OSError):
                _ioctl(lock.handle, FSCTL_UNLOCK_VOLUME)
            with suppress(OSError):
                _close(lock.handle)


def volumes_on_disk(number: int) -> list[str]:
    """The volumes with space on disk ``number``.

    Raises :class:`BackendError` for a volume that also has space on another
    disk (a spanned or mirrored volume): dismounting it would take that disk's
    data away too.
    """
    found: list[str] = []
    for volume in volume_names():
        on = volume_disks(volume)
        if number not in on:
            continue
        if set(on) != {number}:
            raise BackendError(
                translate(
                    "windisk",
                    "The volume {volume} is on disk {number} and on another disk as well: "
                    "nothing was done.",
                ).format(volume=volume_label(volume), number=number)
            )
        found.append(volume)
    return found


def _never() -> bool:
    return False


def lock_volumes(
    number: int,
    log: Callable[[str], None],
    attempts: int = LOCK_ATTEMPTS,
    delay: float = LOCK_DELAY_S,
    stop: Callable[[], bool] = _never,
) -> VolumeLocks:
    """Lock and dismount every volume of disk ``number``; keep them locked.

    Raises :class:`BackendError`, with every lock taken so far released,
    when the volumes cannot be listed, a volume cannot be opened, or one
    stays in use for ``attempts`` tries; :class:`Cancelled` when ``stop()``
    turns true while it waits.
    """
    locks = VolumeLocks([])
    try:
        try:
            volumes = volumes_on_disk(number)
        except OSError as exc:
            raise BackendError(
                translate(
                    "windisk",
                    "Windows could not list the volumes of disk {number}: {error}. Nothing "
                    "was written.",
                ).format(number=number, error=without_full_stop(exc))
            ) from exc
        if not volumes:
            log(translate("windisk", "No volume of disk {number} is mounted.").format(
                number=number
            ))
        for volume in volumes:
            label = volume_label(volume)
            try:
                handle = _open(_device_path(volume), GENERIC_READ | GENERIC_WRITE)
            except OSError as exc:
                raise BackendError(
                    translate("windisk", "Cannot open the volume {volume} ({error}).").format(
                        volume=label, error=without_full_stop(exc)
                    )
                ) from exc
            locks.locks.append(_Lock(volume, label, handle))
            _lock(handle, label, attempts, delay, stop)
            # Dismounted while locked, the file system lets go cleanly.  The
            # lock alone is what allows writing the volume's sectors, so a
            # file system that does not dismount (ERROR_NOT_SUPPORTED) is fine.
            with suppress(OSError):
                _ioctl(handle, FSCTL_DISMOUNT_VOLUME)
            log(translate("windisk", "{volume} locked and dismounted.").format(volume=label))
    except BaseException:
        locks.release()
        raise
    return locks


def _lock(
    handle: int, label: str, attempts: int, delay: float, stop: Callable[[], bool]
) -> None:
    for attempt in range(attempts):
        try:
            _ioctl(handle, FSCTL_LOCK_VOLUME)
            return
        except OSError:
            if stop():
                raise Cancelled from None
            if attempt < attempts - 1:
                time.sleep(delay)
    raise BackendError(
        translate(
            "windisk",
            "Windows cannot lock {volume} because a program is using it. Close the "
            "windows and programs that have files open on the drive, then try again. "
            "Nothing was written.",
        ).format(volume=label)
    )


# ----------------------------------------------------------------------
# The drive
# ----------------------------------------------------------------------
class RawFile:
    """A file or device opened for unbuffered, sector-aligned reads and writes.

    ``write_at`` and ``read_at`` take whole sectors (``sector_size``) at
    sector-aligned offsets, at most ``buffer_size`` bytes at a time.
    """

    def __init__(self, path: str, sector: int, buffer_size: int) -> None:
        if buffer_size <= 0 or buffer_size % sector:
            raise ValueError("the buffer must hold whole sectors")
        self.path = path
        self.sector_size = sector
        self.buffer_size = buffer_size
        # Both exist before anything can fail, so close() always works.
        self._handle: int | None = None
        self._buffer: int | None = None
        self._handle = _open(
            path,
            GENERIC_READ | GENERIC_WRITE,
            FILE_FLAG_NO_BUFFERING | FILE_FLAG_WRITE_THROUGH,
        )
        address = _kernel32().VirtualAlloc(
            None, buffer_size, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE
        )
        if not address:
            error = _error()
            self.close()
            raise error
        self._buffer = address

    @property
    def handle(self) -> int:
        if self._handle is None:
            raise OSError(f"{self.path} is closed")
        return self._handle

    def _check(self, offset: int, size: int) -> None:
        if offset % self.sector_size or size % self.sector_size or size > self.buffer_size:
            raise ValueError(
                f"{size} bytes at {offset}: not whole sectors of {self.sector_size} bytes "
                f"within {self.buffer_size}"
            )

    def _seek(self, offset: int) -> None:
        if not _kernel32().SetFilePointerEx(self.handle, offset, None, FILE_BEGIN):
            raise _error()

    def write_at(self, offset: int, data: bytes) -> None:
        from ctypes import wintypes as w

        self._check(offset, len(data))
        assert self._buffer is not None
        ctypes.memmove(self._buffer, bytes(data), len(data))
        self._seek(offset)
        done = w.DWORD()
        if not _kernel32().WriteFile(
            self.handle, self._buffer, len(data), ctypes.byref(done), None
        ):
            raise _error()
        if done.value != len(data):
            raise OSError(f"wrote {done.value} of {len(data)} bytes at {offset}")

    def read_at(self, offset: int, size: int) -> bytes:
        from ctypes import wintypes as w

        self._check(offset, size)
        assert self._buffer is not None
        self._seek(offset)
        done = w.DWORD()
        if not _kernel32().ReadFile(self.handle, self._buffer, size, ctypes.byref(done), None):
            raise _error()
        return ctypes.string_at(self._buffer, done.value)

    def flush(self) -> None:
        """Ask the drive to put what it holds in its cache on the medium."""
        if not _kernel32().FlushFileBuffers(self.handle):
            raise _error()

    def close(self) -> None:
        k = _kernel32()
        if self._buffer:
            k.VirtualFree(self._buffer, 0, MEM_RELEASE)
            self._buffer = None
        if self._handle is not None:
            _close(self._handle)
            self._handle = None


class PhysicalDrive(RawFile):
    """``\\\\.\\PhysicalDriveN``, with its size and sector size."""

    def __init__(self, number: int, buffer_size: int) -> None:
        path = drive_path(number)
        handle = _open(path, GENERIC_READ)
        try:
            geometry = _ioctl(handle, IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, _GEOMETRY_BUFFER)
        finally:
            _close(handle)
        sector = sector_size(geometry)
        self.size = disk_size(geometry)
        super().__init__(path, sector, buffer_size - buffer_size % sector)

    def update_properties(self) -> None:
        """Have Windows read the partition table again; never raises."""
        with suppress(OSError):
            _ioctl(self.handle, IOCTL_DISK_UPDATE_PROPERTIES)


@contextmanager
def claim(
    number: int,
    expected_size: int,
    log: Callable[[str], None],
    buffer_size: int,
    stop: Callable[[], bool] = _never,
) -> Iterator[PhysicalDrive]:
    """Disk ``number``, its volumes locked and dismounted, open for writing.

    ``expected_size`` (0 for unknown) is the size the user confirmed: a disk
    of another size is refused before anything is written.  ``stop`` ends
    the wait for a busy volume (:class:`Cancelled`).  On the way out Windows
    is asked to read the partition table while the volumes are still
    locked, then the drive is closed and the locks released.
    """
    device = drive_path(number)
    locks = lock_volumes(number, log, stop=stop)
    try:
        try:
            drive = PhysicalDrive(number, buffer_size)
        except OSError as exc:
            raise BackendError(
                translate("windisk", "Cannot open {device}: {error}").format(
                    device=device, error=exc
                )
            ) from exc
        try:
            if expected_size and drive.size != expected_size:
                raise BackendError(
                    translate(
                        "windisk",
                        "{device} is not the drive that was confirmed (another size): "
                        "nothing was written.",
                    ).format(device=device)
                )
            yield drive
        finally:
            drive.update_properties()
            drive.close()
    finally:
        locks.release()
