"""Simulate lock path changes and exercise Win32 on temporary files in Windows CI."""

from __future__ import annotations

import errno
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from install_os_in_usb.portable import windows_lock
from install_os_in_usb.portable.windows_lock import WindowsVolumeLock

LOCK = PureWindowsPath(r"D:\Mètadata and spaces\session.lock")


class ManagedFiles:
    def __init__(self) -> None:
        self.objects = {
            LOCK.parent: SimpleNamespace(attributes=0x10, links=1, key=(1, 0, 4)),
            LOCK: SimpleNamespace(attributes=0x20, links=1, key=(1, 0, 6)),
        }
        self.handles = {}
        self.next_handle = 0
        self.locked = None
        self.local = True

    def require_local_drive(self, root):
        assert root == LOCK.anchor
        if not self.local:
            raise OSError(errno.ENOTSUP, "Not a local drive")

    @contextmanager
    def open(self, path, *, directory=False, create=False):
        self.next_handle += 1
        handle = self.next_handle
        self.handles[handle] = self.objects[path]
        try:
            yield handle
        finally:
            del self.handles[handle]

    def info(self, handle):
        return self.handles[handle]

    @contextmanager
    def lock(self, handle):
        if self.locked is not None:
            raise BlockingIOError(errno.EWOULDBLOCK, "Already in use")
        self.locked = handle
        try:
            yield
        finally:
            self.locked = None


@pytest.fixture
def files(monkeypatch):
    fs = ManagedFiles()
    monkeypatch.setattr(windows_lock, "_WinFiles", lambda: fs)
    return fs


def test_competing_windows_launcher_cannot_enter(files):
    with WindowsVolumeLock(LOCK) as lock:
        lock.check()
        with pytest.raises(BlockingIOError), WindowsVolumeLock(LOCK):
            pytest.fail("A second launcher acquired the lock")
        assert len(files.handles) == 2  # Failed acquisition closed both handles.
    assert not files.handles
    with WindowsVolumeLock(LOCK):
        assert files.locked is not None


@pytest.mark.parametrize("target", [LOCK, LOCK.parent])
def test_check_compares_the_current_path_with_the_pinned_object(files, target):
    with WindowsVolumeLock(LOCK) as lock:
        old = files.objects[target]
        files.objects[target] = SimpleNamespace(
            attributes=old.attributes, links=1, key=(old.key[0], 0, 7)
        )
        with pytest.raises(OSError) as exc:
            lock.check()
        assert exc.value.errno == errno.ESTALE
    assert not files.handles


@pytest.mark.parametrize(
    ("target", "attributes", "links"),
    [(LOCK, 0x400, 1), (LOCK.parent, 0x410, 1), (LOCK, 0x10, 1), (LOCK, 0x20, 2)],
)
def test_reparse_points_and_nonregular_lock_files_are_rejected(files, target, attributes, links):
    old = files.objects[target]
    files.objects[target] = SimpleNamespace(attributes=attributes, links=links, key=old.key)
    with pytest.raises(OSError), WindowsVolumeLock(LOCK):
        pytest.fail("An unsupported lock path was accepted")
    assert not files.handles
    assert files.locked is None


@pytest.mark.parametrize(
    "path",
    [
        "session.lock",
        r"C:session.lock",
        r"\\server\share\session.lock",
        r"\\?\GLOBALROOT\Device\Harddisk0\session.lock",
        r"C:\outside\..\session.lock",
        r"C:\metadata\session.lock:other",
        r"C:\metadata\NUL.txt",
        r"C:\metadata\coM¹.txt",
        r"C:\LPT².temp\session.lock",
        r"C:\metadata\NUL .txt",
        r"C:\metadata\CONIN$",
        "C:\\metadata\\session\x1e.lock",
        r"C:\metadata.\session.lock",
        r"C:\metadata\session.lock ",
    ],
)
def test_unsafe_windows_paths_are_refused_before_any_api_call(monkeypatch, path):
    forbidden = Mock(side_effect=AssertionError("Win32 was called"))
    monkeypatch.setattr(windows_lock, "_WinFiles", forbidden)
    with pytest.raises(ValueError, match="drive-letter"), WindowsVolumeLock(PureWindowsPath(path)):
        pytest.fail("An invalid lock path was opened")
    forbidden.assert_not_called()


