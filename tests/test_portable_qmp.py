"""QMP session tests with a scripted channel and no live connections."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from install_os_in_usb.portable.qmp import QmpClient, QmpCommandError, QmpError
from install_os_in_usb.portable.session import Interruption, Session, State

GREETING = {"QMP": {"version": {}, "capabilities": []}}
CAPABILITIES_OK = {"return": {}, "id": 1}
SHUTDOWN_OK = {"return": {}, "id": 2}
SHUTDOWN_EVENT = {"event": "SHUTDOWN", "data": {"guest": True, "reason": "guest-shutdown"}}


class Disk:
    def stage(self) -> Path:
        return Path("candidate.raw")

    def close(self) -> None:
        pass


class Channel:
    def __init__(self) -> None:
        self.received = bytearray()
        self.sent: list[dict] = []
        self.eof = False

    def settimeout(self, value):
        assert value > 0

    def recv(self, size):
        if not self.received and not self.eof:
            raise TimeoutError("no response")
        chunk = self.received[:size]
        del self.received[:size]
        return bytes(chunk)

    def sendall(self, data):
        self.sent.append(json.loads(data))

    def feed(self, *messages) -> None:
        self.received.extend(
            b"".join(json.dumps(message).encode("ascii") + b"\r\n" for message in messages)
        )


@pytest.fixture
def monitor():
    channel = Channel()
    session = Session(Disk())
    return QmpClient(channel, session), channel, session


def test_powerdown_acknowledgement_is_not_a_guest_shutdown(monitor):
    qmp, peer, session = monitor
    peer.feed(GREETING, CAPABILITIES_OK, SHUTDOWN_OK)
    qmp.negotiate()
    qmp.request_shutdown()
    peer.eof = True
    assert session.state is State.RUNNING
    assert qmp.finish(0) is State.INTERRUPTED
    assert peer.sent == [
        {"execute": "qmp_capabilities", "id": 1},
        {"execute": "system_powerdown", "id": 2},
    ]


def test_async_events_are_ordered_before_the_reply_and_exit(monitor):
    qmp, peer, session = monitor
    peer.feed(GREETING, CAPABILITIES_OK, {"event": "RESET"}, SHUTDOWN_EVENT, SHUTDOWN_OK)
    qmp.negotiate()
    qmp.request_shutdown()
    assert session.state is State.RUNNING
    peer.eof = True
    assert qmp.finish(0) is State.DECIDING


def test_buffered_events_are_drained_and_storage_errors_disable_save(monitor):
    qmp, peer, session = monitor
    peer.feed(GREETING, CAPABILITIES_OK, SHUTDOWN_EVENT, {"event": "BLOCK_IO_ERROR"})
    qmp.negotiate()
    peer.eof = True
    assert qmp.finish(0) is State.INTERRUPTED
    assert qmp.monitor_error is None
    assert session.interruption is Interruption.STORAGE_IO_ERROR


def test_rejected_shutdown_allows_guest_to_shut_down_manually(monitor):
    qmp, peer, _ = monitor
    peer.feed(
        GREETING,
        CAPABILITIES_OK,
        {
            "error": {"class": "GenericError", "desc": "Powerdown is unavailable"},
            "id": 2,
        },
    )
    qmp.negotiate()
    with pytest.raises(QmpCommandError, match="Powerdown is unavailable"):
        qmp.request_shutdown()
    peer.feed(SHUTDOWN_EVENT)
    peer.eof = True
    assert qmp.finish(0) is State.DECIDING


def test_timed_out_reply_does_not_consume_a_partial_event(monitor):
    qmp, peer, _ = monitor
    peer.feed(GREETING, CAPABILITIES_OK)
    qmp.negotiate()
    line = json.dumps(SHUTDOWN_EVENT).encode("ascii")
    peer.received.extend(line[:12])
    with pytest.raises(TimeoutError):
        qmp.request_shutdown(timeout=0.04)
    peer.received.extend(line[12:] + b"\r\n")
    peer.feed(SHUTDOWN_OK)
    peer.eof = True
    assert qmp.finish(0) is State.DECIDING


@pytest.mark.parametrize("extra", [b'{"event":', b"bad-json\n", b"[]\n", b'{"event": null}\n'])
def test_invalid_or_truncated_monitor_input_blocks_save(monitor, extra):
    qmp, peer, session = monitor
    peer.feed(GREETING, CAPABILITIES_OK, SHUTDOWN_EVENT)
    qmp.negotiate()
    peer.received.extend(extra)
    peer.eof = True
    assert qmp.finish(0) is State.INTERRUPTED
    assert qmp.monitor_error
    assert session.interruption is Interruption.MONITOR_UNAVAILABLE


def test_deadline_when_monitor_never_closes_blocks_save(monitor):
    qmp, peer, _ = monitor
    peer.feed(GREETING, CAPABILITIES_OK, SHUTDOWN_EVENT)
    qmp.negotiate()
    assert qmp.finish(0, timeout=0.04) is State.INTERRUPTED
    assert qmp.monitor_error


def test_bad_greeting_prevents_negotiation_and_save(monitor):
    qmp, peer, _ = monitor
    peer.feed(SHUTDOWN_EVENT)
    with pytest.raises(QmpError, match="greeting"):
        qmp.negotiate()
    peer.eof = True
    assert qmp.finish(0) is State.INTERRUPTED


def test_oversized_message_fails_closed(monitor, monkeypatch):
    qmp, peer, _ = monitor
    peer.feed(GREETING, CAPABILITIES_OK, SHUTDOWN_EVENT)
    qmp.negotiate()
    # Limit only applies to the remaining messages.
    monkeypatch.setattr("install_os_in_usb.portable.qmp._MAX_MESSAGE", 96)
    peer.feed({"event": "STOP", "data": "x" * 100})
    peer.eof = True
    assert qmp.finish(0) is State.INTERRUPTED
    assert "too large" in str(qmp.monitor_error)


def test_pump_during_run_does_not_finalize_a_session(monitor):
    qmp, peer, session = monitor
    peer.feed(GREETING, CAPABILITIES_OK, SHUTDOWN_EVENT)
    qmp.negotiate()
    assert qmp.pump()
    assert qmp.pump()  # No event in this polling interval.
    peer.eof = True
    assert not qmp.pump()
    assert session.state is State.RUNNING
    assert qmp.finish(0) is State.DECIDING
