"""Stable session lock for Windows launchers on a local volume.

The launcher supplies a validated lock path, takes it before inspecting the
portable volume and holds it through recovery or any future activation. The
lock coordinates cooperating processes on one Windows host. It cannot
coordinate with a machine booted natively from the image. Keep the lock file
in place when the session ends.
"""

from __future__ import annotations

import ctypes
import errno
import re
import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from pathlib import PureWindowsPath

_FILE_READ_ATTRIBUTES = 0x80
_GENERIC_READ_WRITE = 0xC0000000
_SHARE_READ_WRITE = 0x00000003  # Intentionally omit FILE_SHARE_DELETE.
_OPEN_EXISTING = 3
_OPEN_ALWAYS = 4
_OPEN_REPARSE_POINT = 0x00200000
_BACKUP_SEMANTICS = 0x02000000
_ATTRIBUTE_DIRECTORY = 0x10
_ATTRIBUTE_REPARSE_POINT = 0x400
_FILE_TYPE_DISK = 1
_DRIVE_REMOVABLE = 2
_DRIVE_FIXED = 3
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_LOCK_EXCLUSIVE_NOWAIT = 3
_ERROR_LOCK_VIOLATION = 33
_FIRST_PRINTABLE_ASCII = 0x20
_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {prefix + digit for prefix in ("COM", "LPT") for digit in "123456789¹²³"}
)


class _FileInfo(ctypes.Structure):
    _fields_ = [
        ("attributes", wintypes.DWORD),
        ("created", wintypes.FILETIME),
        ("accessed", wintypes.FILETIME),
        ("written", wintypes.FILETIME),
        ("volume_serial", wintypes.DWORD),
        ("size_high", wintypes.DWORD),
        ("size_low", wintypes.DWORD),
        ("links", wintypes.DWORD),
        ("index_high", wintypes.DWORD),
        ("index_low", wintypes.DWORD),
    ]

    @property
    def key(self) -> tuple[int, int, int]:
        return self.volume_serial, self.index_high, self.index_low


class _Overlapped(ctypes.Structure):
    _fields_ = [
        ("internal", ctypes.c_size_t),
        ("internal_high", ctypes.c_size_t),
        ("offset", wintypes.DWORD),
        ("offset_high", wintypes.DWORD),
        ("event", wintypes.HANDLE),
    ]


