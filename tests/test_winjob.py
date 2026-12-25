"""Tests for core.winjob, the job that ends QEMU when the program ends (#86).

The structure is checked against the Windows headers on every platform, and
the calls with a stand-in for kernel32.  On Windows real processes are put in
a real job: closing the job ends them, and so does the end of the program
that holds it.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from install_os_in_usb.core import winjob

on_windows = pytest.mark.skipif(os.name != "nt", reason="calls kernel32")


# ----------------------------------------------------------------------
# Constants and structures
# ----------------------------------------------------------------------
def test_the_constants_are_the_ones_in_winnt_h():
    assert winjob.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE == 0x00002000
    assert winjob.JOB_OBJECT_EXTENDED_LIMIT_INFORMATION == 9
    assert winjob.PROCESS_TERMINATE == 0x0001
    assert winjob.PROCESS_SET_QUOTA == 0x0100


@pytest.mark.skipif(ctypes.sizeof(ctypes.c_void_p) != 8, reason="x64 layout")
def test_the_limits_have_the_x64_layout_of_winnt_h():
    basic = winjob.BasicLimits
    assert basic.LimitFlags.offset == 16
    assert basic.MinimumWorkingSetSize.offset == 24  # padded after LimitFlags
    assert basic.Affinity.offset == 48
    assert ctypes.sizeof(basic) == 64
    assert ctypes.sizeof(winjob.IoCounters) == 48
    extended = winjob.ExtendedLimits
    assert extended.IoInfo.offset == 64
    assert extended.ProcessMemoryLimit.offset == 112
    assert ctypes.sizeof(extended) == 144


def test_the_job_asks_for_nothing_but_kill_on_close():
    limits = winjob.kill_on_close_limits()
    assert limits.BasicLimitInformation.LimitFlags == winjob.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    flags = (
        winjob.ExtendedLimits.BasicLimitInformation.offset + winjob.BasicLimits.LimitFlags.offset
    )
    raw = bytearray(bytes(limits))
    raw[flags : flags + 4] = bytes(4)
    assert raw == bytes(ctypes.sizeof(limits))


# ----------------------------------------------------------------------
# The calls, with a stand-in for kernel32
# ----------------------------------------------------------------------
JOB = 0x70
PROCESS = 0x80
REFUSED = OSError(5, "Access is denied.")


class FakeKernel:
    """What the job asks of kernel32, and what kernel32 answers."""

    def __init__(self, monkeypatch, create=True, limit=True, open_=True, assign=True):
        self.create, self.limit, self.open, self.assign = create, limit, open_, assign
        self.calls: list[tuple] = []
        self.limits: winjob.ExtendedLimits | None = None
        monkeypatch.setattr(winjob, "_kernel32", lambda: self)
        monkeypatch.setattr(winjob, "_error", lambda: REFUSED)

    def CreateJobObjectW(self, attributes, name):
        self.calls.append(("create", attributes, name))
        return JOB if self.create else None

    def SetInformationJobObject(self, handle, kind, limits, size):
        self.limits = limits._obj
        self.calls.append(("limit", handle, kind, size))
        return self.limit

    def OpenProcess(self, access, inherit, pid):
        self.calls.append(("open", access, inherit, pid))
        return PROCESS if self.open else None

    def AssignProcessToJobObject(self, job, process):
        self.calls.append(("assign", job, process))
        return self.assign

    def CloseHandle(self, handle):
        self.calls.append(("close", handle))
        return True


def test_the_job_is_made_kill_on_close_with_a_handle_no_child_inherits(monkeypatch):
    kernel = FakeKernel(monkeypatch)
    winjob.KillOnCloseJob()
    # No security attributes: the handle is not inheritable.
    assert kernel.calls == [
        ("create", None, None),
        (
            "limit",
            JOB,
            winjob.JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.sizeof(winjob.ExtendedLimits),
        ),
    ]
    assert bytes(kernel.limits) == bytes(winjob.kill_on_close_limits())


def test_a_job_windows_will_not_make_raises(monkeypatch):
    FakeKernel(monkeypatch, create=False)
    with pytest.raises(OSError, match="denied"):
        winjob.KillOnCloseJob()


def test_a_job_whose_limits_are_refused_is_closed_and_raises(monkeypatch):
    # A job without kill-on-close would only look like protection.
    kernel = FakeKernel(monkeypatch, limit=False)
    with pytest.raises(OSError, match="denied"):
        winjob.KillOnCloseJob()
    assert kernel.calls[-1] == ("close", JOB)


def test_a_process_is_added_with_only_the_rights_that_takes(monkeypatch):
    kernel = FakeKernel(monkeypatch)
    job = winjob.KillOnCloseJob()
    job.add(4242)
    assert kernel.calls[2:] == [
        ("open", winjob.PROCESS_SET_QUOTA | winjob.PROCESS_TERMINATE, False, 4242),
        ("assign", JOB, PROCESS),
        ("close", PROCESS),
    ]


def test_a_refused_assignment_raises_and_closes_the_process_handle(monkeypatch):
    kernel = FakeKernel(monkeypatch, assign=False)
    job = winjob.KillOnCloseJob()
    with pytest.raises(OSError, match="denied"):
        job.add(4242)
    assert kernel.calls[-1] == ("close", PROCESS)


def test_a_process_that_cannot_be_opened_raises(monkeypatch):
    kernel = FakeKernel(monkeypatch, open_=False)
    job = winjob.KillOnCloseJob()
    with pytest.raises(OSError, match="denied"):
        job.add(4242)
    assert not any(call[0] == "assign" for call in kernel.calls)


def test_the_job_is_closed_once(monkeypatch):
    kernel = FakeKernel(monkeypatch)
    job = winjob.KillOnCloseJob()
    job.close()
    job.close()
    assert kernel.calls.count(("close", JOB)) == 1
    with pytest.raises(OSError):
        job.add(4242)


@pytest.mark.skipif(os.name == "nt", reason="Windows makes the job")
def test_elsewhere_there_is_no_job():
    with pytest.raises(OSError):
        winjob.KillOnCloseJob()


# ----------------------------------------------------------------------
# For real, on Windows
# ----------------------------------------------------------------------
SLEEPER = [sys.executable, "-c", "import time; time.sleep(120)"]
SRC = str(Path(winjob.__file__).resolve().parents[2])


def _process_handle(pid: int) -> int:  # pragma: no cover - Windows only
    """A handle that can wait for process ``pid``, opened before it may end."""
    from ctypes import wintypes as w

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.OpenProcess.restype = w.HANDLE
    synchronize, query = 0x00100000, 0x1000
    handle = k.OpenProcess(synchronize | query, False, pid)
    assert handle, ctypes.WinError(ctypes.get_last_error())
    return handle


def _ended_within(handle: int, seconds: float) -> bool:  # pragma: no cover - Windows only
    from ctypes import wintypes as w

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    k.WaitForSingleObject.restype = w.DWORD
    k.CloseHandle.argtypes = [w.HANDLE]
    try:
        return k.WaitForSingleObject(handle, int(seconds * 1000)) == 0  # WAIT_OBJECT_0
    finally:
        k.CloseHandle(handle)


def _stop(*processes: subprocess.Popen) -> None:
    for process in processes:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=30)


@on_windows
def test_closing_the_job_ends_the_process_in_it_and_no_other():
    inside = subprocess.Popen(SLEEPER)
    outside = subprocess.Popen(SLEEPER)
    try:
        job = winjob.KillOnCloseJob()
        job.add(inside.pid)
        assert inside.poll() is None
        job.close()
        inside.wait(timeout=30)
        assert outside.poll() is None
    finally:
        _stop(inside, outside)


@on_windows
def test_the_process_ends_when_the_program_holding_the_job_is_killed():
    # The case of #86: the program dies without closing anything itself.
    holder_code = textwrap.dedent(
        f"""
        import subprocess, sys, time
        from install_os_in_usb.core import winjob
        job = winjob.KillOnCloseJob()
        child = subprocess.Popen({SLEEPER!r})
        job.add(child.pid)
        print(child.pid, flush=True)
        time.sleep(120)
        """
    )
    env = {**os.environ, "PYTHONPATH": SRC}
    holder = subprocess.Popen(
        [sys.executable, "-c", holder_code], stdout=subprocess.PIPE, text=True, env=env
    )
    try:
        assert holder.stdout is not None
        pid = int(holder.stdout.readline())
        child = _process_handle(pid)
        holder.kill()  # TerminateProcess: no Python code runs on the way out
        holder.wait(timeout=30)
        assert _ended_within(child, 30)
    finally:
        _stop(holder)
