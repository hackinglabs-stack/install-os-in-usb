"""Linux file-only adapter for the experimental portable session.

The caller supplies a trusted qemu-img and a validated image directory. Only
regular files are accepted. QEMU sees inherited descriptors, never a path
taken from image metadata. The encrypted scratch file and secret have no
persistent names. This does not protect against a hostile host or paging.
"""

from __future__ import annotations

import errno
import os
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import IO

from install_os_in_usb.core.proc import no_window_flags
from install_os_in_usb.portable.session import StagePhase, StageProgress

_SECTOR = 512


def _fd(file: IO[bytes]) -> str:
    return f"/proc/self/fd/{file.fileno()}"


def _identity(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _regular(path: Path) -> os.stat_result:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size <= 0 or info.st_size % _SECTOR:
        raise ValueError("Expected a non-empty, sector-aligned regular RAW image")
    return info


def _has_candidate(directory: int, name: str, fd: int) -> bool:
    try:
        visible = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return os.path.samestat(visible, os.fstat(fd))


def _advise_reread(fd: int) -> None:
    """Ask the kernel to drop cached pages. The filesystem may disregard this."""
    if hasattr(os, "posix_fadvise"):
        try:
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        except OSError as exc:
            if exc.errno not in (errno.ENOSYS, errno.EOPNOTSUPP, errno.EINVAL):
                raise


class LinuxDisk:
    """Keep the original image locked and read-only through verification.

    This lock follows the open file. The launcher must hold a separate stable
    volume lock across any change to the active image name. Reap all child
    processes before closing. A stage returns a plaintext RAW for the caller
    to manage.
    """

    def __init__(self, base: Path, qemu_img: Path) -> None:
        if sys.platform != "linux" or not hasattr(os, "memfd_create"):
            raise NotImplementedError("Linux with memfd and procfs required")
        if not base.is_absolute() or not qemu_img.is_absolute():
            raise ValueError("Absolute image and runtime paths required")
        self.base = base
        self._tool = qemu_img
        self._identity = _identity(_regular(base))
        self._closed = False
        with ExitStack() as pending:
            self._source = pending.enter_context(
                os.fdopen(os.open(base, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb")
            )
            self._lock()
            self._check_base()
            self._scratch = pending.enter_context(tempfile.TemporaryFile(dir=base.parent))
            self._key = pending.enter_context(os.fdopen(os.memfd_create("session"), "w+b"))
            self._key.write(os.urandom(32).hex().encode("ascii"))
            self._key.seek(0)
            self._img(
                "create",
                "-f",
                "qcow2",
                "-o",
                "encrypt.format=luks,encrypt.key-secret=session",
                _fd(self._scratch),
                str(self._identity[2]),
            )
            self._stack = pending.pop_all()

    def _lock(self) -> None:
        import fcntl

        fcntl.flock(self._source.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _check_base(self) -> None:
        if self._closed:
            raise RuntimeError("Closed session")
        held = os.fstat(self._source.fileno())
        if _identity(held) != self._identity or _identity(_regular(self.base)) != self._identity:
            raise OSError(errno.ESTALE, "The original disk image changed")

    @property
    def _secret(self) -> str:
        return f"secret,id=session,file={_fd(self._key)}"

    @property
    def _image(self) -> str:
        return (
            f"driver=qcow2,file.driver=file,file.filename={_fd(self._scratch)},"
            "encrypt.format=luks,encrypt.key-secret=session,"
            "backing.driver=raw,backing.read-only=on,backing.file.driver=file,"
            f"backing.file.filename={_fd(self._source)}"
        )

    @property
    def pass_fds(self) -> tuple[int, ...]:
        """Pass only to the trusted VM process using disk_args()."""
        return self._source.fileno(), self._scratch.fileno(), self._key.fileno()

    def disk_args(self) -> list[str]:
        """Attach the overlay as 'sessiondisk'. The caller selects the controller."""
        self._check_base()
        return ["-object", self._secret, "-blockdev", f"{self._image},node-name=sessiondisk"]

    def _img(self, operation: str, *args: str, extra: tuple[int, ...] = ()) -> None:
        subprocess.run(
            [self._tool, operation, "--object", self._secret, *args],
            pass_fds=self.pass_fds + extra,
            creationflags=no_window_flags(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
        )

    @contextmanager
    def _candidate(self, progress: StageProgress | None) -> Iterator[tuple[Path, int]]:
        size = self._identity[2]
        with ExitStack() as handles:
            directory = os.open(self.base.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            handles.callback(os.close, directory)
            directory_info = os.fstat(directory)
            if directory_info.st_dev != self._identity[0]:
                raise OSError(errno.EXDEV, "Candidate directory is on another volume")
            space = os.fstatvfs(directory)
            if space.f_bavail * space.f_frsize < size:
                raise OSError(errno.ENOSPC, "Insufficient room for a complete RAW")
            fd, temporary = tempfile.mkstemp(
                dir=f"/proc/self/fd/{directory}", prefix=".pending-", suffix=".raw"
            )
            handles.callback(os.close, fd)
            name = Path(temporary).name
            path = self.base.parent / name
            try:
                self._check_base()
                os.ftruncate(fd, size)
                yield path, fd
                completed = os.fstat(fd)
                if completed.st_size != size:
                    raise OSError(errno.ESTALE, "Staged image has changed size")
                # The verified data is flushed by stage(). Sync the directory
                # entry too before handing the name over to the caller.
                if progress is not None:
                    progress(StagePhase.SYNCING)
                os.fsync(directory)
                self._check_base()
                if (
                    not os.path.samestat(directory_info, path.parent.lstat())
                    or not _has_candidate(directory, name, fd)
                    or _identity(os.fstat(fd)) != _identity(completed)
                ):
                    raise OSError(errno.ESTALE, "Staged image or its directory changed")
            except BaseException:
                # The pinned directory confines cleanup even if its old name
                # now refers to a different directory.
                if _has_candidate(directory, name, fd):
                    os.unlink(name, dir_fd=directory)
                raise

    def stage(self, *, progress: StageProgress | None = None) -> Path:
        """Return a flushed and compared candidate while leaving the base unchanged."""
        if progress is not None:
            progress(StagePhase.PREPARING)
        self._check_base()
        with self._candidate(progress) as (path, fd):
            target = f"/proc/self/fd/{fd}"
            if progress is not None:
                progress(StagePhase.COPYING)
            self._img(
                "convert", "--image-opts", "-n", "-O", "raw", self._image, target, extra=(fd,)
            )
            os.fsync(fd)
            _advise_reread(fd)
            written = _identity(os.fstat(fd))
            if progress is not None:
                progress(StagePhase.VERIFYING)
            self._img(
                "compare",
                "--image-opts",
                self._image,
                f"driver=raw,file.driver=file,file.filename={target}",
                extra=(fd,),
            )
            self._check_base()
            if _identity(os.fstat(fd)) != written:
                raise OSError(errno.ESTALE, "Candidate changed during comparison")
        return path

    def close(self) -> None:
        self._closed = True
        self._stack.close()

    def __enter__(self) -> LinuxDisk:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
