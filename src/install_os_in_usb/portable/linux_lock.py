"""Advisory lock for Linux launchers across changes to the active image name.

The launcher resolves its trusted volume path and supplies the same stable
lock path for every session on that volume. It owns this lock separately
from the descriptor lock in LinuxDisk and keeps it through recovery or
activation. The lock coordinates cooperating launchers on this host. They must never
rename or unlink it. Native boot does not take this lock.
"""

from __future__ import annotations

import errno
import os
import stat
import sys
from contextlib import ExitStack
from pathlib import Path


class LinuxVolumeLock:
    """Hold an exclusive lock on a regular file in a validated directory."""

    def __init__(self, path: Path) -> None:
        if sys.platform != "linux":
            raise NotImplementedError("Linux volume lock required")
        import fcntl

        if not path.is_absolute() or not path.name or ".." in path.parts:
            raise ValueError("An absolute, validated lock path is required")

        self.path = path
        self._closed = False
        with ExitStack() as pending:
            self._parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            pending.callback(os.close, self._parent)
            self._file = self._open_lock_file()
            pending.callback(os.close, self._file)
            self.check()
            fcntl.flock(self._file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.check()
            self._handles = pending.pop_all()

    def _open_lock_file(self) -> int:
        try:
            return os.open(
                self.path.name,
                os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                mode=0o600,
                dir_fd=self._parent,
            )
        except FileExistsError:
            pass
        # Inspect the existing inode before opening it for I/O. Reopen through
        # the descriptor to avoid a name change between the two operations.
        anchor = os.open(self.path.name, os.O_PATH | os.O_NOFOLLOW, dir_fd=self._parent)
        try:
            self._regular_lock(os.fstat(anchor))
            return os.open(f"/proc/self/fd/{anchor}", os.O_RDWR)
        finally:
            os.close(anchor)

    @staticmethod
    def _regular_lock(info: os.stat_result) -> None:
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError(errno.ESTALE, "The volume lock must be a regular file with one name")

    def check(self) -> None:
        """Refuse to proceed if the lock file or its directory has been replaced."""
        if self._closed:
            raise RuntimeError("Closed volume lock")
        file_info = os.fstat(self._file)
        parent_info = os.fstat(self._parent)
        self._regular_lock(file_info)
        try:
            visible_parent = self.path.parent.lstat()
            visible_file = os.stat(self.path.name, dir_fd=self._parent, follow_symlinks=False)
        except FileNotFoundError as exc:
            raise OSError(errno.ESTALE, "The volume lock path disappeared") from exc
        if (
            not os.path.samestat(parent_info, visible_parent)
            or not os.path.samestat(file_info, visible_file)
            or file_info.st_dev != parent_info.st_dev
        ):
            raise OSError(errno.ESTALE, "The volume lock path changed")

    def close(self) -> None:
        """Release the kernel lock. Preserve the stable file for the next run."""
        self._closed = True
        self._handles.close()

    def __enter__(self) -> LinuxVolumeLock:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
