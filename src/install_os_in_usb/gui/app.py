"""Main window (PySide6).

Every text the user reads goes through :func:`translate` with the context
``"MainWindow"``, and is looked up when the window is built or the message
is shown, never when this module is imported: :func:`i18n.install` runs
after the import.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, Qt, QTranslator
from PySide6.QtGui import QCloseEvent, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from install_os_in_usb import __version__, resources
from install_os_in_usb.backends import image_writer, registry, vm
from install_os_in_usb.backends.base import (
    OFFERED_LOCALES,
    OFFERED_TIME_ZONES,
    BackendError,
    InstallMode,
    InstallRequest,
    UserSettings,
)
from install_os_in_usb.core import disks, hostsettings, i18n, privileges, report
from install_os_in_usb.core.i18n import format_decimal, translate
from install_os_in_usb.gui.worker import InstallWorker


def confirm_word() -> str:
    """The word the user types to let a drive be erased, in the interface language.

    The dialog shows this word and compares the answer with it, so the two
    cannot disagree in any language.
    """
    return translate("MainWindow", "ERASE")


def _file_filter(name: str, pattern: str) -> str:
    """One entry of a file dialog's filter: the translated name, then the pattern Qt reads.

    The pattern stays out of the catalog, so a translation cannot break it.
    """
    return f"{name} ({pattern})"


class MainWindow(QMainWindow):
    """The single window of the application."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(
            translate("MainWindow", "Install OS in USB {version} — BETA").format(
                version=__version__
            )
        )
        self.resize(760, 620)
        self._worker: InstallWorker | None = None
        # The ISO whose VM-mode note is already in the log, so switching
        # modes back and forth does not repeat it.
        self._noted_iso = ""

        root = QWidget()
        layout = QVBoxLayout(root)
        self.setCentralWidget(root)

        layout.addWidget(self._build_beta_banner())
        layout.addLayout(self._build_iso_row())
        layout.addLayout(self._build_disk_row())
        layout.addLayout(self._build_mode_row())
        layout.addWidget(self._build_user_box())
        layout.addWidget(self._build_advanced_box())
        layout.addWidget(self._build_progress())
        layout.addWidget(self._build_log(), 1)
        layout.addLayout(self._build_action_row())

        warning = QLabel(
            translate("MainWindow", "\u26a0 The selected drive will be completely erased.")
        )
        warning.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(warning)

        self._refresh_disks()
        hint = privileges.privilege_hint()
        if hint:
            self._log(hint)

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    def _build_beta_banner(self) -> QLabel:
        """State plainly, before anything else, that this is a beta.

        The program erases a drive, so the user has to know what they are
        trusting it with before they pick one - not afterwards, in a README
        they may never open.
        """
        banner = QLabel(
            translate(
                "MainWindow",
                "\u26a0  BETA VERSION {version} — software under development and testing.\n"
                "So far only one drive made by this program (in virtual machine mode) "
                "has been tried on a real PC: use only drives and data you can afford "
                "to lose, and keep a backup.",
            ).format(version=__version__)
        )
        banner.setWordWrap(True)
        banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        banner.setStyleSheet(
            "QLabel {"
            " background-color: #8a6d00;"
            " color: #ffffff;"
            " border-radius: 4px;"
            " padding: 8px;"
            " font-weight: bold;"
            "}"
        )
        self.beta_banner = banner
        return banner

    def _build_iso_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel(translate("MainWindow", "ISO file:")))
        self.iso_edit = QLineEdit()
        self.iso_edit.setPlaceholderText(translate("MainWindow", "Select an .iso file"))
        row.addWidget(self.iso_edit, 1)
        self.iso_btn = QPushButton(translate("MainWindow", "Browse…"))
        self.iso_btn.clicked.connect(self._choose_iso)
        row.addWidget(self.iso_btn)
        return row

    def _build_disk_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel(translate("MainWindow", "USB drive:")))
        self.disk_combo = QComboBox()
        row.addWidget(self.disk_combo, 1)
        self.refresh_btn = QPushButton(translate("MainWindow", "Refresh"))
        self.refresh_btn.clicked.connect(self._refresh_disks)
        row.addWidget(self.refresh_btn)
        return row

    def _build_mode_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel(translate("MainWindow", "Mode:")))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem(
            translate("MainWindow", "Virtual machine (any ISO)"), InstallMode.VM.value
        )
        self.mode_combo.addItem(
            translate("MainWindow", "Offline Debian/Ubuntu (without a virtual machine)"),
            InstallMode.LINUX_OFFLINE.value,
        )
        self.mode_combo.addItem(
            translate("MainWindow", "Offline Windows (without a virtual machine, from Windows)"),
            InstallMode.WINDOWS_OFFLINE.value,
        )
        self.mode_combo.addItem(
            translate(
                "MainWindow", "Disk image as it is (.bin, .img: ChromeOS Flex, FydeOS…)"
            ),
            InstallMode.IMAGE.value,
        )
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        row.addWidget(self.mode_combo, 1)
        return row

    def _build_user_box(self) -> QGroupBox:
        """Account and locale settings, used only by the offline modes.

        VM mode hides this: the distribution's own installer asks these
        questions itself, so showing them twice would be a lie about which
        answer wins.
        """
        self.user_box = QGroupBox(translate("MainWindow", "Settings for the installed system"))
        form = QFormLayout(self.user_box)
        self.full_name_edit = QLineEdit()
        # An example of a full name and of the user name that goes with it.
        self.full_name_edit.setPlaceholderText(translate("MainWindow", "John Smith"))
        form.addRow(translate("MainWindow", "Full name:"), self.full_name_edit)
        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText(translate("MainWindow", "john"))
        form.addRow(translate("MainWindow", "User name:"), self.username_edit)
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow(translate("MainWindow", "Password:"), self.password_edit)
        self.show_password_check = QCheckBox(translate("MainWindow", "Show password"))
        self.show_password_check.toggled.connect(self._on_show_password)
        form.addRow(self.show_password_check)
        self.hostname_edit = QLineEdit()
        self.hostname_edit.setPlaceholderText(
            translate("MainWindow", "if empty: the user name (with Windows: username-PC)")
        )
        form.addRow(translate("MainWindow", "Computer name:"), self.hostname_edit)
        self.locale_combo = QComboBox()
        self.locale_combo.setEditable(True)
        self.locale_combo.addItems(OFFERED_LOCALES)
        self._start_from(self.locale_combo, hostsettings.locale_name())
        form.addRow(translate("MainWindow", "System language:"), self.locale_combo)
        self.timezone_combo = QComboBox()
        self.timezone_combo.setEditable(True)
        self.timezone_combo.addItems(OFFERED_TIME_ZONES)
        self._start_from(self.timezone_combo, hostsettings.time_zone())
        self.timezone_combo.setToolTip(
            translate(
                "MainWindow",
                "Choose from the list or type any time zone in the form Continent/City, "
                "for example Asia/Kolkata or America/Mexico_City.",
            )
        )
        form.addRow(translate("MainWindow", "Time zone:"), self.timezone_combo)
        # Offline Windows only: which edition of install.wim/esd to apply.
        self.edition_edit = QLineEdit()
        self.edition_edit.setPlaceholderText(
            translate("MainWindow", "Pro, if there is one (otherwise the first)")
        )
        self.edition_edit.setToolTip(
            translate(
                "MainWindow",
                "The name, or part of the name, of the edition to install: Pro, Home, "
                "Education… The log lists the ISO's editions if the name is not there.",
            )
        )
        form.addRow(translate("MainWindow", "Windows edition:"), self.edition_edit)
        self.user_form = form
        form.setRowVisible(self.edition_edit, False)
        self.user_box.setVisible(False)
        return self.user_box

    def _build_advanced_box(self) -> QGroupBox:
        self.advanced_box = QGroupBox(translate("MainWindow", "Advanced options"))
        self.advanced_box.setCheckable(True)
        self.advanced_box.setChecked(False)
        form = QFormLayout(self.advanced_box)
        self.memory_spin = QSpinBox()
        self.memory_spin.setRange(vm.MIN_MEMORY_MB, vm.MAX_MEMORY_MB)
        self.memory_spin.setSingleStep(1024)
        self.memory_spin.setValue(4096)
        # A unit symbol, written the same in the languages the program ships.
        self.memory_spin.setSuffix(" MB")
        form.addRow(translate("MainWindow", "Virtual machine memory:"), self.memory_spin)
        self.cpu_spin = QSpinBox()
        self.cpu_spin.setRange(vm.MIN_CPUS, vm.MAX_CPUS)
        self.cpu_spin.setValue(2)
        form.addRow(translate("MainWindow", "Virtual processors:"), self.cpu_spin)
        self.secure_boot_check = QCheckBox(
            translate("MainWindow", "Secure Boot (required by Windows 11)")
        )
        self.secure_boot_check.setChecked(False)
        self.secure_boot_check.setToolTip(
            translate(
                "MainWindow",
                "Use UEFI firmware with Secure Boot. Together with TPM 2.0 it is needed "
                "to install Windows 11 without the registry workaround. If the firmware "
                "is not installed, the installation stops at once with instructions.",
            )
        )
        form.addRow(self.secure_boot_check)
        self.verbose_check = QCheckBox(
            translate("MainWindow", "Show the full QEMU output in the log")
        )
        self.verbose_check.setChecked(True)
        form.addRow(self.verbose_check)
        return self.advanced_box

    def _build_progress(self) -> QProgressBar:
        self.progress = QProgressBar()
        self.progress.setValue(0)
        return self.progress

    def _build_log(self) -> QPlainTextEdit:
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        return self.log

    def _build_action_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.requirements_btn = QPushButton(translate("MainWindow", "Check requirements"))
        self.requirements_btn.clicked.connect(self._show_requirements)
        row.addWidget(self.requirements_btn)
        self.save_log_btn = QPushButton(translate("MainWindow", "Save log…"))
        self.save_log_btn.setToolTip(
            translate("MainWindow", "Saves the log to a file to attach to a bug report.")
        )
        self.save_log_btn.clicked.connect(self._save_log)
        row.addWidget(self.save_log_btn)
        row.addStretch(1)
        self.cancel_btn = QPushButton(translate("MainWindow", "Cancel"))
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel)
        row.addWidget(self.cancel_btn)
        self.start_btn = QPushButton(translate("MainWindow", "Start installation"))
        self.start_btn.clicked.connect(self._start)
        row.addWidget(self.start_btn)
        return row

    # ------------------------------------------------------------------
    # State helpers
    # ------------------------------------------------------------------
    @property
    def running(self) -> bool:
        """True while an installation is in progress."""
        return self._worker is not None and self._worker.isRunning()

    def selected_disk(self) -> disks.Disk | None:
        """Return the drive selected in the combo box, if any."""
        data = self.disk_combo.currentData()
        return data if isinstance(data, disks.Disk) else None

    def build_request(self) -> InstallRequest:
        """Build an :class:`InstallRequest` from the current form values.

        Raises :class:`BackendError` with a user-facing message when the form
        is incomplete.
        """
        iso = self.iso_edit.text().strip()
        if not iso:
            raise BackendError(translate("MainWindow", "Select an ISO file first."))
        disk = self.selected_disk()
        if disk is None:
            raise BackendError(translate("MainWindow", "Select the target USB drive."))
        mode = InstallMode(self.mode_combo.currentData())
        if not registry.is_available(mode):
            # The registry owns the message, so it names the mode and the
            # version that will bring it.
            registry.backend_for(mode)
        problem = registry.host_problem(mode)
        if problem:
            raise BackendError(problem)
        if not os.path.isfile(iso):
            raise BackendError(
                translate("MainWindow", "ISO file not found: {path}").format(path=iso)
            )
        # Both checks run before the confirmation dialog, while nothing has
        # been touched: afterwards the drive would already be gone.
        if mode is InstallMode.IMAGE:
            # Written as it is: the drive needs the image's own size, no more.
            image_writer.check_fits(iso, disk)
        else:
            disks.check_capacity(os.path.getsize(iso), disk, mode)
        disks.check_not_source(iso, disk)
        return InstallRequest(
            iso_path=iso,
            disk_device=disk.device,
            mode=mode,
            memory_mb=self.memory_spin.value(),
            cpus=self.cpu_spin.value(),
            secure_boot=self.secure_boot_check.isChecked(),
            user=self.build_user_settings(mode),
            expected_disk=disk.identity(),
            windows_edition=(
                self.edition_edit.text().strip()
                if mode is InstallMode.WINDOWS_OFFLINE
                else ""
            ),
        )

    @staticmethod
    def _start_from(combo: QComboBox, value: str) -> None:
        """Select this machine's own setting, adding it when the list lacks it.

        An empty ``value`` (it could not be told) leaves the first entry.
        """
        if not value:
            return
        if combo.findText(value) < 0:
            combo.insertItem(0, value)
        combo.setCurrentText(value)

    def build_user_settings(self, mode: InstallMode) -> UserSettings:
        """Collect the account settings the offline modes need.

        VM mode returns the defaults untouched: its installer asks these
        questions itself and ignores whatever is in this form.
        """
        if mode in (InstallMode.VM, InstallMode.IMAGE):
            return UserSettings()
        username = self.username_edit.text().strip()
        if not username:
            raise BackendError(
                translate(
                    "MainWindow",
                    "Offline mode creates the account for you: enter the user name.",
                )
            )
        if not self.password_edit.text():
            # useradd without a password leaves the account locked, so the
            # drive would boot to a login nobody can get through.
            raise BackendError(
                translate(
                    "MainWindow",
                    "Enter a password: without one, the account would be created locked "
                    "and you could not log in to the installed system.",
                )
            )
        return UserSettings(
            full_name=self.full_name_edit.text().strip(),
            username=username,
            password=self.password_edit.text(),
            hostname=self.hostname_edit.text().strip(),
            locale=self.locale_combo.currentText().strip() or UserSettings().locale,
            timezone=self.timezone_combo.currentText().strip() or UserSettings().timezone,
        )

    # ------------------------------------------------------------------
    # Slots
    # ------------------------------------------------------------------
    def _on_mode_changed(self) -> None:
        """Show only the settings the selected mode actually uses."""
        mode = InstallMode(self.mode_combo.currentData())
        # The image mode writes a finished system: nothing to ask, nothing to tune.
        self.user_box.setVisible(mode in (InstallMode.LINUX_OFFLINE, InstallMode.WINDOWS_OFFLINE))
        self.user_form.setRowVisible(self.edition_edit, mode is InstallMode.WINDOWS_OFFLINE)
        self.advanced_box.setVisible(mode is InstallMode.VM)
        if not registry.is_available(mode):
            try:
                registry.backend_for(mode)
            except BackendError as exc:
                self._log(str(exc))
        self._log_iso_note()

    def _log_iso_note(self) -> None:
        """Say what VM mode cannot promise about the chosen ISO, before anything starts.

        A Linux system installed in the virtual machine is set up for its
        hardware (#55), and the place to learn that is here, while another
        mode can still be chosen, not after the drive was erased.
        """
        if InstallMode(self.mode_combo.currentData()) is not InstallMode.VM:
            return
        iso = self.iso_edit.text().strip()
        if not iso or iso == self._noted_iso or not os.path.isfile(iso):
            return
        note = vm.linux_portability_note(iso)
        if note:
            self._noted_iso = iso
            self._log(note)

    def _on_show_password(self, shown: bool) -> None:
        self.password_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password
        )

    def _choose_iso(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            translate("MainWindow", "Select ISO"),
            "",
            ";;".join(
                (
                    _file_filter(translate("MainWindow", "ISO images"), "*.iso"),
                    _file_filter(
                        translate("MainWindow", "Disk images (ChromeOS Flex, FydeOS…)"),
                        " ".join(image_writer.FILE_PATTERNS),
                    ),
                    _file_filter(translate("MainWindow", "All files"), "*"),
                )
            ),
            self._preferred_filter(),
        )
        if path:
            self.iso_edit.setText(path)
            self._log(translate("MainWindow", "Selected ISO: {path}").format(path=path))
            self._log_iso_note()

    def _preferred_filter(self) -> str:
        """The file dialog opens on the kind of file the chosen mode takes."""
        if InstallMode(self.mode_combo.currentData()) is InstallMode.IMAGE:
            return _file_filter(
                translate("MainWindow", "Disk images (ChromeOS Flex, FydeOS…)"),
                " ".join(image_writer.FILE_PATTERNS),
            )
        return _file_filter(translate("MainWindow", "ISO images"), "*.iso")

    def _refresh_disks(self) -> None:
        self.disk_combo.clear()
        found = disks.list_removable_disks()
        if not found:
            self.disk_combo.addItem(translate("MainWindow", "No USB drive found"), None)
            self._log(
                translate(
                    "MainWindow", 'No USB drive found. Plug in the drive and press "Refresh".'
                )
            )
            return
        for d in found:
            # Device, model and size: no words to translate.
            size = format_decimal(d.size_gb, 1)
            self.disk_combo.addItem(f"{d.device}  —  {d.model}  ({size} GB)", d)
        # One drive is a sentence of its own: "Rilevati 1 dischi" is not Italian.
        if len(found) == 1:
            self._log(translate("MainWindow", "1 USB drive found."))
        else:
            self._log(
                translate("MainWindow", "USB drives found: {count}.").format(count=len(found))
            )

    def _show_requirements(self) -> None:
        mode = InstallMode(self.mode_combo.currentData())
        requirements = registry.check_requirements(mode)
        if not requirements:
            self._log(
                translate("MainWindow", 'No requirements to check for "{mode}".').format(
                    mode=self.mode_combo.currentText()
                )
            )
            QMessageBox.information(
                self,
                translate("MainWindow", "Requirements"),
                translate("MainWindow", "This mode is not available yet."),
            )
            return
        # A mark, then the name and the detail the backend already translated.
        lines = [f"{'✔' if r.found else '✘'}  {r.name}: {r.detail}" for r in requirements]
        self._log(
            translate("MainWindow", 'Requirements for the "{mode}" mode:').format(
                mode=self.mode_combo.currentText()
            )
        )
        for line in lines:
            self._log(f"  {line}")
        QMessageBox.information(self, translate("MainWindow", "Requirements"), "\n".join(lines))

    def log_report(self) -> str:
        """The log with the header a bug report needs (see ``core/report.py``)."""
        mode = InstallMode(self.mode_combo.currentData())
        disk = self.selected_disk()
        context = report.ReportContext(
            version=__version__,
            mode=self.mode_combo.currentText(),
            requirements=tuple(registry.check_requirements(mode)),
            iso_path=self.iso_edit.text().strip(),
            # Device, model and size: no words to translate.
            device=(
                f"{disk.device} ({disk.model}, {format_decimal(disk.size_gb, 1)} GB)"
                if disk
                else ""
            ),
            qemu=report.qemu_version(vm.qemu_binary()),
        )
        return report.build_report(self.log.toPlainText(), context)

    def _save_log(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            translate("MainWindow", "Save log"),
            os.path.join(os.path.expanduser("~"), report.default_log_name()),
            ";;".join(
                (
                    _file_filter(translate("MainWindow", "Log"), "*.log"),
                    _file_filter(translate("MainWindow", "All files"), "*"),
                )
            ),
        )
        if not path:
            return
        try:
            report.save_report(path, self.log_report())
        except OSError as exc:
            QMessageBox.warning(
                self,
                translate("MainWindow", "Log not saved"),
                translate("MainWindow", "Could not save {path}: {error}").format(
                    path=path, error=exc
                ),
            )
            return
        self._log(translate("MainWindow", "Log saved to {path}.").format(path=path))

    def _confirm_erase(self, disk: disks.Disk) -> bool:
        """Ask the user to type a word before the drive is erased.

        The word asked for and the word the answer is compared with are the
        same string, :func:`confirm_word`, so the check works in every
        language; capitals do not matter.
        """
        word = confirm_word()
        text, ok = QInputDialogCompat.get_text(
            self,
            translate("MainWindow", "Confirm erase"),
            translate(
                "MainWindow",
                "The drive {device} ({model}, {size} GB) will be completely erased "
                "and all its data will be lost.\n\n"
                "Type {word} to continue:",
            ).format(
                device=disk.device,
                model=disk.model,
                size=format_decimal(disk.size_gb, 1),
                word=word,
            ),
        )
        return ok and text.strip().upper() == word.strip().upper()

    def _start(self) -> None:
        if self.running:
            return
        try:
            request = self.build_request()
        except BackendError as exc:
            QMessageBox.warning(self, translate("MainWindow", "Missing information"), str(exc))
            return
        disk = self.selected_disk()
        if disk is None or not self._confirm_erase(disk):
            self._log(translate("MainWindow", "Installation cancelled before it started."))
            return

        self._set_running(True)
        self.progress.setValue(0)
        self._worker = InstallWorker(request)
        self._worker.progress_changed.connect(self.progress.setValue)
        self._worker.message.connect(self._on_message)
        self._worker.finished_ok.connect(self._on_success)
        self._worker.failed.connect(self._on_failure)
        self._worker.finished.connect(lambda: self._set_running(False))
        self._worker.start()

    def _cancel(self) -> None:
        if not self.running or self._worker is None:
            return
        answer = QMessageBox.question(
            self,
            translate("MainWindow", "Cancel?"),
            translate(
                "MainWindow",
                "Do you really want to stop the installation? "
                "The drive will be left unable to boot.",
            ),
        )
        if answer is QMessageBox.StandardButton.Yes:
            self._log(translate("MainWindow", "Cancellation requested…"))
            self._worker.cancel()

    def _on_message(self, text: str) -> None:
        # The prefix the VM backend puts on QEMU's own output: never translated.
        if text.startswith("QEMU: ") and not self.verbose_check.isChecked():
            return
        self._log(text)

    def _on_success(self, text: str) -> None:
        self.progress.setValue(100)
        self._log(text)
        QMessageBox.information(self, translate("MainWindow", "Completed"), text)

    def _on_failure(self, text: str) -> None:
        self._log(translate("MainWindow", "ERROR: {error}").format(error=text))
        QMessageBox.critical(self, translate("MainWindow", "Installation failed"), text)

    # ------------------------------------------------------------------
    def _set_running(self, running: bool) -> None:
        self.start_btn.setEnabled(not running)
        self.cancel_btn.setEnabled(running)
        self.iso_btn.setEnabled(not running)
        self.iso_edit.setEnabled(not running)
        self.disk_combo.setEnabled(not running)
        self.refresh_btn.setEnabled(not running)
        self.mode_combo.setEnabled(not running)
        self.advanced_box.setEnabled(not running)
        self.user_box.setEnabled(not running)

    def _log(self, text: str) -> None:
        self.log.appendPlainText(text)

    # ------------------------------------------------------------------
    def closeEvent(self, event: QCloseEvent) -> None:  # Qt naming, not ours
        """Refuse to close while a drive is being written to."""
        if not self.running:
            event.accept()
            return
        answer = QMessageBox.question(
            self,
            translate("MainWindow", "Installation in progress"),
            translate(
                "MainWindow",
                "An installation is still in progress. Closing now can leave "
                "the drive unusable.\n\nDo you want to stop it and quit?",
            ),
        )
        if answer is QMessageBox.StandardButton.Yes and self._worker is not None:
            self._worker.cancel()
            self._worker.wait(15000)
            event.accept()
        else:
            event.ignore()


