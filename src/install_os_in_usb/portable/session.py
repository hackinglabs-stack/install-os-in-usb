"""State shared by the VM worker and launcher, without a Qt dependency.

Serialize calls on the worker. Feed events from the private QMP connection
in order and drain it before reporting process exit. Never treat a window
close, a reset or exit status zero alone as permission to publish a disk.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from typing import Protocol


class State(StrEnum):
    RUNNING = "running"
    DECIDING = "deciding"
    INTERRUPTED = "interrupted"
    SAVING = "saving"
    STAGED = "staged"
    DISCARDED = "discarded"


class Interruption(StrEnum):
    """Stable reasons the caller can present without parsing QEMU logs."""

    STORAGE_FULL = "storage-full"
    STORAGE_IO_ERROR = "storage-io-error"
    IMAGE_CORRUPTED = "image-corrupted"
    GUEST_PANICKED = "guest-panicked"
    MONITOR_UNAVAILABLE = "monitor-unavailable"
    UNCLEAN_SHUTDOWN = "unclean-shutdown"
    PROCESS_EXIT_ERROR = "process-exit-error"


class StagePhase(StrEnum):
    """Operations reported immediately before each part of staging."""

    PREPARING = "preparing"
    COPYING = "copying"
    VERIFYING = "verifying"
    SYNCING = "syncing"


StageProgress = Callable[[StagePhase], None]


class StageCancelled(Exception):
    """A progress callback stopped staging before the reported phase began."""


class SessionDisk(Protocol):
    """Storage kept open until the user chooses or the worker exits."""

    def stage(self, *, progress: StageProgress | None = None) -> Path:
        """Return a verified, separate RAW. Remove this attempt's file on StageCancelled."""
        ...

    def close(self) -> None:
        """Release private keys, session files and the exclusive lock."""
        ...


class Session:
    """Track one running VM. The caller retains cleanup ownership on failure."""

    def __init__(self, disk: SessionDisk) -> None:
        self._disk = disk
        self._state = State.RUNNING
        self._guest_shutdown = False
        self._interruption: Interruption | None = None

    @property
    def state(self) -> State:
        return self._state

    @property
    def interruption(self) -> Interruption | None:
        """The first unsafe condition, present even before QEMU exits."""
        return self._interruption

    def _interrupt(self, reason: Interruption) -> None:
        if self._interruption is None:
            self._interruption = reason

    def _require(self, *allowed: State) -> None:
        if self.state not in allowed:
            raise RuntimeError(self.state)

    def event(self, message: dict[str, object]) -> None:
        """Handle QMP events. A guest reboot continues the same overlay."""
        self._require(State.RUNNING)
        name = message.get("event")
        if name == "RESET":
            self._guest_shutdown = False
        elif name == "SHUTDOWN":
            data = message.get("data")
            self._guest_shutdown = (
                isinstance(data, dict)
                and data.get("guest") is True
                and data.get("reason") == "guest-shutdown"
            )
            if isinstance(data, dict) and data.get("reason") == "guest-panic":
                self._interrupt(Interruption.GUEST_PANICKED)
            elif not self._guest_shutdown:
                self._interrupt(Interruption.UNCLEAN_SHUTDOWN)
        elif name == "BLOCK_IO_ERROR":
            data = message.get("data")
            full = isinstance(data, dict) and data.get("nospace") is True
            self._interrupt(Interruption.STORAGE_FULL if full else Interruption.STORAGE_IO_ERROR)
        elif name == "BLOCK_IMAGE_CORRUPTED":
            self._interrupt(Interruption.IMAGE_CORRUPTED)
        elif name == "GUEST_PANICKED":
            self._interrupt(Interruption.GUEST_PANICKED)

    def monitor_failed(self) -> None:
        """Keep saving disabled if shutdown or storage events may have been lost."""
        self._require(State.RUNNING)
        self._interrupt(Interruption.MONITOR_UNAVAILABLE)

    def exited(self, returncode: int) -> State:
        """Call only after reaping the process and releasing its file handles."""
        self._require(State.RUNNING)
        if returncode != 0:
            self._interrupt(Interruption.PROCESS_EXIT_ERROR)
        elif not self._guest_shutdown:
            self._interrupt(Interruption.UNCLEAN_SHUTDOWN)
        self._state = State.DECIDING if self._interruption is None else State.INTERRUPTED
        return self.state

    def stage_save(self, *, progress: StageProgress | None = None) -> Path:
        """Prepare a separate candidate and report phases on the worker.

        A progress callback may raise StageCancelled before the reported
        operation starts. This returns the session to DECIDING for retry or
        discard. It cannot stop an operation that is already running.
        """
        self._require(State.DECIDING)
        self._state = State.SAVING
        try:
            candidate = (
                self._disk.stage() if progress is None else self._disk.stage(progress=progress)
            )
        finally:
            # A failed or cancelled stage leaves the decision with the caller.
            self._state = State.DECIDING
        self._state = State.STAGED
        return candidate

    def discard(self) -> None:
        """Called only on explicit confirmation, never on a dialog timeout."""
        self._require(State.DECIDING, State.INTERRUPTED)
        self._disk.close()
        self._state = State.DISCARDED
