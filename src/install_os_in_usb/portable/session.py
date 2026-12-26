"""State shared by the VM worker and launcher, without a Qt dependency.

Serialize calls on the worker. Feed events from the private QMP connection
in order and drain it before reporting process exit. Never treat a window
close, a reset or exit status zero alone as permission to publish a disk.
"""

from __future__ import annotations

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


class SessionDisk(Protocol):
    """Storage kept open until the user chooses or the worker exits."""

    def stage(self) -> Path:
        """Return a verified, separate RAW. Leave the active base unchanged."""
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
        self._failed = False

    @property
    def state(self) -> State:
        return self._state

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
            if not self._guest_shutdown:
                self._failed = True
        elif name in ("GUEST_PANICKED", "BLOCK_IO_ERROR", "BLOCK_IMAGE_CORRUPTED"):
            self._failed = True

    def monitor_failed(self) -> None:
        """Keep saving disabled if shutdown or storage events may have been lost."""
        self._require(State.RUNNING)
        self._failed = True

    def exited(self, returncode: int) -> State:
        """Call only after reaping the process and releasing its file handles."""
        self._require(State.RUNNING)
        clean = returncode == 0 and self._guest_shutdown and not self._failed
        self._state = State.DECIDING if clean else State.INTERRUPTED
        return self.state

    def stage_save(self) -> Path:
        """Prepare a candidate. The native boot selector still owns activation."""
        self._require(State.DECIDING)
        self._state = State.SAVING
        try:
            candidate = self._disk.stage()
        finally:
            # Even a failed comparison must allow retry or explicit discard.
            self._state = State.DECIDING
        self._state = State.STAGED
        return candidate

    def discard(self) -> None:
        """Called only on explicit confirmation, never on a dialog timeout."""
        self._require(State.DECIDING, State.INTERRUPTED)
        self._disk.close()
        self._state = State.DISCARDED
