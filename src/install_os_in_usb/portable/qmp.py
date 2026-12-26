"""Private QMP conversation for a portable session.

The worker provides an already connected, private socket (on Linux the
other end of a socket pair can be passed to QEMU). It serializes calls,
reaps QEMU and then calls finish(), so buffered shutdown events are read
before the session records the process exit.
"""

from __future__ import annotations

import json
import time
from typing import Protocol

from install_os_in_usb.portable.session import Session, State

_MAX_MESSAGE = 1024 * 1024
_READ_SIZE = 64 * 1024


class QmpError(RuntimeError):
    """The monitor could not be used safely."""


class QmpCommandError(QmpError):
    """QEMU returned a rejection on an otherwise valid connection."""


class QmpChannel(Protocol):
    """The socket operations the client uses."""

    def settimeout(self, value: float, /) -> None: ...
    def recv(self, size: int, /) -> bytes: ...
    def sendall(self, data: bytes, /) -> None: ...


class QmpClient:
    """Negotiate and receive QMP messages for one worker-side session."""

    def __init__(self, channel: QmpChannel, session: Session) -> None:
        self._channel = channel
        self._session = session
        self._buffer = bytearray()
        self._ready = False
        self._eof = False
        self._next_id = 0
        self.monitor_error: str | None = None

    @staticmethod
    def _time_left(deadline: float) -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("QMP response timed out")
        return remaining

    def _read(self, deadline: float) -> dict[str, object] | None:
        """Read a JSON line, retaining any suffix and any partial line on timeout."""
        while not self._eof:
            end = self._buffer.find(b"\n")
            if end >= 0:
                if end >= _MAX_MESSAGE:
                    raise QmpError("QMP message is too large")
                line = bytes(self._buffer[:end])
                del self._buffer[: end + 1]
                try:
                    message = json.loads(line)
                except (ValueError, RecursionError) as exc:
                    raise QmpError("Invalid QMP JSON") from exc
                if not isinstance(message, dict):
                    raise QmpError("QMP message is not an object")
                return message
            if len(self._buffer) >= _MAX_MESSAGE:
                raise QmpError("QMP message is too large")
            self._channel.settimeout(self._time_left(deadline))
            data = self._channel.recv(_READ_SIZE)
            if data:
                self._buffer.extend(data)
            else:
                self._eof = True
                if self._buffer:
                    raise QmpError("QMP connection ended in a partial message")
        return None

    def _event(self, message: dict[str, object]) -> bool:
        if "event" not in message:
            return False
        if not isinstance(message["event"], str):
            raise QmpError("Invalid QMP event name")
        self._session.event(message)
        return True

    def _command(self, command: str, deadline: float) -> None:
        self._next_id += 1
        identifier = self._next_id
        message = json.dumps({"execute": command, "id": identifier}).encode("ascii")
        self._channel.settimeout(self._time_left(deadline))
        try:
            self._channel.sendall(message + b"\r\n")
        except TimeoutError as exc:
            raise QmpError("Timed out sending a QMP command") from exc
        while True:
            self._time_left(deadline)
            response = self._read(deadline)
            if response is None:
                raise QmpError("QMP disconnected before replying")
            if self._event(response):
                continue
            if type(response.get("id")) is not int or response["id"] != identifier:
                # A timed-out command may still reply while a later request is pending.
                continue
            if "return" in response:
                return
            error = response.get("error")
            if isinstance(error, dict):
                raise QmpCommandError(str(error.get("desc", command)))
            raise QmpError("QMP reply has no result")

    def _record_failure(self, error: Exception) -> None:
        self.monitor_error = str(error)
        self._session.monitor_failed()

    def negotiate(self, timeout: float = 5) -> None:
        """Read the greeting and enable QMP commands."""
        if self._ready or self.monitor_error is not None:
            raise QmpError("QMP negotiation already attempted")
        deadline = time.monotonic() + timeout
        try:
            greeting = self._read(deadline)
            if greeting is None or not isinstance(greeting.get("QMP"), dict):
                raise QmpError("Missing QMP greeting")
            self._command("qmp_capabilities", deadline)
        except (OSError, QmpError) as exc:
            self._record_failure(exc)
            raise
        self._ready = True

    def request_shutdown(self, timeout: float = 5) -> None:
        """Request guest powerdown. An acknowledgement never authorizes saving."""
        if not self._ready or self.monitor_error is not None:
            raise QmpError("QMP monitor is unavailable")
        try:
            self._command("system_powerdown", time.monotonic() + timeout)
        except (TimeoutError, QmpCommandError):
            # The user can still shut down inside the guest. Keep reading the monitor.
            raise
        except (OSError, QmpError) as exc:
            self._record_failure(exc)
            raise

    def pump(self, timeout: float = 0.1) -> bool:
        """Read one message during the run. False means the peer closed cleanly."""
        if not self._ready or self.monitor_error is not None:
            raise QmpError("QMP monitor is unavailable")
        try:
            message = self._read(time.monotonic() + timeout)
            if message is None:
                return False
            self._event(message)
        except TimeoutError:
            return True
        except (OSError, QmpError) as exc:
            self._record_failure(exc)
            raise
        return True

    def finish(self, returncode: int, timeout: float = 5) -> State:
        """Drain the monitor and record the result of an already reaped process."""
        deadline = time.monotonic() + timeout
        try:
            if self.monitor_error is None:
                if not self._ready:
                    raise QmpError("QMP negotiation did not complete")
                while (message := self._read(deadline)) is not None:
                    self._event(message)
                    self._time_left(deadline)
        except (OSError, QmpError) as exc:
            self._record_failure(exc)
        return self._session.exited(returncode)
