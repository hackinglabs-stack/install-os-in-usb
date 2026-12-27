"""Exercise the volume lock with regular files and no virtual or physical drive."""

from __future__ import annotations

import errno
import os
import subprocess
import sys
from pathlib import Path

import pytest

from install_os_in_usb.portable.linux_lock import LinuxVolumeLock

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux file locking")


def test_a_second_launcher_cannot_enter_during_image_rotation(tmp_path):
    lock_path = tmp_path / "session.lock"
    active = tmp_path / "system.vtoy"
    previous = tmp_path / "system-previous.vtoy"
    staged = tmp_path / "verified.partial"
    active.write_bytes(b"old")
    staged.write_bytes(b"new")
    with LinuxVolumeLock(lock_path) as lock:
        active.rename(previous)
        with pytest.raises(BlockingIOError), LinuxVolumeLock(lock_path):
            pytest.fail("A second launcher acquired the lock while the active image was absent")
        staged.rename(active)
        lock.check()
        with pytest.raises(BlockingIOError), LinuxVolumeLock(lock_path):
            pytest.fail("A second launcher acquired the lock after activation")
    assert lock_path.is_file()
    with LinuxVolumeLock(lock_path) as next_lock:
        next_lock.check()
        assert active.read_bytes() == b"new"
        assert previous.read_bytes() == b"old"


def test_unclean_exit_releases_the_kernel_lock_without_removing_the_file(tmp_path):
    path = tmp_path / "session.lock"
    path.write_bytes(b"a marker from an earlier process")
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, sys; from pathlib import Path; "
            "from install_os_in_usb.portable.linux_lock import LinuxVolumeLock; "
            "lock = LinuxVolumeLock(Path(sys.argv[1])); os._exit(0)",
            str(path),
        ],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
        check=True,
        timeout=10,
    )
    with LinuxVolumeLock(path) as lock:
        lock.check()
        assert path.read_bytes() == b"a marker from an earlier process"


def test_lock_does_not_follow_links_or_open_a_special_file(tmp_path):
    real = tmp_path / "real"
    real.write_bytes(b"owned elsewhere")
    link = tmp_path / "session.lock"
    link.symlink_to(real)
    with pytest.raises(OSError), LinuxVolumeLock(link):
        pytest.fail("Opened a linked lock path")
    assert real.read_bytes() == b"owned elsewhere"

    other = tmp_path / "linked-metadata"
    other.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(OSError), LinuxVolumeLock(other / "lock"):
        pytest.fail("Followed a linked metadata directory")

    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    with pytest.raises(OSError), LinuxVolumeLock(fifo):
        pytest.fail("Opened a FIFO as a lock")


@pytest.mark.parametrize("change", ["file", "missing", "parent"])
def test_check_refuses_an_invalid_lock_path(tmp_path, change):
    directory = tmp_path / "metadata"
    directory.mkdir()
    path = directory / "session.lock"
    with LinuxVolumeLock(path) as lock:
        if change == "file":
            path.rename(directory / "old.lock")
            path.touch()
        elif change == "missing":
            path.unlink()
        else:
            directory.rename(tmp_path / "old-metadata")
            directory.mkdir()
            path.touch()
        with pytest.raises(OSError) as exc:
            lock.check()
        assert exc.value.errno == errno.ESTALE


def test_repeated_close_and_check_after_close(tmp_path):
    path = tmp_path / "session.lock"
    with LinuxVolumeLock(path) as lock:
        lock.check()
    lock.close()
    with pytest.raises(RuntimeError, match="Closed"):
        lock.check()


@pytest.mark.parametrize("value", [Path("session.lock"), Path("/")])
def test_lock_requires_a_validated_absolute_path(value):
    with pytest.raises(ValueError), LinuxVolumeLock(value):
        pytest.fail("Opened a lock at an invalid path")