class _WinFiles:
    """Bind the file APIs lazily so other platforms can import the module."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise NotImplementedError("Windows volume lock required")
        self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handle, dword, boolean = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
        file_info = ctypes.POINTER(_FileInfo)
        overlapped = ctypes.POINTER(_Overlapped)
        self._bind(
            "CreateFileW",
            handle,
            wintypes.LPCWSTR,
            dword,
            dword,
            ctypes.c_void_p,
            dword,
            dword,
            handle,
        )
        self._bind("GetDriveTypeW", wintypes.UINT, wintypes.LPCWSTR)
        self._bind("GetFileType", dword, handle)
        self._bind("GetFileInformationByHandle", boolean, handle, file_info)
        self._bind("LockFileEx", boolean, handle, dword, dword, dword, dword, overlapped)
        self._bind("UnlockFileEx", boolean, handle, dword, dword, dword, overlapped)
        self._bind("CloseHandle", boolean, handle)

    def _bind(self, name: str, result: type, *args: type) -> None:
        function = getattr(self._kernel, name)
        function.restype = result
        function.argtypes = args

    def require_local_drive(self, root: str) -> None:
        if self._kernel.GetDriveTypeW(root) not in (_DRIVE_REMOVABLE, _DRIVE_FIXED):
            raise OSError(
                errno.ENOTSUP, "The volume lock requires a local fixed or removable drive"
            )

    def info(self, handle: int) -> _FileInfo:
        result = _FileInfo()
        if self._kernel.GetFileType(handle) != _FILE_TYPE_DISK:
            raise OSError(errno.ESTALE, "Invalid filesystem handle for the volume lock")
        if not self._kernel.GetFileInformationByHandle(handle, ctypes.byref(result)):
            raise ctypes.WinError(ctypes.get_last_error())
        return result

    @contextmanager
    def open(
        self,
        path: PureWindowsPath,
        *,
        directory: bool = False,
        create: bool = False,
    ) -> Iterator[int]:
        handle = self._kernel.CreateFileW(
            str(path),
            _GENERIC_READ_WRITE if create else _FILE_READ_ATTRIBUTES,
            _SHARE_READ_WRITE,
            None,
            _OPEN_ALWAYS if create else _OPEN_EXISTING,
            _OPEN_REPARSE_POINT | (_BACKUP_SEMANTICS if directory else 0),
            None,
        )
        if handle == _INVALID_HANDLE:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield handle
        finally:
            if not self._kernel.CloseHandle(handle):
                raise ctypes.WinError(ctypes.get_last_error())

    @contextmanager
    def lock(self, handle: int) -> Iterator[None]:
        # A lock may extend past end of file. The stable marker needs no writes.
        marker = _Overlapped()
        if not self._kernel.LockFileEx(
            handle, _LOCK_EXCLUSIVE_NOWAIT, 0, 1, 0, ctypes.byref(marker)
        ):
            error = ctypes.get_last_error()
            if error == _ERROR_LOCK_VIOLATION:
                raise BlockingIOError(errno.EWOULDBLOCK, "The portable volume is already in use")
            raise ctypes.WinError(error)
        try:
            yield
        finally:
            if not self._kernel.UnlockFileEx(handle, 0, 1, 0, ctypes.byref(marker)):
                raise ctypes.WinError(ctypes.get_last_error())


def _local_path(path: PureWindowsPath) -> bool:
    if not path.is_absolute() or not re.fullmatch(r"[a-zA-Z]:", path.drive) or not path.name:
        return False
    return all(
        part.partition(".")[0].rstrip(" ").upper() not in _RESERVED_NAMES
        and not part.endswith((".", " "))
        and not any(ord(ch) < _FIRST_PRINTABLE_ASCII or ch in '<>:"|?*' for ch in part)
        for part in path.parts[1:]
    )


class WindowsVolumeLock:
    """Hold a local exclusive lock across active-image renames."""

    def __init__(self, path: PureWindowsPath) -> None:
        path = PureWindowsPath(path)
        if not _local_path(path):
            raise ValueError("An absolute local drive-letter lock path is required")
        self.path = path
        self._closed = False
        self._api = _WinFiles()
        self._api.require_local_drive(path.anchor)
        with ExitStack() as pending:
            self._parent = pending.enter_context(self._api.open(path.parent, directory=True))
            self._parent_key = self._key(self._parent, directory=True)
            self._file = pending.enter_context(self._api.open(path, create=True))
            self._file_key = self._key(self._file)
            if self._parent_key[0] != self._file_key[0]:
                raise OSError(errno.ESTALE, "The lock file is on a different volume")
            pending.enter_context(self._api.lock(self._file))
            self.check()
            self._handles = pending.pop_all()

    def _key(self, handle: int, *, directory: bool = False) -> tuple[int, int, int]:
        info = self._api.info(handle)
        if (
            info.attributes & _ATTRIBUTE_REPARSE_POINT
            or bool(info.attributes & _ATTRIBUTE_DIRECTORY) != directory
            or (not directory and info.links != 1)
        ):
            raise OSError(errno.ESTALE, "Invalid volume lock file or directory")
        return info.key

    def check(self) -> None:
        """Refuse to proceed when the visible lock path has changed."""
        if self._closed:
            raise RuntimeError("Closed volume lock")
        self._api.require_local_drive(self.path.anchor)
        with self._api.open(self.path.parent, directory=True) as parent:
            parent_key = self._key(parent, directory=True)
        with self._api.open(self.path) as file:
            file_key = self._key(file)
        if parent_key != self._parent_key or file_key != self._file_key:
            raise OSError(errno.ESTALE, "The volume lock path changed")

    def close(self) -> None:
        """Release handles without removing the stable lock file."""
        self._closed = True
        self._handles.close()

    def __enter__(self) -> WindowsVolumeLock:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
