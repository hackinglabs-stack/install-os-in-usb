"""The portable-run window with a simulated engine. No VM, drive or network.

The engine here is declared simulated: it records the calls the window makes
and never starts, saves or deletes anything.
"""

from __future__ import annotations

import threading

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QCloseEvent, QKeyEvent
from PySide6.QtWidgets import QApplication

from install_os_in_usb.core import i18n
from install_os_in_usb.gui import launcher
from install_os_in_usb.gui.launcher import EngineState, LauncherWindow, SavePhase, VolumeInfo

GB = 1000**3


class SimulatedEngine:
    simulated = True

    def __init__(self, free: int = 40 * GB, needed: int = 24 * GB, accel: str | None = "KVM"):
        self.calls: list[str] = []
        self._volume = VolumeInfo("DATI-USB", free, needed)
        self._accel = accel
        self.left_behind = 0
        self.cleanup_error: OSError | None = None

    def acceleration(self) -> str | None:
        return self._accel

    def volume(self) -> VolumeInfo:
        return self._volume

    def request_shutdown(self) -> None:
        self.calls.append("shutdown")

    def save(self) -> None:
        self.calls.append("save")

    def discard(self) -> None:
        self.calls.append("discard")

    def remove_host_temporaries(self) -> int:
        self.calls.append("cleanup")
        if self.cleanup_error:
            raise self.cleanup_error
        return self.left_behind


@pytest.fixture
def window(qapp):
    engine = SimulatedEngine()
    result = LauncherWindow(engine)
    yield result, engine
    result.state = EngineState.DISCARDED
    result.close()


def visible(widget) -> bool:
    return not widget.isHidden()


def press_enter(target) -> None:
    for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        QApplication.sendEvent(
            target, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
        )


def test_states_match_the_session_engine_values():
    """Same values as portable.session.State in draft #80, so they can be joined."""
    assert [s.value for s in EngineState] == [
        "running",
        "deciding",
        "interrupted",
        "saving",
        "staged",
        "discarded",
    ]


def test_simulated_engine_is_announced(window, qapp):
    win, _ = window
    assert visible(win.prototype) and win.prototype.text()
    real = SimulatedEngine()
    real.simulated = False
    other = LauncherWindow(real)
    assert not visible(other.prototype)
    other.state = EngineState.DISCARDED
    other.close()


def test_running_offers_only_shutdown_and_shows_speed(window):
    win, engine = window
    assert visible(win.shutdown_btn)
    for button in (win.save_btn, win.discard_btn, win.close_btn):
        assert not visible(button)
    assert "KVM" in win.speed.text()
    win.shutdown_btn.click()
    assert engine.calls == ["shutdown"]


def test_no_acceleration_says_it_will_be_slow(qapp):
    win = LauncherWindow(SimulatedEngine(accel=None))
    assert "KVM" not in win.speed.text() and win.speed.text()
    win.state = EngineState.DISCARDED
    win.close()


def test_deciding_shows_room_and_both_choices(window):
    win, _ = window
    win.show_state(EngineState.DECIDING)
    assert visible(win.save_btn) and win.save_btn.isEnabled()
    assert visible(win.discard_btn)
    assert not visible(win.shutdown_btn)
    assert "24" in win.space_line.text() and "40" in win.space_line.text()
    assert "DATI-USB" in win.volume_line.text()
    assert visible(win.cleanup) and win.cleanup.isChecked()


def test_save_is_refused_without_room_and_says_why(qapp):
    engine = SimulatedEngine(free=10 * GB, needed=24 * GB)
    win = LauncherWindow(engine)
    win.show_state(EngineState.DECIDING)
    assert not win.save_btn.isEnabled()
    assert visible(win.notice) and "DATI-USB" in win.notice.text()
    win._save()
    assert engine.calls == []
    win.state = EngineState.DISCARDED
    win.close()


def test_interrupted_session_offers_discard_only(window):
    win, _ = window
    win.show_state(EngineState.INTERRUPTED)
    assert not visible(win.save_btn)
    assert visible(win.discard_btn)
    win._save()
    assert win.state is EngineState.INTERRUPTED


