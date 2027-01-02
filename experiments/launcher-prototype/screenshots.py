"""Render the portable-run window in every state with a SIMULATED engine.

Nothing is started, saved or deleted: the engine below only returns sample
values, and the window shows its "Prototype with a simulated engine" banner.

    QT_QPA_PLATFORM=offscreen python experiments/launcher-prototype/screenshots.py OUT \
        [--language it|en] [--scale 1.25] [--width 640] [--dark]

Writes OUT/<language>-<state>.png for each state.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

GB = 1000**3


class SimulatedEngine:
    simulated = True

    def __init__(self, free: int) -> None:
        self.free = free

    def acceleration(self) -> str | None:
        return "KVM"

    def volume(self):
        from install_os_in_usb.gui.launcher import VolumeInfo

        return VolumeInfo("DATI-USB", self.free, 24 * GB)

    def request_shutdown(self) -> None: ...

    def save(self) -> None: ...

    def discard(self) -> None: ...

    def cancel_save(self) -> None: ...

    def remove_host_temporaries(self) -> int:
        return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--language", default="it")
    parser.add_argument("--scale", default="1")
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--dark", action="store_true")
    args = parser.parse_args()
    os.environ["QT_SCALE_FACTOR"] = args.scale
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QApplication

    from install_os_in_usb.core import i18n
    from install_os_in_usb.gui.launcher import EngineState, LauncherWindow

    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    if args.dark:
        palette = QPalette()
        palette.setColor(QPalette.ColorRole.Window, QColor("#1e1e1e"))
        palette.setColor(QPalette.ColorRole.WindowText, QColor("#f0f0f0"))
        app.setPalette(palette)
    i18n.install(args.language)
    args.out.mkdir(parents=True, exist_ok=True)
    # state, free bytes, error, sample step, then "stop" (Stop preparing
    # clicked) or "stopped" (the engine then reported the outcome).
    samples = [
        (EngineState.RUNNING, 40 * GB, "", "", ""),
        (EngineState.DECIDING, 40 * GB, "", "", ""),
        (EngineState.DECIDING, 10 * GB, "", "", ""),
        (EngineState.INTERRUPTED, 40 * GB, "", "", ""),
        (EngineState.SAVING, 40 * GB, "", "", ""),
        (EngineState.SAVING, 40 * GB, "", "copying", ""),
        (EngineState.SAVING, 40 * GB, "", "copying", "stop"),
        (EngineState.SAVING, 40 * GB, "", "syncing", ""),
        (EngineState.DECIDING, 40 * GB, "", "copying", "stopped"),
        (EngineState.STAGED, 40 * GB, "", "", ""),
        (EngineState.DISCARDED, 40 * GB, "", "", ""),
    ]
    for index, (state, free, error, phase, stop) in enumerate(samples, 1):
        window = LauncherWindow(SimulatedEngine(free))
        window.resize(args.width, 10)
        window.show_state(EngineState.SAVING if stop else state, error)
        if phase:
            # A sample step, as portable.session.StagePhase would report it.
            window.report_phase(phase)
            app.processEvents()
        if stop:
            window.stop_btn.click()
        if stop == "stopped":
            window.show_state(state, error)
        height = window.centralWidget().widget().sizeHint().height() + 4
        window.resize(args.width, height)
        window.show()
        app.processEvents()
        suffix = (
            ("-nospace" if free < 24 * GB else "")
            + (f"-{phase}" if phase and not stop else "")
            + (f"-{stop}" if stop else "")
        )
        name = f"{args.language}-{index}-{state.value}{suffix}.png"
        window.grab().save(str(args.out / name))
        window.state = EngineState.DISCARDED
        window.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
