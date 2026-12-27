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
from PySide6.QtGui import QCloseEvent, QColor, QIcon, QPalette, QPixmap, QResizeEvent
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from install_os_in_usb import __version__, resources
from install_os_in_usb.backends import image_writer, preflight, registry, vm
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
from install_os_in_usb.gui import desktop
from install_os_in_usb.gui.desktop import DriveArt, dark_palette, label, theme
from install_os_in_usb.gui.worker import InstallResult, InstallWorker

_VISIBLE_SERIAL_DIGITS = 4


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
        self._worker: InstallWorker | None = None
        self._noted_iso = ""
        self._busy = False
        self._launch = False
        self._dark = dark_palette(self.palette())
        self._high_contrast = desktop.high_contrast()
        self._build_desktop()
        self._apply_theme()
        self._follow_contrast_changes()
        self._refresh_disks()
        hint = privileges.privilege_hint()
        if hint:
            self._log(hint)
        self.resize(1120, 780)

    def _build_desktop(self) -> None:
        self.scroll = QScrollArea()
        self.scroll.setObjectName("workspace")
        self.scroll.setWidgetResizable(True)
        self.setCentralWidget(self.scroll)
        self.canvas = QWidget()
        self.canvas.setObjectName("canvas")
        self.scroll.setWidget(self.canvas)
        outer = QVBoxLayout(self.canvas)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_header())
        content = QWidget()
        content.setMaximumWidth(1240)
        body = QVBoxLayout(content)
        body.setContentsMargins(24, 18, 24, 15)
        body.setSpacing(12)
        outer.addWidget(content)
        outer.addStretch()
        self.intro = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.heading = label(translate("MainWindow", "Prepare USB drive"), "heading")
        self.intro.addWidget(self.heading, 1)
        self.check_btn = QPushButton(translate("MainWindow", "Check before writing"))
        self.check_btn.setToolTip(
            translate(
                "MainWindow",
                "Checks the requirements, the image, the method and the space. "
                "Nothing is written to the drive.",
            )
        )
        self.check_btn.clicked.connect(self._run_checks)
        self.intro.addWidget(self.check_btn)
        body.addLayout(self.intro)
        self.beta_banner = label(
            translate(
                "MainWindow",
                "⚠  BETA VERSION {version} · Only use a drive you can afford to lose. "
                "Always keep a backup.",
            ).format(version=__version__),
            "beta",
        )
        body.addWidget(self.beta_banner)
        self.columns = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.columns.setSpacing(18)
        self.form_card = self._build_form()
        self.launch_card = self._build_launch()
        self.launch_card.hide()
        self.columns.addWidget(self.form_card, 3)
        self.columns.addWidget(self.launch_card, 3)
        self.columns.addWidget(self._build_summary(), 2)
        body.addLayout(self.columns)
        self.log_area = QWidget()
        logs = QVBoxLayout(self.log_area)
        logs.setContentsMargins(0, 0, 0, 0)
        logs.addLayout(self._build_action_row())
        logs.addWidget(self._build_log())
        self.log.hide()
        self.log_btn.toggled.connect(self.log.setVisible)
        body.addWidget(self.log_area)
        self.iso_edit.textChanged.connect(self._update_summary)
        self.disk_combo.currentIndexChanged.connect(self._update_summary)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self._clear_on_change()
        self._adapt_layout()

    def _clear_on_change(self) -> None:
        """A result or a check outcome is only true for the choices it was made for."""
        for changed in (
            self.iso_edit.textChanged,
            self.disk_combo.currentIndexChanged,
            self.mode_combo.currentIndexChanged,
        ):
            changed.connect(self._clear_result)
            changed.connect(self._clear_checks)

    def _build_header(self) -> QFrame:
        header = QFrame()
        header.setObjectName("header")
        self.header_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, header)
        self.header_layout.setContentsMargins(24, 12, 24, 12)
        self.header_layout.setSpacing(8)
        logo = label()
        logo.setPixmap(application_icon().pixmap(36, 36))
        brand = QHBoxLayout()
        brand.addWidget(logo)
        brand.addWidget(label("Install OS in USB", "brand", wrap=False))
        brand.addStretch()
        self.header_layout.addLayout(brand, 1)
        nav = QHBoxLayout()
        self.prepare_btn = QPushButton(translate("MainWindow", "Prepare drive"))
        self.launch_btn = QPushButton(translate("MainWindow", "Start system"))
        for button in (self.prepare_btn, self.launch_btn):
            button.setObjectName("nav")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            nav.addWidget(button)
        self.prepare_btn.setChecked(True)
        self.launch_btn.toggled.connect(self._show_launch)
        self.header_layout.addLayout(nav)
        actions = QHBoxLayout()
        actions.addStretch()
        self.theme_btn = QPushButton()
        self.theme_btn.clicked.connect(self._toggle_theme)
        actions.addWidget(self.theme_btn)
        self.header_layout.addLayout(actions, 1)
        return header

    def _adapt_layout(self) -> None:
        # Stack the columns before a large font or small display clips the controls.
        compact = self.width() < max(860, self.fontMetrics().averageCharWidth() * 105)
        tiny = self.width() < max(610, self.fontMetrics().averageCharWidth() * 78)
        row = QBoxLayout.Direction.LeftToRight
        column = QBoxLayout.Direction.TopToBottom
        self.columns.setDirection(column if compact else row)
        self.header_layout.setDirection(column if tiny else row)
        for index in (0, 2):
            self.header_layout.setStretch(index, 0 if tiny else 1)
        self.intro.setDirection(column if tiny else row)
        for layout in (self.log_actions, self.source_row, self.drive_row):
            layout.setDirection(column if tiny else row)

    def resizeEvent(self, event: QResizeEvent) -> None:
        self._adapt_layout()
        super().resizeEvent(event)

    def _toggle_theme(self) -> None:
        self._dark = not self._dark
        self._apply_theme()

    def _follow_contrast_changes(self) -> None:
        """Switch to or from the system's colours when high contrast is turned on or off."""
        hints = QApplication.styleHints()
        accessibility = getattr(hints, "accessibility", None)
        if accessibility is not None:
            accessibility().contrastPreferenceChanged.connect(self._contrast_changed)

    def _contrast_changed(self, *_args: object) -> None:
        self._high_contrast = desktop.high_contrast()
        self._apply_theme()

    def _apply_theme(self) -> None:
        if self._high_contrast:
            # The system's high-contrast colours win over the program's (#88):
            # its palette, untouched, and a style sheet with sizes only.  The
            # theme button would bring the program's colours back, so it goes;
            # so does the illustration, drawn in colours of its own.
            self.theme_btn.hide()
            self.drive_art.hide()
            self.setPalette(QApplication.palette())
            self.setStyleSheet(desktop.layout_sheet())
            return
        self.theme_btn.show()
        self.drive_art.show()
        self.theme_btn.setText(
            translate("MainWindow", "Light theme")
            if self._dark
            else translate("MainWindow", "Dark theme")
        )
        c = desktop.colours(self._dark)
        palette = QApplication.palette()
        for role, colour in (
            (QPalette.ColorRole.Window, c["paper"]),
            (QPalette.ColorRole.Base, c["paper"]),
            (QPalette.ColorRole.Button, c["soft"]),
            (QPalette.ColorRole.Text, c["ink"]),
            (QPalette.ColorRole.WindowText, c["ink"]),
            (QPalette.ColorRole.ButtonText, c["ink"]),
            (QPalette.ColorRole.PlaceholderText, c["muted"]),
        ):
            palette.setColor(role, QColor(colour))
        self.setPalette(palette)
        self.drive_art.dark = self._dark
        self.drive_art.update()
        self.setStyleSheet(theme(self._dark))

    @staticmethod
    def _card() -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName("card")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        return frame, layout

    @staticmethod
    def _rule() -> QFrame:
        line = QFrame()
        line.setObjectName("rule")
        line.setFixedHeight(1)
        return line

    @staticmethod
    def _step(number: int, title: str, target: QWidget) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(label(str(number), "number", wrap=False))
        heading = label(title, "title")
        heading.setBuddy(target)
        target.setAccessibleName(title)
        row.addWidget(heading, 1)
        return row

    def _build_form(self) -> QFrame:
        card, form = self._card()
        self.source_row = self._build_iso_row()
        form.addLayout(self._step(1, translate("MainWindow", "System image"), self.iso_edit))
        form.addLayout(self.source_row)
        form.addWidget(self._rule())
        self.drive_row = self._build_disk_row()
        disk_title = self._step(2, translate("MainWindow", "Target drive"), self.disk_combo)
        self.count_label = label("", "muted", wrap=False)
        disk_title.addWidget(self.count_label)
        form.addLayout(disk_title)
        form.addLayout(self.drive_row)
        self.warning = label("", "notice")
        form.addWidget(self.warning)
        form.addWidget(self._rule())
        method = self._build_mode_row()
        form.addLayout(
            self._step(3, translate("MainWindow", "Installation method"), self.mode_combo)
        )
        form.addLayout(method)
        self.mode_hint = label("", "muted")
        form.addWidget(self.mode_hint)
        form.addWidget(self._build_user_box())
        form.addWidget(self._build_advanced_box())
        form.addStretch()
        return card

    def _build_launch(self) -> QFrame:
        card, body = self._card()
        body.addWidget(label(translate("MainWindow", "Boot from USB"), "model"))
        body.addWidget(
            label(
                translate(
                    "MainWindow",
                    "On a compatible PC, save your work, restart and choose the prepared USB "
                    "drive in the boot menu. Changes are written directly to the drive.",
                )
            )
        )
        body.addWidget(self._rule())
        body.addWidget(label(translate("MainWindow", "Internal disk"), "model"))
        body.addWidget(
            label(
                translate(
                    "MainWindow",
                    "A SATA or M.2 SSD prepared through a USB adapter can be fitted in the "
                    "PC's SATA or M.2 slot: the UEFI firmware then starts it like any "
                    "internal disk.",
                )
            )
        )
        body.addWidget(self._rule())
        body.addWidget(label(translate("MainWindow", "Run in a window"), "model"))
        body.addWidget(
            label(
                translate(
                    "MainWindow",
                    "In development. Opening the installed system and choosing Save or Discard "
                    "is not available in this build.",
                ),
                "notice",
            )
        )
        body.addWidget(
            label(
                translate(
                    "MainWindow",
                    "The virtual machine option under Prepare drive runs an installer. "
                    "Using it to open an existing system could erase the drive.",
                ),
                "muted",
            )
        )
        body.addStretch()
        return card

    def _show_launch(self, show: bool) -> None:
        self._launch = show
        self.heading.setText(
            translate("MainWindow", "Start your system")
            if show
            else translate("MainWindow", "Prepare USB drive")
        )
        self.launch_card.setVisible(show)
        for widget in (
            self.form_card,
            self.log_area,
            self.check_btn,
            self.review_box,
            self.status_badge,
        ):
            widget.setVisible(not show)
        self.boot_hint.setVisible(show)
        if not show:
            self._update_summary()
        self.summary_title.setText(
            translate("MainWindow", "Portable system")
            if show
            else translate("MainWindow", "Summary")
        )
        self.scroll.verticalScrollBar().setValue(0)

    def _build_summary(self) -> QFrame:
        card, layout = self._card()
        title = QHBoxLayout()
        self.summary_title = label(translate("MainWindow", "Summary"), "title")
        title.addWidget(self.summary_title, 1)
        self.status_badge = label("", "selected")
        title.addWidget(self.status_badge)
        layout.addLayout(title)
        self.drive_art = DriveArt()
        layout.addWidget(self.drive_art)
        self.boot_hint = label(
            translate(
                "MainWindow",
                "This page only explains startup options. It does not open or modify a drive.",
            ),
            "muted",
        )
        self.boot_hint.hide()
        layout.addWidget(self.boot_hint)
        self.review_box = QWidget()
        summary = QVBoxLayout(self.review_box)
        summary.setContentsMargins(0, 0, 0, 0)
        summary.setSpacing(9)
        self.drive_model = label("", "model")
        self.drive_detail = label("", "muted")
        summary.addWidget(self.drive_model)
        summary.addWidget(self.drive_detail)
        self.capacity = self._build_progress()
        self.capacity.setAccessibleName(translate("MainWindow", "Required drive capacity"))
        summary.addWidget(self.capacity)
        self.space = label("", "muted")
        summary.addWidget(self.space)
        summary.addWidget(self._rule())
        self.source_name = label()
        self.source_name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.source_name.setMinimumWidth(1)
        self.source_name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.method_name = label()
        self.boot_name = label()
        for name, value in (
            (translate("MainWindow", "Image"), self.source_name),
            (translate("MainWindow", "Method"), self.method_name),
            # How the prepared drive starts later, not how it is prepared.
            (translate("MainWindow", "Startup"), self.boot_name),
        ):
            row = QHBoxLayout()
            row.addWidget(label(name, "muted", wrap=False))
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(value, 1)
            summary.addLayout(row)
        summary.addWidget(self._build_checks())
        self._build_install_actions(summary)
        layout.addWidget(self.review_box)
        layout.addStretch()
        return card

    def _build_checks(self) -> QFrame:
        """The outcome of "Check before writing": one line per topic, hidden until asked."""
        self.check_panel = QFrame()
        self.check_panel.setObjectName("result")
        self.check_panel.setAccessibleName(translate("MainWindow", "Checks before writing"))
        panel = QVBoxLayout(self.check_panel)
        panel.setContentsMargins(12, 12, 12, 12)
        panel.setSpacing(6)
        panel.addWidget(label(translate("MainWindow", "Checks before writing"), "title"))
        self.check_lines: dict[preflight.Topic, QLabel] = {}
        for topic in preflight.Topic:
            line = label()
            line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            # A long path or message must wrap without widening the scroll area.
            line.setMinimumWidth(1)
            line.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            self.check_lines[topic] = line
            panel.addWidget(line)
        self.check_note = label("", "muted")
        panel.addWidget(self.check_note)
        self.check_panel.hide()
        return self.check_panel

    def _build_install_actions(self, summary: QVBoxLayout) -> None:
        self.stage = label("", "title")
        self.progress = self._build_progress()
        self.progress.setAccessibleName(translate("MainWindow", "Installation progress"))
        self.stage.hide()
        self.progress.hide()
        summary.addWidget(self.stage)
        summary.addWidget(self.progress)
        self.result_panel = QFrame()
        self.result_panel.setObjectName("result")
        result = QVBoxLayout(self.result_panel)
        result.setContentsMargins(12, 12, 12, 12)
        self.result_title = label("", "title")
        self.result_detail = label()
        self.result_note = label("", "muted")
        for widget in (self.result_title, self.result_detail, self.result_note):
            result.addWidget(widget)
        self.result_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        # A long digest must wrap without widening the whole scroll area.
        self.result_detail.setMinimumWidth(1)
        self.result_detail.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._clear_result()
        summary.addWidget(self.result_panel)
        self.start_btn = QPushButton(translate("MainWindow", "Review and confirm"))
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self._start)
        self.cancel_btn = QPushButton(translate("MainWindow", "Cancel"))
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.hide()
        self.cancel_btn.clicked.connect(self._cancel)
        self.caption = label("", "muted")
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        summary.addSpacing(4)
        summary.addWidget(self.start_btn)
        summary.addWidget(self.cancel_btn)
        summary.addWidget(self.caption)

    def _build_iso_row(self) -> QBoxLayout:
        row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.iso_edit = QLineEdit()
        self.iso_edit.setPlaceholderText(translate("MainWindow", "Select an .iso file"))
        row.addWidget(self.iso_edit, 1)
        self.iso_btn = QPushButton(translate("MainWindow", "Browse…"))
        self.iso_btn.clicked.connect(self._choose_iso)
        row.addWidget(self.iso_btn)
        return row

    def _build_disk_row(self) -> QBoxLayout:
        row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.disk_combo = QComboBox()
        self.disk_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        row.addWidget(self.disk_combo, 1)
        self.refresh_btn = QPushButton(translate("MainWindow", "Refresh"))
        self.refresh_btn.clicked.connect(self._refresh_disks)
        row.addWidget(self.refresh_btn)
        return row

    def _build_mode_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.mode_combo = QComboBox()
        self.mode_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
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
            translate("MainWindow", "Disk image as it is (.bin, .img: ChromeOS Flex, FydeOS…)"),
            InstallMode.IMAGE.value,
        )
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
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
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
        self.locale_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.locale_combo.setEditable(True)
        self.locale_combo.addItems(OFFERED_LOCALES)
        self._start_from(self.locale_combo, hostsettings.locale_name())
        form.addRow(translate("MainWindow", "System language:"), self.locale_combo)
        self.timezone_combo = QComboBox()
        self.timezone_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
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
        self.advanced_fields = QWidget()
        QVBoxLayout(self.advanced_box).addWidget(self.advanced_fields)
        self.advanced_fields.hide()
        self.advanced_box.toggled.connect(self.advanced_fields.setVisible)
        form = QFormLayout(self.advanced_fields)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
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

    @staticmethod
    def _build_progress() -> QProgressBar:
        bar = QProgressBar()
        bar.setTextVisible(False)
        bar.setFixedHeight(8)
        bar.setValue(0)
        return bar

    def _build_log(self) -> QPlainTextEdit:
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setAccessibleName(translate("MainWindow", "Activity log"))
        self.log.setMinimumHeight(155)
        return self.log

    def _build_action_row(self) -> QBoxLayout:
        self.log_actions = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.log_btn = QPushButton(translate("MainWindow", "Activity log"))
        self.log_btn.setCheckable(True)
        self.log_btn.setObjectName("nav")
        self.log_actions.addWidget(self.log_btn)
        self.log_actions.addStretch()
        self.save_log_btn = QPushButton(translate("MainWindow", "Save log…"))
        self.save_log_btn.setToolTip(
            translate("MainWindow", "Saves the log to a file to attach to a bug report.")
        )
        self.save_log_btn.clicked.connect(self._save_log)
        self.log_actions.addWidget(self.save_log_btn)
        return self.log_actions

    def _update_summary(self) -> None:
        """Show cheap estimates here. Full backend validation still runs before review."""
        mode = InstallMode(self.mode_combo.currentData())
        disk = self.selected_disk()
        path = self.iso_edit.text().strip()
        self.iso_edit.setToolTip(path)
        self.iso_edit.setPlaceholderText(
            translate("MainWindow", "Choose a disk image")
            if mode is InstallMode.IMAGE
            else translate("MainWindow", "Select an .iso file")
        )
        self.mode_combo.setToolTip(self.mode_combo.currentText())
        self.source_name.setText(Path(path).name if path else "—")
        self.source_name.setToolTip(path)
        self.method_name.setText(
            {
                InstallMode.VM: "QEMU",
                InstallMode.LINUX_OFFLINE: "Debian / Ubuntu",
                InstallMode.WINDOWS_OFFLINE: "Windows",
                InstallMode.IMAGE: translate("MainWindow", "Disk image"),
            }[mode]
        )
        self.boot_name.setText(self._startup(mode))
        problem = registry.host_problem(mode)
        self.mode_hint.setText(problem or self._mode_help(mode))
        self._show_drive(disk)
        self.start_btn.setEnabled(False)
        self.capacity.setValue(0)
        self.space.setText(translate("MainWindow", "Choose an image to estimate space."))
        try:
            size = os.path.getsize(path) if path and os.path.isfile(path) else None
        except (OSError, ValueError):
            size = None
        if size is None:
            self.caption.setText(
                translate("MainWindow", "File not found.")
                if path
                else translate("MainWindow", "Choose a system image.")
            )
            return
        if not self._show_space(path, size, mode, disk):
            self.caption.setText(translate("MainWindow", "Choose a larger drive."))
        elif not disk:
            self.caption.setText(translate("MainWindow", "Select the target USB drive."))
        elif problem:
            self.caption.setText(translate("MainWindow", "Check the installation method."))
        else:
            self.start_btn.setEnabled(not self._busy)
            self.caption.setText(translate("MainWindow", "Reviewing does not write to the drive."))

    @staticmethod
    def _startup(mode: InstallMode) -> str:
        """How the drive starts once prepared, as each engine sets it up.

        VM mode runs OVMF only and offline Debian/Ubuntu installs a removable
        UEFI GRUB; offline Windows runs ``bcdboot /f UEFI``.  A disk image
        starts however it was built.
        """
        if mode is InstallMode.IMAGE:
            return translate("MainWindow", "As built into the image")
        # Firmware and boot loader names: the same in every language.
        return {
            InstallMode.VM: "UEFI",
            InstallMode.LINUX_OFFLINE: "UEFI · GRUB",
            InstallMode.WINDOWS_OFFLINE: "UEFI · Windows Boot Manager",
        }[mode]

    @staticmethod
    def _mode_help(mode: InstallMode) -> str:
        if mode is InstallMode.VM:
            return translate("MainWindow", "Run the ISO installer in a virtual machine.")
        if mode is InstallMode.IMAGE:
            return translate(
                "MainWindow", "Write the disk image directly, including its partitions."
            )
        return translate("MainWindow", "Set up the account below before installing.")

    def _show_drive(self, disk: disks.Disk | None) -> None:
        self.warning.setVisible(disk is not None)
        self.status_badge.setVisible(bool(disk) and not self._launch)
        if not disk:
            self.drive_model.setText(translate("MainWindow", "No drive selected"))
            self.drive_detail.setText(translate("MainWindow", "Select the target USB drive."))
            return
        self.status_badge.setText(translate("MainWindow", "Selected"))
        self.drive_model.setText(disk.model or disk.device)
        size = disks.format_gb(disk.identity().size_bytes)
        suffix = self._serial_suffix(disk)
        serial = f"  ·  {suffix}" if suffix else ""
        self.drive_detail.setText(f"{size} GB  ·  {disk.device}{serial}")
        self.warning.setText(
            translate(
                "MainWindow", "⚠ All data on {model} ({device}, {size} GB) will be erased."
            ).format(model=disk.model or disk.device, device=disk.device, size=size)
        )

    @staticmethod
    def _serial_suffix(disk: disks.Disk) -> str:
        if len(disk.serial) <= _VISIBLE_SERIAL_DIGITS:
            return ""
        return f"•••• {disk.serial[-_VISIBLE_SERIAL_DIGITS:]}"

    def _show_space(self, path: str, size: int, mode: InstallMode, disk: disks.Disk | None) -> bool:
        """Never treat the size of a compressed file as its expanded size.

        A disk image packed in a .zip or .xz says how large it is unpacked
        (image_writer reads it from the archive's directory or index, without
        unpacking); only a .gz does not.  Every line is a whole message, so
        each language can word "not enough space" its own way.
        """
        image = mode is InstallMode.IMAGE
        if image:
            try:
                needed = image_writer.image_size(path)
            except BackendError:
                needed = None
            if needed is None:
                self.space.setText(
                    translate(
                        "MainWindow",
                        "The compressed file size does not tell us the space required.",
                    )
                )
                return True
        else:
            needed = disks.required_disk_bytes(size, mode)
        shown = (
            format_decimal(needed / disks.GB, 2)
            if image
            else str(disks.required_label_gb(size, mode))
        )
        available = disk.identity().size_bytes if disk else 0
        fits = available <= 0 or needed <= available
        if image:
            text = (
                translate("MainWindow", "Image size · {size} GB")
                if fits
                else translate("MainWindow", "Not enough space. Image size · {size} GB")
            )
        else:
            text = (
                translate("MainWindow", "Minimum drive size · {size} GB")
                if fits
                else translate("MainWindow", "Not enough space. Minimum drive size · {size} GB")
            )
        self.space.setText(text.format(size=shown))
        if available > 0:
            self.capacity.setValue(min(100, round(100 * needed / available)))
        if not fits:
            self.status_badge.hide()
        return fits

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
                self.edition_edit.text().strip() if mode is InstallMode.WINDOWS_OFFLINE else ""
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
        self._update_summary()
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
            self.log_btn.setChecked(True)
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
        self._list_drives(disks.list_removable_disks())

    def _list_drives(self, found: list[disks.Disk]) -> None:
        self.disk_combo.clear()
        self.disk_combo.setPlaceholderText(translate("MainWindow", "Choose a USB drive"))
        self.count_label.setText(translate("MainWindow", "{count} USB").format(count=len(found)))
        if not found:
            self.disk_combo.addItem(translate("MainWindow", "No USB drive found"), None)
            self._log(
                translate(
                    "MainWindow", 'No USB drive found. Plug in the drive and press "Refresh".'
                )
            )
        else:
            for d in found:
                size = format_decimal(d.size_gb, 1)
                self.disk_combo.addItem(f"{d.model}  ·  {size} GB  ·  {d.device}", d)
            # Never implicitly choose a drive, including after a refresh.
            self.disk_combo.setCurrentIndex(-1)
            if len(found) == 1:
                self._log(translate("MainWindow", "1 USB drive found."))
            else:
                self._log(
                    translate("MainWindow", "USB drives found: {count}.").format(count=len(found))
                )
        self._update_summary()

    def _run_checks(self) -> None:
        """Answer "can this run?" on screen, without writing anything.

        The outcome stays in the summary, next to the action it is about;
        the log gets the same lines and the full list of requirements for a
        bug report.  The backends check again before they write.
        """
        mode = InstallMode(self.mode_combo.currentData())
        checks = preflight.run(self.iso_edit.text().strip(), self.selected_disk(), mode)
        marks = {
            preflight.Status.OK: "✔",
            preflight.Status.WARNING: "⚠",
            preflight.Status.PROBLEM: "✘",
        }
        self._log(
            translate("MainWindow", 'Checks before writing, "{mode}" mode:').format(
                mode=self.mode_combo.currentText()
            )
        )
        for check in checks:
            line = translate("MainWindow", "{mark} {topic} · {status}: {detail}").format(
                mark=marks[check.status],
                topic=preflight.topic_name(check.topic),
                status=preflight.status_name(check.status),
                detail=check.detail,
            )
            widget = self.check_lines[check.topic]
            widget.setText(line)
            widget.setObjectName("" if check.status is preflight.Status.OK else "notice")
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            self._log(f"  {line}")
        for requirement in registry.check_requirements(mode):
            # A mark, then the name and the detail the backend already translated.
            mark = "✔" if requirement.found else "✘"
            self._log(f"    {mark}  {requirement.name}: {requirement.detail}")
        self.check_note.setText(
            translate(
                "MainWindow",
                "Something blocks the installation. Nothing was written to the drive.",
            )
            if preflight.blocked(checks)
            else translate("MainWindow", "Nothing was written to the drive.")
        )
        self.check_panel.show()
        self.scroll.ensureWidgetVisible(self.check_panel)

    def _clear_checks(self) -> None:
        """An outcome is only true for the choices it was made for."""
        self.check_panel.hide()
        for line in self.check_lines.values():
            line.clear()
        self.check_note.clear()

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
        # Keep the masked identifier visible on the final confirmation, too.
        prompt = translate(
            "MainWindow",
            "The drive {device} ({model}, {size} GB) will be completely erased "
            "and all its data will be lost.\n\n"
            "Type {word} to continue:",
        ).format(
            device=disk.device,
            model=disk.model,
            size=format_decimal(disk.size_gb, 1),
            word=word,
        )
        suffix = self._serial_suffix(disk)
        if suffix:
            prompt = (
                translate("MainWindow", "Drive identifier · {serial}").format(serial=suffix)
                + "\n\n"
                + prompt
            )
        text, ok = EraseDialog.get_text(self, translate("MainWindow", "Confirm erase"), prompt)
        return ok and text.strip().upper() == word.strip().upper()

    def _start(self) -> None:
        if self.running or self._launch or self._busy:
            return
        try:
            request = self.build_request()
        except (BackendError, OSError) as exc:
            QMessageBox.warning(self, translate("MainWindow", "Missing information"), str(exc))
            return
        disk = self.selected_disk()
        if disk is None or not self._confirm_erase(disk):
            self._log(translate("MainWindow", "Installation cancelled before it started."))
            return

        # A device path can have been reused while the confirmation was open.
        # Fail closed even if a previously known serial can no longer be read.
        found = disks.list_removable_disks()
        actual = disks.find_disk(disk.device, found)
        if (
            actual is None
            or actual.identity() != request.expected_disk
            or self.selected_disk() != disk
        ):
            self._list_drives(found)
            message = translate(
                "MainWindow", "Drive changed or disconnected. Choose the destination again."
            )
            self._log(message)
            QMessageBox.warning(self, translate("MainWindow", "Drive changed"), message)
            return
        self._set_running(True)
        self.progress.setValue(0)
        self._worker = InstallWorker(request)
        self._worker.progress_changed.connect(self._show_progress)
        self._worker.message.connect(self._on_message)
        self._worker.finished_ok.connect(self._on_success)
        self._worker.failed.connect(self._on_failure)
        self._worker.cancelled.connect(self._on_cancelled)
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

    def _show_progress(self, percent: int) -> None:
        self.progress.setValue(percent)
        self.stage.setText(
            translate("MainWindow", "Installation in progress · {percent}%").format(percent=percent)
        )

    def _on_message(self, text: str) -> None:
        # The prefix the VM backend puts on QEMU's own output: never translated.
        if text.startswith("QEMU: ") and not self.verbose_check.isChecked():
            return
        self._log(text)

    def _clear_result(self) -> None:
        self.result_panel.hide()
        self.result_title.clear()
        self.result_detail.clear()
        self.result_note.clear()

    def _show_result(self, title: str, result: InstallResult, note: str) -> None:
        self.result_title.setText(title)
        detail = "\n\n".join(filter(None, (result.text, *result.details)))
        self.result_detail.setText(detail)
        self.result_detail.setVisible(bool(detail))
        self.result_note.setText(note)
        self.result_panel.show()

    def _on_success(self, result: InstallResult) -> None:
        self.progress.setValue(100)
        title = (
            translate("MainWindow", "Virtual machine result")
            if self.mode_combo.currentData() == InstallMode.VM.value
            else translate("MainWindow", "Completed")
        )
        note = translate(
            "MainWindow",
            "Boot on a PC to verify startup. Before unplugging the drive, eject it from the "
            "operating system and wait for confirmation.",
        )
        self._show_result(title, result, note)
        # Keep the dialog compact. The full report remains in the summary.
        QMessageBox.information(self, title, result.text or title)

    def _on_failure(self, result: InstallResult) -> None:
        title = translate("MainWindow", "Installation failed")
        self._log(translate("MainWindow", "ERROR: {error}").format(error=result.text))
        self._show_result(
            title, result, translate("MainWindow", "Check the activity log for details.")
        )
        QMessageBox.critical(self, title, result.text)

    def _on_cancelled(self, result: InstallResult) -> None:
        title = translate("MainWindow", "Installation cancelled")
        self._show_result(
            title, result, translate("MainWindow", "Check the activity log for details.")
        )
        self._log(result.text)
        QMessageBox.information(self, title, result.text)

    # ------------------------------------------------------------------
    def _set_running(self, running: bool) -> None:
        self._busy = running
        self.launch_btn.setEnabled(not running)
        self.check_btn.setEnabled(not running)
        self.start_btn.setVisible(not running)
        self.caption.setVisible(not running)
        self.stage.setVisible(running)
        self.progress.setVisible(running)
        self.cancel_btn.setVisible(running)
        if running:
            self._clear_result()
            self._clear_checks()
            self.log_btn.setChecked(True)
            self._show_progress(0)
        self._update_summary()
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
            if self._worker.wait(15000):
                event.accept()
            else:
                event.ignore()
        else:
            event.ignore()