class QInputDialogCompat:
    """Thin wrapper around ``QInputDialog`` so tests can replace it."""

    @staticmethod
    def get_text(parent: QWidget, title: str, label: str) -> tuple[str, bool]:
        from PySide6.QtWidgets import QInputDialog

        return QInputDialog.getText(parent, title, label)


def application_icon() -> QIcon:
    """The program's icon, read from the package so every build carries it."""
    pixmap = QPixmap()
    pixmap.loadFromData(resources.read_bytes(resources.ICON_PNG), "PNG")
    return QIcon(pixmap)


def configure_application(app: QApplication) -> None:
    """Name, version, icon and desktop-entry id shared by every window.

    The desktop-entry id lets Wayland compositors and Linux docks match the
    window to the installed launcher and its icon.
    """
    # The program's name, the same in every language; Qt also uses it in paths.
    app.setApplicationName("Install OS in USB")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName(resources.APP_ID)
    app.setWindowIcon(application_icon())


def install_qt_translations(app: QApplication, language: str | None = None) -> bool:
    """Put Qt's own texts (Yes, No, Cancel, OK...) in the interface language.

    The program's messages come from its own catalog; the standard buttons
    of message boxes and dialogs are Qt's, translated by the ``qtbase``
    catalog that ships with Qt.  English needs none.  A missing catalog is
    not an error: those few buttons then stay in English.  Returns whether a
    catalog was loaded.
    """
    language = i18n.current_language() if language is None else language
    if language == i18n.SOURCE_LANGUAGE:
        return False
    translator = QTranslator(app)
    name = f"qtbase_{language}"
    if not any(translator.load(name, folder) for folder in _qt_translation_folders()):
        return False
    app.installTranslator(translator)
    return True


def _qt_translation_folders() -> list[str]:
    """Where Qt's own catalogs may be: Qt's answer first, then next to PySide6.

    The PySide6 wheel keeps them in ``PySide6/Qt/translations`` on Linux and
    ``PySide6/translations`` on Windows, and a frozen build may not tell Qt
    where it put them; the extra places cost a failed lookup at most.
    """
    import PySide6

    package = Path(PySide6.__file__).resolve().parent
    return [
        QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath),
        str(package / "translations"),
        str(package / "Qt" / "translations"),
    ]


def run(argv: list[str]) -> int:
    app = QApplication(argv)
    configure_application(app)
    install_qt_translations(app)
    win = MainWindow()
    win.show()
    return app.exec()