@pytest.mark.parametrize("kind", [0, 1, 4, 5, 6])
def test_nonlocal_or_unsupported_drives_are_refused_before_opening_any_path(monkeypatch, kind):
    kernel = Mock()
    kernel.GetDriveTypeW.return_value = kind
    monkeypatch.setattr(windows_lock, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(windows_lock.ctypes, "WinDLL", Mock(return_value=kernel), raising=False)
    with pytest.raises(OSError) as exc, WindowsVolumeLock(LOCK):
        pytest.fail("Opened a lock on an unsupported drive")
    assert exc.value.errno == errno.ENOTSUP
    kernel.GetDriveTypeW.assert_called_once_with(LOCK.anchor)
    kernel.CreateFileW.assert_not_called()


@pytest.mark.parametrize("kind", [2, 3])
def test_local_removable_and_fixed_drives_are_supported(monkeypatch, kind):
    kernel = Mock()
    kernel.GetDriveTypeW.return_value = kind
    monkeypatch.setattr(windows_lock, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(windows_lock.ctypes, "WinDLL", Mock(return_value=kernel), raising=False)
    windows_lock._WinFiles().require_local_drive(LOCK.anchor)
    kernel.GetDriveTypeW.assert_called_once_with(LOCK.anchor)


def test_check_refuses_a_drive_no_longer_reported_as_local(files):
    with WindowsVolumeLock(LOCK) as lock:
        files.local = False
        with pytest.raises(OSError) as exc:
            lock.check()
        assert exc.value.errno == errno.ENOTSUP


def test_win32_call_uses_nonblocking_exclusive_lock_without_delete_sharing(monkeypatch):
    kernel = Mock()
    kernel.CreateFileW.return_value = 51
    kernel.LockFileEx.return_value = 1
    kernel.UnlockFileEx.return_value = 1
    kernel.CloseHandle.return_value = 1
    monkeypatch.setattr(windows_lock, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(windows_lock.ctypes, "WinDLL", Mock(return_value=kernel), raising=False)
    api = windows_lock._WinFiles()
    with api.open(LOCK, create=True) as handle, api.lock(handle):
        assert handle == 51
    kernel.CreateFileW.assert_called_once_with(str(LOCK), 0xC0000000, 3, None, 4, 0x00200000, None)
    handle, flags, reserved, low_bytes, high_bytes, _ = kernel.LockFileEx.call_args.args
    assert (handle, flags, reserved, low_bytes, high_bytes) == (51, 3, 0, 1, 0)
    kernel.UnlockFileEx.assert_called_once()
    kernel.CloseHandle.assert_called_once_with(51)


@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows lock test")
def test_windows_volume_lock_survives_image_rotation(tmp_path):
    metadata = tmp_path / "Mètadata and spaces"
    metadata.mkdir()
    lock_path = metadata / "session.lock"
    active, previous, staged = (
        tmp_path / name for name in ("system.vtoy", "system-previous.vtoy", "verified.partial")
    )
    active.write_bytes(b"old")
    staged.write_bytes(b"new")
    with WindowsVolumeLock(lock_path) as lock:
        active.rename(previous)
        with pytest.raises(BlockingIOError), WindowsVolumeLock(lock_path):
            pytest.fail("A second launcher acquired the lock during rotation")
        staged.rename(active)
        lock.check()
        with pytest.raises(BlockingIOError), WindowsVolumeLock(lock_path):
            pytest.fail("A second launcher acquired the lock after rotation")
    with WindowsVolumeLock(lock_path) as lock:
        lock.check()
    assert active.read_bytes() == b"new"
    assert previous.read_bytes() == b"old"
    assert lock_path.read_bytes() == b""


@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows lock test")
def test_windows_unclean_exit_releases_the_lock_but_keeps_its_file(tmp_path):
    lock_path = tmp_path / "session.lock"
    lock_path.write_bytes(b"keep the stable file")
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, sys; from pathlib import Path; "
            "from install_os_in_usb.portable.windows_lock import WindowsVolumeLock; "
            "lock = WindowsVolumeLock(Path(sys.argv[1])); os._exit(0)",
            str(lock_path),
        ],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
        check=True,
        timeout=10,
    )
    with WindowsVolumeLock(lock_path) as lock:
        lock.check()
    assert lock_path.read_bytes() == b"keep the stable file"