class EraseDialog:
    """Explicit review dialog. Pressing Enter in the text field must never erase."""

    WIDTH = 470
    MARGIN = 22

    @classmethod
    def build(cls, parent: QWidget | None, title: str, text: str) -> QDialog:
        """The dialog, sized so that the whole prompt is readable.

        A word-wrapped label in a top-level window does not make the window
        tall enough by itself: sized from its ``sizeHint()`` the prompt was cut
        at the top and bottom, hiding the drive identifier and the word to
        type.  The label's height for the dialog's width is set explicitly.
        """
        dialog = QDialog(parent)
        dialog.setObjectName("confirmation")
        dialog.setWindowTitle(title)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(cls.MARGIN, cls.MARGIN, cls.MARGIN, cls.MARGIN)
        layout.setSpacing(14)
        prompt = QLabel()
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        prompt.setText(text)
        prompt.setObjectName("notice")
        prompt.setWordWrap(True)
        layout.addWidget(prompt)
        entry = QLineEdit()
        entry.setAccessibleName(title)
        entry.setAccessibleDescription(text)
        layout.addWidget(entry)
        row = QHBoxLayout()
        cancel = QPushButton(translate("MainWindow", "Cancel"))
        cancel.clicked.connect(dialog.reject)
        erase = QPushButton(translate("MainWindow", "Erase and install"))
        erase.setObjectName("erase")
        erase.setEnabled(False)
        entry.textChanged.connect(
            lambda t: erase.setEnabled(t.strip().upper() == confirm_word().strip().upper())
        )
        erase.clicked.connect(dialog.accept)
        for button in (cancel, erase):
            button.setAutoDefault(False)
            button.setDefault(False)
        row.addWidget(cancel)
        row.addStretch()
        row.addWidget(erase)
        layout.addLayout(row)
        # The style sheet (padding, font) has to be applied before the label
        # can say how tall it needs to be.
        dialog.ensurePolished()
        prompt.ensurePolished()
        prompt.setMinimumHeight(max(0, prompt.heightForWidth(cls.WIDTH - 2 * cls.MARGIN)))
        dialog.setMinimumWidth(cls.WIDTH)
        dialog.resize(cls.WIDTH, dialog.minimumSizeHint().height())
        entry.setFocus()
        return dialog

    @classmethod
    def get_text(cls, parent: QWidget, title: str, label: str) -> tuple[str, bool]:
        dialog = cls.build(parent, title, label)
        entry = dialog.findChild(QLineEdit)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        result = entry.text(), accepted
        dialog.deleteLater()
        return result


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