def test_discard_needs_confirmation(window):
    win, engine = window
    win.show_state(EngineState.DECIDING)
    win.confirm_discard = lambda: False
    win.discard_btn.click()
    assert engine.calls == []
    win.confirm_discard = lambda: True
    win.discard_btn.click()
    assert engine.calls == ["discard"]


def test_enter_never_saves_or_discards(window):
    win, engine = window
    win.show_state(EngineState.DECIDING)
    win.confirm_discard = lambda: True
    for target in (win, win.save_btn, win.discard_btn):
        target.setFocus()
        press_enter(target)
    assert engine.calls == []
    for button in (win.save_btn, win.discard_btn, win.shutdown_btn, win.close_btn):
        assert not button.autoDefault() and not button.isDefault()


@pytest.mark.parametrize(
    "state",
    [EngineState.RUNNING, EngineState.DECIDING, EngineState.INTERRUPTED, EngineState.SAVING],
)
def test_closing_never_decides_while_a_choice_is_pending(window, state):
    win, engine = window
    win.show_state(state)
    event = QCloseEvent()
    win.closeEvent(event)
    assert not event.isAccepted()
    assert visible(win.notice) and win.notice.text()
    assert "discard" not in engine.calls and "save" not in engine.calls


def test_save_shows_progress_until_the_engine_reports(window, qapp):
    win, engine = window
    win.show_state(EngineState.DECIDING)
    win.save_btn.click()
    assert engine.calls == ["save"]
    assert win.state is EngineState.SAVING
    assert visible(win.progress) and win.progress.maximum() == 0
    win.report("staged")
    qapp.processEvents()
    assert win.state is EngineState.STAGED


def test_save_steps_match_the_session_engine_values():
    """Same values as portable.session.StagePhase in draft #80 (178afc9)."""
    assert [p.value for p in SavePhase] == ["preparing", "copying", "verifying", "syncing"]


def start_saving(win, qapp) -> None:
    win.show_state(EngineState.DECIDING)
    win.save_btn.click()
    qapp.processEvents()
    assert win.state is EngineState.SAVING


def test_each_reported_step_is_shown_without_a_made_up_percentage(window, qapp):
    win, _ = window
    start_saving(win, qapp)
    assert not visible(win.step)
    for number, phase in enumerate(SavePhase, 1):
        win.report_phase(phase.value)
        qapp.processEvents()
        assert win.phase is phase
        assert visible(win.step) and f" {number} " in win.step.text()
        assert win.progress.accessibleDescription() == win.step.text()
        # The engine reports steps, not amounts: the bar stays indeterminate.
        assert win.progress.maximum() == 0
    assert "4" in win.step.text()


def test_a_step_reported_from_a_worker_thread_reaches_the_window(window, qapp):
    win, _ = window
    start_saving(win, qapp)
    worker = threading.Thread(target=win.report_phase, args=("copying",))
    worker.start()
    worker.join()
    qapp.processEvents()
    assert win.phase is SavePhase.COPYING and visible(win.step)


@pytest.mark.parametrize("state", [EngineState.DECIDING, EngineState.STAGED])
def test_a_late_step_after_the_save_changes_nothing(window, qapp, state):
    win, _ = window
    start_saving(win, qapp)
    win.report_phase("verifying")
    win.report("staged" if state is EngineState.STAGED else "deciding", "")
    win.report_phase("syncing")
    qapp.processEvents()
    assert win.state is state
    assert win.phase is None and not visible(win.step) and not win.step.text()
    assert not win.progress.accessibleDescription()


def test_an_unknown_step_is_ignored(window, qapp):
    win, _ = window
    start_saving(win, qapp)
    win.report_phase("copying")
    win.report_phase("defragmenting")
    qapp.processEvents()
    assert win.phase is SavePhase.COPYING


def test_a_new_save_starts_without_the_last_step(window, qapp):
    win, _ = window
    start_saving(win, qapp)
    win.report_phase("syncing")
    win.report("deciding", "The copy did not match the session.")
    qapp.processEvents()
    start_saving(win, qapp)
    assert win.phase is None and not visible(win.step)
    # The engine confirming the state it is already in keeps the step.
    win.report_phase("copying")
    win.report("saving")
    qapp.processEvents()
    assert win.phase is SavePhase.COPYING and visible(win.step)


