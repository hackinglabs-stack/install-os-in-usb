"""Main window (PySide6)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from install_os_in_usb import __version__
from install_os_in_usb.core import disks


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"Install OS in USB {__version__}")
        self.resize(720, 520)

        root = QWidget()
        layout = QVBoxLayout(root)
        self.setCentralWidget(root)

        # --- ISO file ---
        iso_row = QHBoxLayout()
        iso_row.addWidget(QLabel("File ISO:"))
        self.iso_edit = QLineEdit()
        self.iso_edit.setPlaceholderText("Seleziona un file .iso")
        iso_row.addWidget(self.iso_edit, 1)
        iso_btn = QPushButton("Sfoglia…")
        iso_btn.clicked.connect(self._choose_iso)
        iso_row.addWidget(iso_btn)
        layout.addLayout(iso_row)

        # --- Target USB drive ---
        disk_row = QHBoxLayout()
        disk_row.addWidget(QLabel("Disco USB:"))
        self.disk_combo = QComboBox()
        disk_row.addWidget(self.disk_combo, 1)
        refresh_btn = QPushButton("Aggiorna")
        refresh_btn.clicked.connect(self._refresh_disks)
        disk_row.addWidget(refresh_btn)
        layout.addLayout(disk_row)

        # --- Installation mode ---
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Modalità:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Macchina virtuale (qualsiasi ISO)", "vm")
        self.mode_combo.addItem("Offline Debian/Ubuntu (in sviluppo)", "linux_offline")
        self.mode_combo.addItem("Offline Windows (in sviluppo)", "windows_offline")
        mode_row.addWidget(self.mode_combo, 1)
        layout.addLayout(mode_row)

        # --- Progress and log ---
        self.progress = QProgressBar()
        self.progress.setValue(0)
        layout.addWidget(self.progress)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        layout.addWidget(self.log, 1)

        # --- Actions ---
        action_row = QHBoxLayout()
        action_row.addStretch(1)
        self.start_btn = QPushButton("Avvia installazione")
        self.start_btn.clicked.connect(self._start)
        action_row.addWidget(self.start_btn)
        layout.addLayout(action_row)

        warning = QLabel("⚠ Il disco selezionato verrà cancellato completamente.")
        warning.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(warning)

        self._refresh_disks()

    # ------------------------------------------------------------------
    def _choose_iso(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Seleziona ISO", "", "Immagini ISO (*.iso)")
        if path:
            self.iso_edit.setText(path)
            self._log(f"ISO selezionata: {path}")

    def _refresh_disks(self) -> None:
        self.disk_combo.clear()
        found = disks.list_removable_disks()
        if not found:
            self.disk_combo.addItem("Nessun disco USB rilevato", None)
            return
        for d in found:
            self.disk_combo.addItem(f"{d.device}  —  {d.model}  ({d.size_gb:.1f} GB)", d)
        self._log(f"Rilevati {len(found)} dischi USB.")

    def _start(self) -> None:
        self._log("Avvio installazione: non ancora implementato (v0.1 in sviluppo).")

    def _log(self, text: str) -> None:
        self.log.appendPlainText(text)


def run(argv: list[str]) -> int:
    app = QApplication(argv)
    win = MainWindow()
    win.show()
    return app.exec()
