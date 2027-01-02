"""Exercise file locking, descriptor handling and failures without QEMU."""

import errno
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from install_os_in_usb.portable.linux_disk import LinuxDisk
from install_os_in_usb.portable.session import Session, StageCancelled, StagePhase, State

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or not hasattr(os, "memfd_create"), reason="Linux file adapter"
)
TOOL = Path("/trusted/qemu-img")


@pytest.fixture
def base(tmp_path):
    path = tmp_path / "città, sample.raw"
    path.write_bytes(b"a" * 512)
    return path


@pytest.fixture
def run(monkeypatch):
    process = Mock()
    monkeypatch.setattr(subprocess, "run", process)
    return process


def test_private_fds_and_lock_are_scoped_to_the_session(base, run):
    with LinuxDisk(base, TOOL) as disk:
        vm = disk.disk_args()
        source, scratch, secret = disk.pass_fds
        key = os.pread(secret, 64, 0)
        assert len(key) == 64
        assert os.fstat(scratch).st_nlink == 0
        assert "backing.read-only=on" in vm[-1]
        assert "encrypt.format=luks" in vm[-1]
        assert key.decode() not in str(vm) + str(run.call_args)
        assert str(base) not in str(vm)
        with pytest.raises(BlockingIOError):
            LinuxDisk(base, TOOL)
    for fd in (source, scratch, secret):
        with pytest.raises(OSError):
            os.fstat(fd)
    with pytest.raises(RuntimeError):
        disk.stage()
    with LinuxDisk(base, TOOL) as other:
        assert os.pread(other.pass_fds[-1], 64, 0) != key
    assert list(base.parent.iterdir()) == [base]


def test_constructor_failure_releases_lock_without_plaintext_fallback(base, run):
    run.side_effect = subprocess.CalledProcessError(1, ["create"])
    with pytest.raises(subprocess.CalledProcessError):
        LinuxDisk(base, TOOL)
    assert run.call_count == 1
    run.side_effect = None
    with LinuxDisk(base, TOOL):
        pass


def test_reject_links_directories_and_incomplete_images(base, run):
    link = base.with_name("link")
    link.symlink_to(base)
    invalid = base.with_name("short")
    invalid.write_bytes(b"short")
    for path in (base.parent, link, invalid, Path("relative.raw")):
        with pytest.raises(ValueError):
            LinuxDisk(path, TOOL)
    run.assert_not_called()


def test_replaced_base_is_rejected_before_conversion(base, run):
    with LinuxDisk(base, TOOL) as disk:
        base.rename(base.with_suffix(".old"))
        base.write_bytes(b"b" * 512)
        with pytest.raises(OSError) as exc:
            disk.stage()
        assert exc.value.errno == errno.ESTALE
    assert run.call_count == 1
    assert base.read_bytes() == b"b" * 512


def test_full_device_does_not_create_partial_files(base, run, monkeypatch):
    with LinuxDisk(base, TOOL) as disk:
        monkeypatch.setattr(os, "fstatvfs", lambda _: SimpleNamespace(f_bavail=0, f_frsize=512))
        with pytest.raises(OSError) as exc:
            disk.stage()
        assert exc.value.errno == errno.ENOSPC
    assert run.call_count == 1
    assert list(base.parent.iterdir()) == [base]


@pytest.mark.parametrize("operation", ["convert", "compare"])
def test_failed_staging_only_removes_our_own_candidate(base, run, operation):
    neighbour = base.with_name(".pending-unrelated.raw")
    neighbour.write_bytes(b"keep")

    def fail(args, **kwargs):
        if args[1] == operation:
            raise subprocess.CalledProcessError(1, args)

    with LinuxDisk(base, TOOL) as disk:
        run.side_effect = fail
        with pytest.raises(subprocess.CalledProcessError):
            disk.stage()
        assert set(base.parent.iterdir()) == {base, neighbour}
        assert neighbour.read_bytes() == b"keep"
        assert base.read_bytes() == b"a" * 512
        run.side_effect = None
        candidate = disk.stage()
    assert candidate != base and candidate.stat().st_size == 512
    assert [call.args[0][1] for call in run.call_args_list[-2:]] == ["convert", "compare"]


def test_never_unlink_a_file_substituted_during_compare(base, run):
    def replace(args, **kwargs):
        if args[1] == "compare":
            (target,) = base.parent.glob(".pending-*.raw")
            target.unlink()
            target.write_bytes(b"other")

    run.side_effect = replace
    with LinuxDisk(base, TOOL) as disk, pytest.raises(OSError) as exc:
        disk.stage()
    assert exc.value.errno == errno.ESTALE
    assert next(base.parent.glob(".pending-*.raw")).read_bytes() == b"other"


