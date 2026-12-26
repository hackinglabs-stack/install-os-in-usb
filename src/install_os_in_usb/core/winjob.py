"""Tie a child process to the program on Windows, so that it ends when the program does.

VM mode keeps a USB stick's volumes locked by the program while QEMU, a
separate process, writes the drive (#82).  If the program crashed or were
killed during the run, Windows would let go of the locks with it, and QEMU
would go on writing a drive whose volumes Explorer can mount again (#86).

A job object closes that gap.  With ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``,
Windows ends every process in the job when the last handle to the job is
closed, and when a program ends, however it ends, Windows closes its handles.
The program holds the only handle: it is not inheritable, so neither QEMU nor
any other process the program starts can keep the job open.

Since Windows 8 a process can belong to several nested jobs, so this works
when the program itself already runs inside one, as a terminal, an IDE or a
CI runner may start it.

Only ``kernel32`` through :mod:`ctypes`, like ``core/windisk.py``.  The module
imports anywhere; the calls work on Windows only.
"""

from __future__ import annotations

import ctypes
import functools

# winnt.h
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
PROCESS_TERMINATE = 0x0001
PROCESS_SET_QUOTA = 0x0100
# JOBOBJECTINFOCLASS
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9


class BasicLimits(ctypes.Structure):
    """``JOBOBJECT_BASIC_LIMIT_INFORMATION``."""

    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),  # LARGE_INTEGER
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),  # ULONG_PTR
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class IoCounters(ctypes.Structure):
    """``IO_COUNTERS``."""

    _fields_ = [
        (name, ctypes.c_uint64)
        for name in (
            "ReadOperationCount",
            "WriteOperationCount",
            "OtherOperationCount",
            "ReadTransferCount",
            "WriteTransferCount",
            "OtherTransferCount",
        )
    ]


class ExtendedLimits(ctypes.Structure):
    """``JOBOBJECT_EXTENDED_LIMIT_INFORMATION``: the kill-on-close flag needs this one."""

    _fields_ = [
        ("BasicLimitInformation", BasicLimits),
        ("IoInfo", IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def kill_on_close_limits() -> ExtendedLimits:
    """The limits of a job that ends its processes when its last handle is closed."""
    limits = ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    return limits


@functools.cache
def _kernel32():  # pragma: no cover - exercised on Windows only
    from ctypes import wintypes as w

    if not hasattr(ctypes, "WinDLL"):
        raise OSError("job objects exist on Windows only")
    # An instance of its own: the argument types set here must not meet the
    # ones core/windisk.py sets on its functions.
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.argtypes = [w.LPVOID, w.LPCWSTR]
    k.CreateJobObjectW.restype = w.HANDLE
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
    k.SetInformationJobObject.restype = w.BOOL
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.OpenProcess.restype = w.HANDLE
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k.AssignProcessToJobObject.restype = w.BOOL
    k.CloseHandle.argtypes = [w.HANDLE]
    k.CloseHandle.restype = w.BOOL
    return k


def _error() -> OSError:
    return ctypes.WinError(ctypes.get_last_error())


class KillOnCloseJob:
    """A job whose processes end when :meth:`close` runs, or when the program ends.

    Raises ``OSError`` when Windows will not make one, and on any other system.
    """

    def __init__(self) -> None:
        k = _kernel32()
        # No security attributes: the handle is not inherited by any child.
        handle = k.CreateJobObjectW(None, None)
        if not handle:
            raise _error()
        limits = kill_on_close_limits()
        if not k.SetInformationJobObject(
            handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits),
            ctypes.sizeof(limits),
        ):
            error = _error()
            k.CloseHandle(handle)
            raise error
        self._handle: int | None = handle

    def add(self, pid: int) -> None:
        """Put process ``pid`` in the job; ``OSError`` when Windows refuses.

        By process ID: the caller still holds the process's own handle (a
        ``subprocess.Popen``), so Windows cannot give that ID to another
        process in the meantime.
        """
        if self._handle is None:
            raise OSError("the job is already closed")
        k = _kernel32()
        process = k.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
        if not process:
            raise _error()
        try:
            if not k.AssignProcessToJobObject(self._handle, process):
                raise _error()
        finally:
            k.CloseHandle(process)

    def close(self) -> None:
        """End every process still in the job; a no-op the second time."""
        handle, self._handle = self._handle, None
        if handle is not None:
            _kernel32().CloseHandle(handle)
