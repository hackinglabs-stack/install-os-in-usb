"""Window of the portable run: "Start my system" (prototype for #78).

This window is separate from the installer window. It never lists, opens or
writes a physical drive: it shows what a session engine reports and passes on
the user's explicit choices. Nothing in the program opens it yet, and no
engine ships with it: the session engine is draft #80, and the tests and
``experiments/launcher-prototype`` drive it with a declared simulated engine,
which the window announces with a banner.

The states mirror ``portable.session.State`` of draft #80 by value, so the
two can be joined without renaming anything once that draft is merged.
``STAGED`` means a new image was prepared and verified, never that it is
saved or active. While a copy is prepared, the engine may also report the
step it is about to start; :class:`SavePhase` mirrors
``portable.session.StagePhase`` of draft #80 by value in the same way.

Rules the tests hold the window to:

* closing the window never decides for the user while a choice is pending;
* Discard asks for confirmation, and Enter never saves or discards;
* Save is offered only after a regular shutdown and with enough room;
* a step is shown only while a copy is being prepared, never a percentage
  the engine did not measure;
* "Stop preparing" only asks the engine to stop before its next step: the
  window says a stop was requested until the engine reports the outcome, and
  it offers no stop once the last step has started;
* errors and limits are shown in the window, never only in a log.

Every text goes through :func:`translate` with the context
``"LauncherWindow"``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent, QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from install_os_in_usb import __version__
from install_os_in_usb.core import disks
from install_os_in_usb.core.i18n import translate
from install_os_in_usb.gui.desktop import dark_palette, label, theme

# Smallest height, in logical pixels, of the window's main actions.
ACTION_HEIGHT = 44


class EngineState(StrEnum):
    """What the session engine reports. Same values as ``portable.session.State``."""

    RUNNING = "running"
    DECIDING = "deciding"
    INTERRUPTED = "interrupted"
    SAVING = "saving"
    STAGED = "staged"
    DISCARDED = "discarded"


class SavePhase(StrEnum):
    """Steps of preparing a copy. Same values as ``portable.session.StagePhase``."""

    PREPARING = "preparing"
    COPYING = "copying"
    VERIFYING = "verifying"
    SYNCING = "syncing"


# States in which closing the window would leave a choice unmade.
PENDING = frozenset(
    {EngineState.RUNNING, EngineState.DECIDING, EngineState.INTERRUPTED, EngineState.SAVING}
)


@dataclass(frozen=True)
class VolumeInfo:
    """The USB volume as the engine measured it."""

    name: str
    free_bytes: int
    needed_bytes: int

    @property
    def fits(self) -> bool:
        return self.free_bytes >= self.needed_bytes


class LauncherEngine(Protocol):
    """Calls the window makes. The engine answers through ``LauncherWindow.report``.

    ``save`` and ``discard`` may return before the work is done; the engine
    reports the new state when it has one, from any thread. While saving, it
    may also report each step through ``LauncherWindow.report_phase``.

    ``cancel_save`` only records a request, from the GUI thread. Before each
    step, the engine checks it first and reports the step only if it goes on
    (with draft #80: raise ``StageCancelled`` from the progress callback). A
    stopped save reports ``deciding``, with any cleanup error as the error; a
    save that finishes first reports ``staged`` as usual.
    """

    simulated: bool

    def acceleration(self) -> str | None:
        """Return "KVM", "WHPX" or another accelerator, or None when QEMU emulates."""
        ...

    def volume(self) -> VolumeInfo: ...

    def request_shutdown(self) -> None: ...

    def save(self) -> None: ...

    def discard(self) -> None: ...

    def cancel_save(self) -> None:
        """Ask to stop preparing the copy before its next step. Never blocks."""
        ...

    def remove_host_temporaries(self) -> int:
        """Remove the app's own session folder on this PC; return what was left behind."""
        ...


def _gb(size: int) -> str:
    return disks.format_gb(size)


class LauncherWindow(QMainWindow):
    """Show one portable session and the choice at its end."""

    # Thread-safe entry point for the engine: state value, then an error or "".
    reported = Signal(str, str)
    # Thread-safe entry point for the step of a save in progress.
    phase_reported = Signal(str)

    def __init__(self, engine: LauncherEngine) -> None:
        super().__init__()
        self.engine = engine
        self.state = EngineState.RUNNING
        self.phase: SavePhase | None = None
        # True from "Stop preparing" until the engine reports the save's outcome.
        self.stop_requested = False
        self._cleaned = False
        # Replaced in tests; returns True only when the user confirms Discard.
        self.confirm_discard: Callable[[], bool] = self._ask_discard
        self.setWindowTitle(
            translate(
                "LauncherWindow", "Start my system — Install OS in USB {version} (beta)"
            ).format(version=__version__)
        )
        self._build()
        self.setStyleSheet(theme(dark_palette(self.palette())))
        self.reported.connect(self._on_reported, Qt.ConnectionType.QueuedConnection)
        self.phase_reported.connect(self._on_phase, Qt.ConnectionType.QueuedConnection)
        self.show_state(EngineState.RUNNING)
        self.resize(640, 620)

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    def _build(self) -> None:
        scroll = QScrollArea()
        scroll.setObjectName("workspace")
        scroll.setWidgetResizable(True)
        self.setCentralWidget(scroll)
        canvas = QWidget()
        canvas.setObjectName("canvas")
        scroll.setWidget(canvas)
        outer = QVBoxLayout(canvas)
        outer.setContentsMargins(24, 16, 24, 16)
        outer.setSpacing(12)
        self.heading = label(translate("LauncherWindow", "Start my system"), "heading")
        outer.addWidget(self.heading)
        self.version = label(
            translate("LauncherWindow", "Version {version} · beta").format(version=__version__),
            "muted",
        )
        outer.addWidget(self.version)
        self.prototype = label(
            translate(
                "LauncherWindow",
                "Prototype with a simulated engine: nothing is started, saved or deleted.",
            ),
            "notice",
        )
        self.prototype.setVisible(bool(getattr(self.engine, "simulated", False)))
        outer.addWidget(self.prototype)
        card = QFrame()
        card.setObjectName("card")
        body = QVBoxLayout(card)
        body.setContentsMargins(20, 18, 20, 18)
        body.setSpacing(10)
        outer.addWidget(card)
        outer.addStretch()
        self.title = label("", "model")
        self.text = label()
        self.notice = label("", "notice")
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)  # The engine reports no percentage: indeterminate.
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        self.progress.setAccessibleName(translate("LauncherWindow", "Preparing a verified copy"))
        self.step = label("", "detail")
        self.stop_note = label("", "detail")
        for widget in (
            self.title,
            self.text,
            self.notice,
            self.progress,
            self.step,
            self.stop_note,
        ):
            body.addWidget(widget)
        body.addWidget(self._rule())
        self.speed = label("", "muted")
        self.volume_line = label("", "detail")
        self.space_line = label("", "detail")
        for widget in (self.speed, self.volume_line, self.space_line):
            body.addWidget(widget)
        self.limits = label(
            translate(
                "LauncherWindow",
                "Changes are encrypted with a temporary key while the session runs. This does "
                "not encrypt the system stored on the USB drive.",
            ),
            "muted",
        )
        body.addWidget(self.limits)
        self.cleanup = QCheckBox(
            translate("LauncherWindow", "Remove the temporary files this app created on this PC")
        )
        self.cleanup.setChecked(True)
        self.cleanup_help = label(
            translate(
                "LauncherWindow",
                "Only the app's own session folder is removed. This is not a secure erase and "
                "does not hide that the system was used: system logs, swap and hibernation "
                "files, and anything an untrusted PC recorded, stay out of its reach.",
            ),
            "muted",
        )
        body.addWidget(self.cleanup)
        body.addWidget(self.cleanup_help)
        self.cleanup_result = label("", "detail")
        body.addWidget(self.cleanup_result)
        body.addLayout(self._build_actions())

    @staticmethod
    def _rule() -> QFrame:
        rule = QFrame()
        rule.setObjectName("rule")
        rule.setFixedHeight(1)
        return rule

    @staticmethod
    def _button(text: str, role: str = "") -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(role)
        button.setMinimumHeight(ACTION_HEIGHT)
        button.setAutoDefault(False)
        button.setDefault(False)
        return button

    def _build_actions(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        self.shutdown_btn = self._button(translate("LauncherWindow", "Shut down the system"))
        self.shutdown_btn.clicked.connect(self._shutdown)
        self.stop_btn = self._button(translate("LauncherWindow", "Stop preparing"))
        self.stop_btn.clicked.connect(self._stop)
        self.discard_btn = self._button(translate("LauncherWindow", "Discard…"))
        self.discard_btn.clicked.connect(self._discard)
        self.save_btn = self._button(
            translate("LauncherWindow", "Save to the USB drive"), "primary"
        )
        self.save_btn.clicked.connect(self._save)
        self.close_btn = self._button(translate("LauncherWindow", "Close"))
        self.close_btn.clicked.connect(self.close)
        row.addWidget(self.shutdown_btn)
        row.addWidget(self.stop_btn)
        row.addStretch()
        for button in (self.discard_btn, self.save_btn, self.close_btn):
            row.addWidget(button)
        return row

    # ------------------------------------------------------------------
    # States
    # ------------------------------------------------------------------
    def report(self, state: str, error: str = "") -> None:
        """Called by the engine, from any thread."""
        self.reported.emit(str(state), error)

    def _on_reported(self, state: str, error: str) -> None:
        self.show_state(EngineState(state), error)

    def report_phase(self, phase: str) -> None:
        """Called by the engine, from any thread, before each step of a save."""
        self.phase_reported.emit(str(phase))

    def _on_phase(self, value: str) -> None:
        # A step that arrives after the save has ended, or one this window
        # does not know, changes nothing: the state alone stays truthful.
        if self.state is not EngineState.SAVING:
            return
        try:
            phase = SavePhase(value)
        except ValueError:
            return
        self.phase = phase
        phases = list(SavePhase)
        text = translate("LauncherWindow", "Step {number} of {total}: {step}").format(
            number=phases.index(phase) + 1, total=len(phases), step=self._phase_text(phase)
        )
        self.step.setText(text)
        self.step.show()
        self.progress.setAccessibleDescription(text)
        self._show_stop()

    def show_state(self, state: EngineState, error: str = "") -> None:
        """Show one state. ``error`` is shown in the window, never only logged."""
        stop_outcome = ""
        if state is not EngineState.SAVING or self.state is not EngineState.SAVING:
            # A new save starts without the last one's step or stop request.
            if self.stop_requested and self.state is EngineState.SAVING:
                stop_outcome = self._stop_outcome(state)
            self.stop_requested = False
            self.phase = None
            self.step.clear()
            self.progress.setAccessibleDescription("")
        self.state = state
        volume = self.engine.volume()
        deciding = state is EngineState.DECIDING
        choosing = state in (EngineState.DECIDING, EngineState.INTERRUPTED)
        finished = state in (EngineState.STAGED, EngineState.DISCARDED)
        self.title.setText(self._title(state))
        self.text.setText(self._text(state))
        problems = [text for text in (stop_outcome, error) if text]
        if deciding and not volume.fits:
            problems.append(
                translate(
                    "LauncherWindow",
                    "Not enough space on {volume}: {needed} GB needed, {free} GB free. "
                    "Free some space on the drive and try again, or discard the changes.",
                ).format(
                    volume=volume.name,
                    needed=_gb(volume.needed_bytes),
                    free=_gb(volume.free_bytes),
                )
            )
        self.notice.setText("\n".join(problems))
        self.notice.setVisible(bool(problems))
        self.progress.setVisible(state is EngineState.SAVING)
        self.step.setVisible(state is EngineState.SAVING and self.phase is not None)
        accel = self.engine.acceleration()
        self.speed.setText(
            translate("LauncherWindow", "Hardware acceleration: {name}").format(name=accel)
            if accel
            else translate(
                "LauncherWindow", "No hardware acceleration: the system runs noticeably slower."
            )
        )
        self.speed.setVisible(state is EngineState.RUNNING)
        self.volume_line.setText(
            translate("LauncherWindow", "USB volume: {volume}").format(volume=volume.name)
        )
        self.space_line.setText(
            translate(
                "LauncherWindow", "Room for a new copy: {needed} GB needed, {free} GB free"
            ).format(needed=_gb(volume.needed_bytes), free=_gb(volume.free_bytes))
        )
        self.space_line.setVisible(deciding)
        self.limits.setVisible(state in (EngineState.RUNNING, EngineState.DECIDING))
        for widget in (self.cleanup, self.cleanup_help):
            widget.setVisible(choosing)
        self.shutdown_btn.setVisible(state is EngineState.RUNNING)
        self._show_stop()
        self.save_btn.setVisible(deciding)
        self.save_btn.setEnabled(deciding and volume.fits)
        self.discard_btn.setVisible(choosing)
        self.close_btn.setVisible(finished)
        if finished:
            self._remove_temporaries()

    def _show_stop(self) -> None:
        saving = self.state is EngineState.SAVING
        # The last step has no step after it, so a stop could no longer act.
        last = self.phase is SavePhase.SYNCING
        self.stop_btn.setVisible(saving)
        self.stop_btn.setEnabled(saving and not self.stop_requested and not last)
        if not saving:
            text = ""
        elif self.stop_requested:
            text = translate(
                "LauncherWindow",
                "Stop requested. The step in progress finishes first.",
            )
        elif last:
            text = translate(
                "LauncherWindow", "Last step: preparing the copy can no longer be stopped."
            )
        else:
            text = ""
        self.stop_note.setText(text)
        self.stop_note.setVisible(bool(text))
        self.stop_btn.setAccessibleDescription(text)

    @staticmethod
    def _stop_outcome(state: EngineState) -> str:
        if state is EngineState.DECIDING:
            return translate(
                "LauncherWindow",
                "Preparing the copy was stopped. The system on the USB drive is unchanged.",
            )
        if state is EngineState.STAGED:
            return translate(
                "LauncherWindow",
                "The copy was finished before the stop could take effect.",
            )
        return ""

    @staticmethod
    def _title(state: EngineState) -> str:
        return {
            EngineState.RUNNING: translate("LauncherWindow", "Your system is running"),
            EngineState.DECIDING: translate("LauncherWindow", "Keep the changes?"),
            EngineState.INTERRUPTED: translate(
                "LauncherWindow", "The session did not end with a regular shutdown"
            ),
            EngineState.SAVING: translate("LauncherWindow", "Preparing a verified copy…"),
            EngineState.STAGED: translate("LauncherWindow", "New copy prepared and verified"),
            EngineState.DISCARDED: translate("LauncherWindow", "Changes discarded"),
        }[state]

    @staticmethod
    def _phase_text(phase: SavePhase) -> str:
        return {
            SavePhase.PREPARING: translate(
                "LauncherWindow", "checking the system and the room on the USB drive"
            ),
            SavePhase.COPYING: translate(
                "LauncherWindow", "writing the new copy with the session's changes"
            ),
            SavePhase.VERIFYING: translate(
                "LauncherWindow", "comparing the new copy with the session"
            ),
            SavePhase.SYNCING: translate(
                "LauncherWindow", "making sure the new copy is stored on the USB drive"
            ),
        }[phase]

    @staticmethod
    def _text(state: EngineState) -> str:
        return {
            EngineState.RUNNING: translate(
                "LauncherWindow",
                "Use it in its own window. When you are done, shut it down from inside the "
                "system or with the button below, then choose whether to keep the changes. "
                "Closing this window does not end the session.",
            ),
            EngineState.DECIDING: translate(
                "LauncherWindow",
                "Save prepares a new copy of the system with every change written to its "
                "disk, deletions included. Documents that were never saved, the session's "
                "memory and actions already taken on online services are not kept or undone. "
                "The current system stays as it is until the new copy is activated.\n"
                "Discard deletes the session's changes and leaves the system on the USB drive "
                "as it was.",
            ),
            EngineState.INTERRUPTED: translate(
                "LauncherWindow",
                "The changes of this session cannot be saved. Discard them to release the USB "
                "drive: the system stored on it stays as it was.",
            ),
            EngineState.SAVING: translate(
                "LauncherWindow",
                "This can take several minutes. Do not unplug the USB drive. The current "
                "system stays as it is.",
            ),
            EngineState.STAGED: translate(
                "LauncherWindow",
                "It is not active yet: the next start still uses the previous system. "
                "Activating the new copy is not available in this build.",
            ),
            EngineState.DISCARDED: translate(
                "LauncherWindow",
                "The system on the USB drive is unchanged. You can close this window.",
            ),
        }[state]

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _shutdown(self) -> None:
        if self.state is EngineState.RUNNING:
            self.engine.request_shutdown()

    def _save(self) -> None:
        if self.state is EngineState.DECIDING and self.engine.volume().fits:
            self.show_state(EngineState.SAVING)
            self.engine.save()

    def _stop(self) -> None:
        if (
            self.state is EngineState.SAVING
            and not self.stop_requested
            and self.phase is not SavePhase.SYNCING
        ):
            self.stop_requested = True
            self._show_stop()
            self.engine.cancel_save()

    def _discard(self) -> None:
        if self.state in (EngineState.DECIDING, EngineState.INTERRUPTED) and (
            self.confirm_discard()
        ):
            self.engine.discard()

    def _ask_discard(self) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(translate("LauncherWindow", "Discard the changes?"))
        box.setText(
            translate(
                "LauncherWindow",
                "Every change made during this session will be deleted. This cannot be undone.",
            )
        )
        discard = box.addButton(
            translate("LauncherWindow", "Discard the changes"),
            QMessageBox.ButtonRole.DestructiveRole,
        )
        keep = box.addButton(
            translate("LauncherWindow", "Go back"), QMessageBox.ButtonRole.RejectRole
        )
        discard.setAutoDefault(False)
        box.setDefaultButton(keep)
        box.setEscapeButton(keep)
        box.exec()
        return box.clickedButton() is discard

    def _remove_temporaries(self) -> None:
        if self._cleaned or not self.cleanup.isChecked():
            return
        self._cleaned = True
        try:
            left = self.engine.remove_host_temporaries()
        except OSError as exc:
            text = translate(
                "LauncherWindow", "The temporary files could not be removed: {error}"
            ).format(error=exc.strerror or exc)
        else:
            text = (
                translate(
                    "LauncherWindow", "Temporary items that could not be removed: {count}."
                ).format(count=left)
                if left
                else translate("LauncherWindow", "Temporary files on this PC removed.")
            )
        self.cleanup_result.setText(text)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # Qt naming, not ours
        """Enter and Return never trigger Save or Discard."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:  # Qt naming, not ours
        if self.state not in PENDING:
            event.accept()
            return
        event.ignore()
        if self.state is EngineState.RUNNING:
            text = translate("LauncherWindow", "Shut down the system before closing this window.")
        elif self.state is EngineState.SAVING:
            text = translate(
                "LauncherWindow", "Wait until the copy is ready before closing this window."
            )
        else:
            text = translate(
                "LauncherWindow",
                "Choose Save or Discard first: closing the window does not decide.",
            )
        self.notice.setText(text)
        self.notice.show()