def test_staging_phases_follow_disk_operations(base, run, monkeypatch):
    operations = []
    sync = os.fsync

    def fsync(fd):
        operations.append("sync-directory" if stat.S_ISDIR(os.fstat(fd).st_mode) else "sync-data")
        sync(fd)

    def advise(fd, offset, length, advice):
        assert (offset, length, advice) == (0, 0, os.POSIX_FADV_DONTNEED)
        assert stat.S_ISREG(os.fstat(fd).st_mode)
        operations.append("advise")

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "posix_fadvise", advise)
    run.side_effect = lambda args, **kwargs: operations.append(args[1])
    with LinuxDisk(base, TOOL) as disk:
        assert disk.stage(progress=operations.append).is_file()
    assert operations == [
        "create",
        "preparing",
        "copying",
        "convert",
        "sync-data",
        "advise",
        "verifying",
        "compare",
        "syncing",
        "sync-directory",
    ]


@pytest.mark.parametrize(
    ("stop_before", "finished"),
    [
        (StagePhase.PREPARING, ["create"]),
        (StagePhase.COPYING, ["create"]),
        (StagePhase.VERIFYING, ["create", "convert"]),
        (StagePhase.SYNCING, ["create", "convert", "compare"]),
    ],
)
def test_cancel_before_phase_cleans_candidate_and_allows_retry(base, run, stop_before, finished):
    neighbour = base.with_name(".pending-unrelated.raw")
    neighbour.write_bytes(b"keep")

    def cancel(phase):
        assert session.state is State.SAVING
        if phase is stop_before:
            raise StageCancelled

    with LinuxDisk(base, TOOL) as disk:
        session = Session(disk)
        session.event({"event": "SHUTDOWN", "data": {"guest": True, "reason": "guest-shutdown"}})
        assert session.exited(0) is State.DECIDING
        with pytest.raises(StageCancelled):
            session.stage_save(progress=cancel)
        assert session.state is State.DECIDING
        assert session.interruption is None
        assert [call.args[0][1] for call in run.call_args_list] == finished
        assert set(base.parent.iterdir()) == {base, neighbour}
        assert base.read_bytes() == b"a" * 512
        assert neighbour.read_bytes() == b"keep"

        assert session.stage_save().is_file()
        assert session.state is State.STAGED


def test_directory_sync_error_refuses_staging_and_keeps_base(base, run, monkeypatch):
    sync = os.fsync

    def fsync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError(errno.EIO, "simulated metadata sync failure")
        sync(fd)

    monkeypatch.setattr(os, "fsync", fsync)
    with LinuxDisk(base, TOOL) as disk:
        with pytest.raises(OSError) as exc:
            disk.stage()
        assert exc.value.errno == errno.EIO
        assert list(base.parent.iterdir()) == [base]
        assert base.read_bytes() == b"a" * 512
        monkeypatch.setattr(os, "fsync", sync)
        assert disk.stage().is_file()


def test_unsupported_cache_advice_does_not_skip_comparison(base, run, monkeypatch):
    def unsupported(*_):
        raise OSError(errno.EOPNOTSUPP, "simulated cache advice support")

    monkeypatch.setattr(os, "posix_fadvise", unsupported)
    with LinuxDisk(base, TOOL) as disk:
        assert disk.stage().is_file()
    assert [call.args[0][1] for call in run.call_args_list] == ["create", "convert", "compare"]


def test_replaced_directory_cannot_redirect_cleanup(tmp_path, run):
    images = tmp_path / "images"
    old = tmp_path / "old-images"
    images.mkdir()
    base = images / "base.raw"
    base.write_bytes(b"a" * 512)

    def replace(args, **kwargs):
        if args[1] == "compare":
            (target,) = images.glob(".pending-*.raw")
            images.rename(old)
            images.mkdir()
            # Keep the original file identity visible at its original path.
            os.link(old / base.name, base)
            (images / target.name).write_bytes(b"replacement")

    run.side_effect = replace
    with LinuxDisk(base, TOOL) as disk, pytest.raises(OSError) as exc:
        disk.stage()
    assert exc.value.errno == errno.ESTALE
    assert list(old.iterdir()) == [old / base.name]
    assert next(images.glob(".pending-*.raw")).read_bytes() == b"replacement"
