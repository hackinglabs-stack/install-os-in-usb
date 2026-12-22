"""Launcher state transitions. No VM, device, display or Qt event loop."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from install_os_in_usb.portable.session import Session, SessionDisk, State

STOP = {"event": "SHUTDOWN", "data": {"guest": True, "reason": "guest-shutdown"}}


def test_only_guest_shutdown_followed_by_exit_offers_a_decision():
    disk = Mock(spec=SessionDisk)
    worker = Session(disk)
    for event in ({"event": "RESET"}, {"event": "POWERDOWN"}, STOP):
        worker.event(event)
        assert worker.state == State.RUNNING
        with pytest.raises(RuntimeError):
            worker.stage_save()
        with pytest.raises(RuntimeError):
            worker.discard()
    assert worker.exited(0) == State.DECIDING
    assert not disk.mock_calls
    worker.discard()
    assert worker.state == State.DISCARDED
    disk.close.assert_called_once_with()
    with pytest.raises(RuntimeError):
        worker.stage_save()


@pytest.mark.parametrize(
    ("events", "exit_code"),
    [
        ([], 0),
        ([STOP], -9),
        ([STOP, {"event": "RESET"}], 0),
        ([{"event": "SHUTDOWN", "data": {"guest": False, "reason": "host-ui"}}], 0),
        ([{"event": "SHUTDOWN", "data": {"guest": True, "reason": "guest-panic"}}], 0),
        ([{"event": "SHUTDOWN", "data": None}], 0),
        ([{"event": "BLOCK_IO_ERROR"}, STOP], 0),
        ([{"event": "BLOCK_IMAGE_CORRUPTED"}, STOP], 0),
        ([{"event": "GUEST_PANICKED"}, STOP], 0),
    ],
)
def test_interrupted_vm_cannot_stage_a_save(events, exit_code):
    disk = Mock(spec=SessionDisk)
    worker = Session(disk)
    for event in events:
        worker.event(event)
    assert worker.exited(exit_code) == State.INTERRUPTED
    with pytest.raises(RuntimeError):
        worker.stage_save()
    with pytest.raises(RuntimeError):
        worker.exited(0)
    disk.stage.assert_not_called()
    worker.discard()
    disk.close.assert_called_once_with()


def test_failed_save_can_be_retried_and_success_is_not_activation():
    disk = Mock(spec=SessionDisk)
    worker = Session(disk)
    worker.event({"event": "RESET"})
    worker.event(STOP)
    worker.exited(0)

    def fail():
        assert worker.state == State.SAVING
        with pytest.raises(RuntimeError):
            worker.discard()
        raise OSError("conversion failed")

    disk.stage.side_effect = fail
    with pytest.raises(OSError):
        worker.stage_save()
    assert worker.state == State.DECIDING
    disk.stage.side_effect = None
    disk.stage.return_value = Path("next.raw")
    assert worker.stage_save() == Path("next.raw")
    assert worker.state == State.STAGED
    with pytest.raises(RuntimeError):
        worker.stage_save()
    with pytest.raises(RuntimeError):
        worker.discard()
    disk.close.assert_not_called()