def test_steps_read_in_both_languages(window, qapp):
    win, _ = window
    start_saving(win, qapp)
    win.report_phase("copying")
    qapp.processEvents()
    assert win.step.text().startswith("Passo 2 di 4")
    i18n.install("en")
    try:
        for phase in SavePhase:
            win.report_phase(phase.value)
            qapp.processEvents()
            assert win.step.text().startswith("Step ")
            assert win.step.text().split(": ", 1)[1]
    finally:
        i18n.install(i18n.DEFAULT_LANGUAGE)


def test_staged_is_never_called_saved_or_active(window):
    win, _ = window
    win.show_state(EngineState.STAGED)
    italian = (win.title.text() + " " + win.text.text()).lower()
    assert "non è ancora attiva" in italian and "salvat" not in italian
    i18n.install("en")
    try:
        win.show_state(EngineState.STAGED)
        text = (win.title.text() + " " + win.text.text()).lower()
        assert "prepared and verified" in text and "not active yet" in text
        assert "saved" not in text
    finally:
        i18n.install(i18n.DEFAULT_LANGUAGE)


def test_failed_save_returns_to_the_choice_with_the_error_on_screen(window, qapp):
    win, _ = window
    win.show_state(EngineState.DECIDING)
    win.save_btn.click()
    win.report("deciding", "The copy did not match the session.")
    qapp.processEvents()
    assert win.state is EngineState.DECIDING
    assert visible(win.notice) and "did not match" in win.notice.text()
    assert visible(win.save_btn) and visible(win.discard_btn)


def test_temporaries_are_removed_once_after_the_choice(window):
    win, engine = window
    win.show_state(EngineState.DISCARDED)
    win.show_state(EngineState.DISCARDED)
    assert engine.calls == ["cleanup"]
    assert win.cleanup_result.text()
    assert visible(win.close_btn)


def test_temporaries_are_kept_when_unticked(window):
    win, engine = window
    win.show_state(EngineState.DECIDING)
    win.cleanup.setChecked(False)
    win.show_state(EngineState.STAGED)
    assert engine.calls == []


@pytest.mark.parametrize(("left", "error"), [(3, None), (0, OSError(13, "Permission denied"))])
def test_leftovers_and_errors_of_the_cleanup_are_reported(qapp, left, error):
    engine = SimulatedEngine()
    engine.left_behind = left
    engine.cleanup_error = error
    win = LauncherWindow(engine)
    win.show_state(EngineState.DISCARDED)
    text = win.cleanup_result.text()
    assert ("3" in text) if left else ("Permission denied" in text)
    win.close()


def test_actions_are_tall_enough_and_named(window):
    win, _ = window
    for button in (win.shutdown_btn, win.save_btn, win.discard_btn, win.close_btn):
        assert button.minimumHeight() >= launcher.ACTION_HEIGHT
        assert button.text()
    assert win.progress.accessibleName()


def test_every_state_reads_in_english(qapp):
    """Texts are looked up when the window is built or a state is shown."""
    i18n.install("en")
    try:
        win = LauncherWindow(SimulatedEngine())
        assert win.heading.text() == "Start my system"
        for state in EngineState:
            win.show_state(state)
            assert win.title.text() and win.text.text()
        assert win.save_btn.text() == "Save to the USB drive"
        win.close()
    finally:
        i18n.install(i18n.DEFAULT_LANGUAGE)


def test_narrow_window_keeps_the_actions_reachable(window, qapp):
    win, _ = window
    win.show_state(EngineState.DECIDING)
    win.resize(360, 480)
    win.show()
    qapp.processEvents()
    scroll = win.centralWidget()
    assert scroll.widgetResizable()
    content = scroll.widget()
    assert content.minimumSizeHint().height() > 0
    # The buttons stay inside the scrollable content, so scrolling reaches them.
    assert content.isAncestorOf(win.save_btn) and content.isAncestorOf(win.discard_btn)
    win.hide()
