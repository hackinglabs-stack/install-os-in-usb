"""Background worker that keeps the interface responsive during an install.

The backends block for as long as the installation takes, so they run in a
``QThread`` and report back through signals.  Qt delivers queued signals on the
GUI thread, so the window never touches backend state directly.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QThread, Signal

from install_os_in_usb.backends import registry
from install_os_in_usb.backends.base import BackendError, InstallRequest, ResultDetail
from install_os_in_usb.core.i18n import translate

_COMPLETE = 100


@dataclass(frozen=True)
class InstallResult:
    """The terminal message and selected details emitted by the backend."""

    text: str
    details: tuple[str, ...] = ()


class InstallWorker(QThread):
    """Run one installation request and emit progress, messages and the result."""

    progress_changed = Signal(int)
    message = Signal(str)
    finished_ok = Signal(object)
    failed = Signal(object)
    cancelled = Signal(object)

    def __init__(self, request: InstallRequest, backend: object | None = None) -> None:
        super().__init__()
        self._request = request
        self._final_report = ""
        self._result_details: list[str] = []
        # The engine follows the mode in the request; tests pass their own.
        self._backend = backend if backend is not None else registry.backend_for(request.mode)

    # ------------------------------------------------------------------
    @property
    def backend(self) -> object:
        return self._backend

    def cancel(self) -> None:
        """Ask the backend to stop; the thread finishes on its own afterwards."""
        cancel = getattr(self._backend, "cancel", None)
        if callable(cancel):
            cancel()

    # ------------------------------------------------------------------
    def _report(self, percent: int | None, text: str) -> None:
        if percent is not None:
            self.progress_changed.emit(percent)
        if text:
            if percent == _COMPLETE:
                self._final_report = text
            if isinstance(text, ResultDetail) and text.summary not in self._result_details:
                self._result_details.append(text.summary)
            self.message.emit(text)

    def _result(self, text: str) -> InstallResult:
        return InstallResult(text, tuple(line for line in self._result_details if line != text))

    def run(self) -> None:
        """QThread entry point: never let an exception escape the thread."""
        self._final_report = ""
        self._result_details.clear()
        try:
            self._backend.run(self._request, self._report)  # type: ignore[attr-defined]
        except BackendError as exc:
            self.failed.emit(self._result(str(exc)))
            return
        except Exception as exc:  # a thread must not die silently
            message = translate("InstallWorker", "Unexpected error: {error}").format(error=exc)
            self.failed.emit(self._result(message))
            return
        if getattr(self._backend, "cancelled", False):
            message = self._final_report or translate(
                "InstallWorker", "Installation cancelled by the user."
            )
            self.cancelled.emit(self._result(message))
            return
        # The last 100% report describes the backend's outcome, including a VM
        # that closed without an installed system. Cleanup can add later log lines.
        self.finished_ok.emit(self._result(self._final_report))
