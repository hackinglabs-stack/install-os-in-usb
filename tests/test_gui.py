"""Tests for the main window.

The window is built on Qt's offscreen platform, so these run on headless CI.
Disk detection is faked: no test ever looks at real hardware.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from install_os_in_usb.backends.base import (
    OFFERED_LOCALES,
    OFFERED_TIME_ZONES,
    BackendError,
    InstallMode,
)
from install_os_in_usb.core.disks import Disk
from install_os_in_usb.gui import app as gui_app

FAKE_DISK = Disk(device="/dev/sdz", model="Test Drive", size_gb=64.0, removable=True)


@pytest.fixture
def window(qapp, monkeypatch):
    monkeypatch.setattr(gui_app.disks, "list_removable_disks", lambda: [FAKE_DISK])
    monkeypatch.setattr(gui_app.disks, "disks_holding", lambda path: set())
    monkeypatch.setattr(gui_app.registry, "host_problem", lambda mode: "")
    monkeypatch.setattr(gui_app.privileges, "privilege_hint", lambda: "")
    # The form starts from this machine's settings; the tests from fixed ones.
    monkeypatch.setattr(gui_app.hostsettings, "time_zone", lambda: "")
    monkeypatch.setattr(gui_app.hostsettings, "locale_name", lambda: "")
    win = gui_app.MainWindow()
    win.disk_combo.setCurrentIndex(0)
    yield win
    win.close()
    win.deleteLater()


@pytest.fixture
def empty_window(qapp, monkeypatch):
    monkeypatch.setattr(gui_app.disks, "list_removable_disks", list)
    monkeypatch.setattr(gui_app.privileges, "privilege_hint", lambda: "")
    # The form starts from this machine's settings; the tests from fixed ones.
    monkeypatch.setattr(gui_app.hostsettings, "time_zone", lambda: "")
    monkeypatch.setattr(gui_app.hostsettings, "locale_name", lambda: "")
    win = gui_app.MainWindow()
    yield win
    win.close()
    win.deleteLater()


# ----------------------------------------------------------------------
def test_the_window_lists_the_detected_drive(window):
    assert window.disk_combo.count() == 1
    assert window.selected_disk() == FAKE_DISK
    assert "Test Drive" in window.warning.text()
    window.refresh_btn.click()
    assert window.selected_disk() is None
    assert not window.start_btn.isEnabled()


def test_an_empty_system_shows_a_placeholder(empty_window):
    assert empty_window.disk_combo.count() == 1
    assert empty_window.selected_disk() is None


def test_the_window_says_it_is_a_beta_before_anything_else(window):
    # The program erases a drive: the user has to know what they are trusting
    # it with before they pick one, not afterwards in a README.
    text = window.beta_banner.text()
    assert "BETA" in text
    assert gui_app.__version__ in text
    # What the banner has to convey, rather than the words it uses to do it:
    # that data can be lost, and to keep a backup.  Pinning a phrase made this
    # test fail when the warning was updated to say something truer.
    assert "perdere" in text and "copia di sicurezza" in text
    assert window.beta_banner.isVisibleTo(window) is True
    assert "BETA" in window.windowTitle()


def test_vm_mode_is_the_default(window):
    assert window.mode_combo.currentData() == InstallMode.VM.value


def test_advanced_options_start_collapsed(window):
    assert window.advanced_box.isChecked() is False
    assert not window.memory_spin.isVisibleTo(window)
    window.advanced_box.setChecked(True)
    assert window.memory_spin.isVisibleTo(window)
    assert window.memory_spin.value() >= gui_app.vm.MIN_MEMORY_MB


def test_the_memory_spin_box_cannot_leave_the_supported_range(window):
    window.memory_spin.setValue(10)
    assert window.memory_spin.value() == gui_app.vm.MIN_MEMORY_MB
    window.memory_spin.setValue(10**9)
    assert window.memory_spin.value() == gui_app.vm.MAX_MEMORY_MB


# ----------------------------------------------------------------------
def test_build_request_needs_an_iso(window):
    with pytest.raises(BackendError, match="ISO"):
        window.build_request()


def test_build_request_needs_a_drive(empty_window, fake_iso):
    empty_window.iso_edit.setText(fake_iso)
    with pytest.raises(BackendError, match="disco"):
        empty_window.build_request()


def select_mode(window, mode: InstallMode) -> None:
    window.mode_combo.setCurrentIndex(window.mode_combo.findData(mode.value))


def fill_offline_form(window, **overrides) -> None:
    """Fill the account form with values that pass validation."""
    values = {
        "full_name": "Mario Rossi",
        "username": "mario",
        "password": "segreta",
        "hostname": "chiavetta",
    }
    values.update(overrides)
    window.full_name_edit.setText(values["full_name"])
    window.username_edit.setText(values["username"])
    window.password_edit.setText(values["password"])
    window.hostname_edit.setText(values["hostname"])


def test_build_request_rejects_a_mode_that_has_no_engine(window, fake_iso, monkeypatch):
    engines = dict(gui_app.registry._ENGINES)
    engines[InstallMode.WINDOWS_OFFLINE] = None
    monkeypatch.setattr(gui_app.registry, "_ENGINES", engines)
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.WINDOWS_OFFLINE)
    with pytest.raises(BackendError, match="non è ancora disponibile"):
        window.build_request()


# ----------------------------------------------------------------------
# Offline Windows mode (v0.3)
# ----------------------------------------------------------------------
def test_offline_windows_mode_is_offered(window):
    index = window.mode_combo.findData(InstallMode.WINDOWS_OFFLINE.value)
    assert index >= 0
    assert "non ancora pronta" not in window.mode_combo.itemText(index)


def test_the_edition_field_appears_only_for_offline_windows(window):
    form = window.user_form
    select_mode(window, InstallMode.LINUX_OFFLINE)
    assert form.isRowVisible(window.edition_edit) is False
    select_mode(window, InstallMode.WINDOWS_OFFLINE)
    assert window.user_box.isVisibleTo(window) is True
    assert form.isRowVisible(window.edition_edit) is True
    select_mode(window, InstallMode.VM)
    assert form.isRowVisible(window.edition_edit) is False


def test_offline_windows_builds_a_request_with_account_and_edition(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.WINDOWS_OFFLINE)
    fill_offline_form(window, username="Mario")
    window.edition_edit.setText(" Home ")
    request = window.build_request()
    assert request.mode is InstallMode.WINDOWS_OFFLINE
    assert request.user.username == "Mario"
    assert request.windows_edition == "Home"


def test_other_modes_never_carry_an_edition(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    window.edition_edit.setText("Home")
    select_mode(window, InstallMode.LINUX_OFFLINE)
    fill_offline_form(window)
    assert window.build_request().windows_edition == ""


# ----------------------------------------------------------------------
# Offline Debian/Ubuntu mode (#14)
# ----------------------------------------------------------------------
def test_the_account_form_is_hidden_in_vm_mode(window):
    # The distribution's own installer asks these questions itself, so showing
    # the form here would be a lie about which answer wins.
    assert window.user_box.isVisibleTo(window) is False
    assert window.advanced_box.isVisibleTo(window) is True


def test_the_account_form_appears_in_offline_mode(window):
    select_mode(window, InstallMode.LINUX_OFFLINE)
    assert window.user_box.isVisibleTo(window) is True
    # Memory and CPU count belong to the virtual machine, which is not used.
    assert window.advanced_box.isVisibleTo(window) is False


def test_offline_mode_builds_a_request_with_the_account(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.LINUX_OFFLINE)
    fill_offline_form(window)
    window.locale_combo.setCurrentText("en_GB.UTF-8")
    window.timezone_combo.setCurrentText("Europe/London")
    request = window.build_request()
    assert request.mode is InstallMode.LINUX_OFFLINE
    assert request.user.username == "mario"
    assert request.user.full_name == "Mario Rossi"
    assert request.user.password == "segreta"
    assert request.user.hostname == "chiavetta"
    assert request.user.locale == "en_GB.UTF-8"
    assert request.user.timezone == "Europe/London"


def test_the_form_shows_the_lists_the_backends_are_tested_against(window):
    # One list, read by the form and by the tests of both offline backends:
    # the form cannot offer something a backend then refuses.
    zones = window.timezone_combo
    assert [zones.itemText(i) for i in range(zones.count())] == list(OFFERED_TIME_ZONES)
    locales = window.locale_combo
    assert [locales.itemText(i) for i in range(locales.count())] == list(OFFERED_LOCALES)
    assert zones.currentText() == "Europe/Rome" and locales.currentText() == "it_IT.UTF-8"
    assert {"Asia/Kolkata", "America/Mexico_City", "Africa/Johannesburg"} <= set(
        OFFERED_TIME_ZONES
    )


def test_every_item_the_form_offers_is_one_the_program_can_translate(window):
    # Read from the widgets, so the form and the table cannot drift apart.
    from install_os_in_usb.backends import unattend

    zones, locales = window.timezone_combo, window.locale_combo
    for index in range(zones.count()):
        unattend.windows_time_zone(zones.itemText(index))  # must not raise
    for index in range(locales.count()):
        unattend.windows_language(locales.itemText(index))  # must not raise
    assert zones.count() > 40 and locales.count() > 15
    assert zones.isEditable() and locales.isEditable()


def test_the_form_starts_from_this_machines_own_settings(qapp, monkeypatch):
    monkeypatch.setattr(gui_app.disks, "list_removable_disks", lambda: [FAKE_DISK])
    monkeypatch.setattr(gui_app.privileges, "privilege_hint", lambda: "")
    monkeypatch.setattr(gui_app.hostsettings, "time_zone", lambda: "Asia/Kolkata")
    monkeypatch.setattr(gui_app.hostsettings, "locale_name", lambda: "hi_IN.UTF-8")
    win = gui_app.MainWindow()
    try:
        assert win.timezone_combo.currentText() == "Asia/Kolkata"
        assert win.locale_combo.currentText() == "hi_IN.UTF-8"
        # Both were in the lists already: nothing was added twice.
        assert win.timezone_combo.count() == len(OFFERED_TIME_ZONES)
        assert win.locale_combo.count() == len(OFFERED_LOCALES)
    finally:
        win.close()


def test_a_locale_spelt_another_way_selects_the_entry_the_list_has(qapp, monkeypatch):
    monkeypatch.setattr(gui_app.disks, "list_removable_disks", lambda: [FAKE_DISK])
    monkeypatch.setattr(gui_app.privileges, "privilege_hint", lambda: "")
    monkeypatch.setattr(gui_app.hostsettings, "time_zone", lambda: "")
    monkeypatch.setattr(gui_app.hostsettings.platform, "system", lambda: "Linux")
    for variable in ("LC_ALL", "LC_MESSAGES"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("LANG", "it_IT.utf8")
    win = gui_app.MainWindow()
    try:
        assert win.locale_combo.currentText() == "it_IT.UTF-8"
        assert win.locale_combo.count() == len(OFFERED_LOCALES)
    finally:
        win.close()


def test_a_setting_the_lists_do_not_have_is_added_and_selected(qapp, monkeypatch):
    monkeypatch.setattr(gui_app.disks, "list_removable_disks", lambda: [FAKE_DISK])
    monkeypatch.setattr(gui_app.privileges, "privilege_hint", lambda: "")
    monkeypatch.setattr(gui_app.hostsettings, "time_zone", lambda: "Asia/Kathmandu")
    monkeypatch.setattr(gui_app.hostsettings, "locale_name", lambda: "ne_NP.UTF-8")
    win = gui_app.MainWindow()
    try:
        assert win.timezone_combo.currentText() == "Asia/Kathmandu"
        assert win.timezone_combo.itemText(0) == "Asia/Kathmandu"
        assert win.timezone_combo.count() == len(OFFERED_TIME_ZONES) + 1
        assert win.locale_combo.currentText() == "ne_NP.UTF-8"
    finally:
        win.close()


def test_a_time_zone_that_is_not_in_the_list_can_still_be_typed(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.LINUX_OFFLINE)
    fill_offline_form(window)
    window.timezone_combo.setCurrentText("Asia/Kathmandu")
    assert window.build_request().user.timezone == "Asia/Kathmandu"


def test_offline_mode_needs_a_username(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.LINUX_OFFLINE)
    fill_offline_form(window, username="")
    with pytest.raises(BackendError, match="nome utente"):
        window.build_request()


def test_offline_mode_needs_a_password(window, fake_iso):
    # useradd with no password leaves the account locked, so the drive would
    # boot to a login nobody can get through.
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.LINUX_OFFLINE)
    fill_offline_form(window, password="")
    with pytest.raises(BackendError, match="password"):
        window.build_request()


def test_vm_mode_ignores_the_account_form(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.LINUX_OFFLINE)
    fill_offline_form(window)
    select_mode(window, InstallMode.VM)
    request = window.build_request()
    assert request.user.username == ""
    assert request.user.password == ""


def test_the_password_is_hidden_until_the_user_asks(window):
    select_mode(window, InstallMode.LINUX_OFFLINE)
    assert window.password_edit.echoMode() == gui_app.QLineEdit.EchoMode.Password
    window.show_password_check.setChecked(True)
    assert window.password_edit.echoMode() == gui_app.QLineEdit.EchoMode.Normal
    window.show_password_check.setChecked(False)
    assert window.password_edit.echoMode() == gui_app.QLineEdit.EchoMode.Password


def test_build_request_collects_the_form(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    window.memory_spin.setValue(8192)
    window.cpu_spin.setValue(4)
    request = window.build_request()
    assert request.iso_path == fake_iso
    assert request.disk_device == "/dev/sdz"
    assert request.memory_mb == 8192
    assert request.cpus == 4
    assert request.mode is InstallMode.VM


def test_secure_boot_is_off_unless_the_user_asks_for_it(window, fake_iso):
    # Secure Boot changes the machine type, so it is never turned on silently.
    window.iso_edit.setText(fake_iso)
    assert window.secure_boot_check.isChecked() is False
    assert window.build_request().secure_boot is False


def test_build_request_carries_the_secure_boot_choice(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    window.secure_boot_check.setChecked(True)
    assert window.build_request().secure_boot is True


def test_build_request_trims_the_iso_path(window, fake_iso):
    window.iso_edit.setText(f"  {fake_iso}  ")
    assert window.build_request().iso_path == fake_iso


# ----------------------------------------------------------------------
def test_an_install_does_not_start_without_confirmation(window, fake_iso, monkeypatch):
    monkeypatch.setattr(
        gui_app.EraseDialog, "get_text", staticmethod(lambda *a: ("", False))
    )
    window.iso_edit.setText(fake_iso)
    window._start()
    assert not window.running


def test_the_confirmation_needs_the_exact_word(window, monkeypatch):
    monkeypatch.setattr(
        gui_app.EraseDialog, "get_text", staticmethod(lambda *a: ("si", True))
    )
    assert window._confirm_erase(FAKE_DISK) is False
    monkeypatch.setattr(
        gui_app.EraseDialog,
        "get_text",
        staticmethod(lambda *a: (f" {gui_app.confirm_word().lower()} ", True)),
    )
    assert window._confirm_erase(FAKE_DISK) is True


# ----------------------------------------------------------------------
def test_running_controls_are_locked_and_released(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    window._set_running(True)
    assert window.start_btn.isEnabled() is False
    assert window.cancel_btn.isEnabled() is True
    assert window.disk_combo.isEnabled() is False
    assert window.launch_btn.isEnabled() is False
    window._set_running(False)
    assert window.start_btn.isEnabled() is True
    assert window.cancel_btn.isEnabled() is False


def test_quiet_mode_hides_the_qemu_output(window):
    window.verbose_check.setChecked(False)
    window._on_message("QEMU: riga rumorosa")
    window._on_message("Avvio della macchina virtuale…")
    text = window.log.toPlainText()
    assert "rumorosa" not in text
    assert "Avvio della macchina virtuale" in text


def test_verbose_mode_shows_the_qemu_output(window):
    window.verbose_check.setChecked(True)
    window._on_message("QEMU: riga utile")
    assert "riga utile" in window.log.toPlainText()


def test_failures_are_written_to_the_log(window, monkeypatch):
    monkeypatch.setattr(gui_app.QMessageBox, "critical", staticmethod(lambda *a, **k: None))
    window._on_failure(gui_app.InstallResult("disco occupato"))
    assert "ERRORE: disco occupato" in window.log.toPlainText()


def test_success_fills_the_progress_bar(window, monkeypatch):
    monkeypatch.setattr(gui_app.QMessageBox, "information", staticmethod(lambda *a, **k: None))
    window._on_success(gui_app.InstallResult("tutto a posto"))
    assert window.progress.value() == 100


@pytest.mark.parametrize("change", ["image", "drive", "mode", "restart"])
def test_result_survives_unlock_and_clears_when_form_changes(window, monkeypatch, change):
    record_dialogs(monkeypatch)
    window._set_running(True)
    window._on_success(
        gui_app.InstallResult("La macchina virtuale è chiusa. Il disco non è avviabile.")
    )
    window._set_running(False)
    assert window.result_panel.isVisibleTo(window)
    assert window.result_title.text() == "Esito della macchina virtuale"
    assert "non è avviabile" in window.result_detail.text()
    assert "attendi la conferma" in window.result_note.text()
    if change == "image":
        window.iso_edit.setText("test.iso")
    elif change == "drive":
        window.refresh_btn.click()
    elif change == "mode":
        select_mode(window, InstallMode.IMAGE)
    else:
        window._set_running(True)
    assert not window.result_panel.isVisibleTo(window)


def test_image_result_keeps_only_verification_and_notes_reported_by_backend(window, monkeypatch):
    record_dialogs(monkeypatch)
    select_mode(window, InstallMode.IMAGE)
    message = "Immagine scritta."
    window._on_success(gui_app.InstallResult(message))
    assert window.result_detail.text() == message
    window._on_success(gui_app.InstallResult(message, (
        "I dati riletti dal disco corrispondono all'immagine.",
        "Usa il menu di avvio USB al primo avvio.",
    )))
    assert "corrispondono all'immagine" in window.result_detail.text()
    assert "menu di avvio USB" in window.result_detail.text()


def test_secure_boot_limit_stays_visible_when_the_log_is_closed(window, monkeypatch):
    record_dialogs(monkeypatch)
    select_mode(window, InstallMode.LINUX_OFFLINE)
    window._set_running(True)
    window._on_success(gui_app.InstallResult("Installazione completata.", (
        "Il disco potrebbe non avviarsi con Secure Boot attivo.",
        "Verificata la presenza del file di avvio UEFI sul disco.",
    )))
    window._set_running(False)
    window.log_btn.setChecked(False)
    assert window.result_detail.isVisibleTo(window)
    assert "Secure Boot attivo" in window.result_detail.text()


def test_cancelled_verification_does_not_claim_the_write_was_incomplete(window, monkeypatch):
    record_dialogs(monkeypatch)
    select_mode(window, InstallMode.IMAGE)
    detail = "L'immagine è stata scritta ma la rilettura è stata annullata."
    window._on_cancelled(gui_app.InstallResult(detail))
    assert window.result_detail.text() == detail
    assert "incompleta" not in window.result_note.text()


@pytest.mark.parametrize("outcome", ["failure", "cancelled"])
def test_failed_or_cancelled_run_keeps_details_without_eject_advice(window, monkeypatch, outcome):
    record_dialogs(monkeypatch)
    window._set_running(True)
    detail = "La scrittura si è fermata."
    if outcome == "failure":
        window._on_failure(gui_app.InstallResult(detail))
        title = "Installazione non riuscita"
    else:
        window._on_cancelled(gui_app.InstallResult(detail))
        title = "Installazione annullata"
    window._set_running(False)
    assert window.result_panel.isVisibleTo(window)
    assert window.result_title.text() == title
    assert window.result_detail.text() == detail
    assert "espellilo" not in window.result_note.text()


def test_the_check_button_writes_a_report(window):
    window.check_btn.click()
    assert "QEMU" in window.log.toPlainText()


def iso_file(tmp_path, size: int = 4096) -> str:
    """A tiny file with the ISO 9660 identifier where a real ISO has it."""
    path = tmp_path / "debian test.iso"
    data = bytearray(max(size, 16 * 2048 + 6))
    data[16 * 2048 : 16 * 2048 + 6] = b"\x01CD001"
    path.write_bytes(bytes(data))
    return str(path)


def all_found(monkeypatch):
    from install_os_in_usb.backends.base import Requirement

    monkeypatch.setattr(
        gui_app.registry, "check_requirements", lambda mode: [Requirement("QEMU", True, "8.2")]
    )


def test_checks_before_writing_show_four_outcomes_and_write_nothing(
    window, tmp_path, monkeypatch
):
    all_found(monkeypatch)
    monkeypatch.setattr(gui_app, "InstallWorker", lambda request: pytest.fail("worker created"))
    monkeypatch.setattr(
        gui_app.EraseDialog, "get_text", staticmethod(lambda *a: pytest.fail("confirmation"))
    )
    window.iso_edit.setText(iso_file(tmp_path))
    assert not window.check_panel.isVisibleTo(window)
    window.check_btn.click()
    assert window.check_panel.isVisibleTo(window)
    lines = [window.check_lines[t].text() for t in gui_app.preflight.Topic]
    assert [line.split(" ")[1] for line in lines] == [
        "Requisiti",
        "Immagine",
        "Compatibilità",
        "Spazio",
    ]
    assert all(line.startswith("✔") for line in lines), lines
    assert "Non è stato scritto nulla" in window.check_note.text()
    assert window.selected_disk() == FAKE_DISK
    assert not window.running


def test_a_blocking_check_is_on_screen_not_only_in_the_log(window, tmp_path, monkeypatch):
    all_found(monkeypatch)
    window.iso_edit.setText(iso_file(tmp_path))
    use_disk(window, Disk(device="/dev/sdy", model="Piccola", size_gb=4.0, removable=True))
    window.check_btn.click()
    space = window.check_lines[gui_app.preflight.Topic.SPACE]
    assert space.text().startswith("✘")
    assert space.objectName() == "notice"
    assert space.isVisibleTo(window)
    assert "blocca" in window.check_note.text()


def test_check_outcomes_are_cleared_when_a_choice_changes(window, tmp_path, monkeypatch):
    all_found(monkeypatch)
    window.iso_edit.setText(iso_file(tmp_path))
    window.check_btn.click()
    assert window.check_panel.isVisibleTo(window)
    window.disk_combo.setCurrentIndex(-1)
    assert not window.check_panel.isVisibleTo(window)
    assert all(not line.text() for line in window.check_lines.values())


@pytest.mark.parametrize(
    ("mode", "startup"),
    [
        (InstallMode.VM, "UEFI"),
        (InstallMode.LINUX_OFFLINE, "UEFI · GRUB"),
        (InstallMode.WINDOWS_OFFLINE, "UEFI · Windows Boot Manager"),
        (InstallMode.IMAGE, "Come previsto dall'immagine"),
    ],
)
def test_the_summary_says_how_the_drive_will_start(window, mode, startup):
    select_mode(window, mode)
    assert window.boot_name.text() == startup


def test_cancel_without_a_running_install_does_nothing(window):
    window._cancel()  # must not raise


def test_the_window_closes_when_idle(window):
    from PySide6.QtGui import QCloseEvent

    event = QCloseEvent()
    window.closeEvent(event)
    assert event.isAccepted()


# ----------------------------------------------------------------------
# Disk safety, checked before the confirmation dialog (#3)
# ----------------------------------------------------------------------
def use_disk(window, disk: Disk) -> None:
    window.disk_combo.clear()
    window.disk_combo.addItem(disk.device, disk)
    window.disk_combo.setCurrentIndex(0)


def test_build_request_refuses_a_drive_too_small_for_the_iso(window, tmp_path):
    iso = tmp_path / "big.iso"
    with open(iso, "wb") as handle:
        handle.truncate(6 * 10**9)  # sparse: no real 6 GB on disk
    window.iso_edit.setText(str(iso))
    use_disk(window, Disk(device="/dev/sdz", model="Piccola", size_gb=8.0, removable=True,
                          size_bytes=8 * 10**9))
    with pytest.raises(BackendError, match="servono almeno 18 GB, il disco ne ha 8"):
        window.build_request()


def test_build_request_refuses_the_drive_the_iso_is_on(window, fake_iso, monkeypatch):
    window.iso_edit.setText(fake_iso)
    monkeypatch.setattr(gui_app.disks, "disks_holding", lambda path: {"/dev/sdz"})
    with pytest.raises(BackendError, match="ISO si trova proprio sul disco"):
        window.build_request()


def test_build_request_reports_a_missing_iso_file(window, tmp_path):
    window.iso_edit.setText(str(tmp_path / "sparita.iso"))
    with pytest.raises(BackendError, match="File ISO non trovato"):
        window.build_request()


def test_build_request_remembers_which_drive_was_confirmed(window, fake_iso):
    window.iso_edit.setText(fake_iso)
    assert window.build_request().expected_disk == FAKE_DISK.identity()


def test_a_too_small_drive_never_reaches_the_confirmation(window, tmp_path, monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(
        gui_app.EraseDialog,
        "get_text",
        staticmethod(lambda *a: asked.append("asked") or (gui_app.confirm_word(), True)),
    )
    monkeypatch.setattr(gui_app.QMessageBox, "warning", staticmethod(lambda *a, **k: None))
    iso = tmp_path / "big.iso"
    with open(iso, "wb") as handle:
        handle.truncate(6 * 10**9)
    window.iso_edit.setText(str(iso))
    use_disk(window, Disk(device="/dev/sdz", model="Piccola", size_gb=8.0, removable=True))
    window._start()
    assert asked == []
    assert not window.running


@pytest.mark.parametrize("connected", [True, False])
def test_drive_change_during_confirmation_never_starts_install(
    window, fake_iso, monkeypatch, connected
):
    from dataclasses import replace

    original = replace(FAKE_DISK, serial="MODEL-A-1234")
    replacement = replace(FAKE_DISK, serial="MODEL-A-5678")
    use_disk(window, original)
    window.iso_edit.setText(fake_iso)
    dialogs = record_dialogs(monkeypatch)

    def confirm(parent, title, prompt):
        assert "•••• 1234" in prompt
        assert original.serial not in prompt
        monkeypatch.setattr(
            gui_app.disks, "list_removable_disks", lambda: [replacement] if connected else []
        )
        return gui_app.confirm_word(), True

    monkeypatch.setattr(gui_app.EraseDialog, "get_text", staticmethod(confirm))
    monkeypatch.setattr(gui_app, "InstallWorker", lambda request: pytest.fail("worker created"))
    window.start_btn.click()
    assert dialogs[0][:2] == ("warning", "Disco cambiato")
    assert window.selected_disk() is None
    assert not window.start_btn.isEnabled()


def test_identical_stick_swapped_during_confirmation_needs_a_new_choice(
    window, fake_iso, monkeypatch
):
    """#89: A and B share model, size and the missing serial; only the
    kernel's attach number tells them apart.  The engine gets no request
    until the user chooses B and confirms it again."""
    from dataclasses import replace

    stick_a = replace(FAKE_DISK, attach_id="17")
    stick_b = replace(FAKE_DISK, attach_id="18")
    assert stick_a.identity().serial == stick_b.identity().serial == ""
    use_disk(window, stick_a)
    window.iso_edit.setText(fake_iso)
    dialogs = record_dialogs(monkeypatch)
    requests: list[object] = []

    class Worker:
        def __init__(self, request):
            requests.append(request)
            for name in ("progress_changed", "message", "finished_ok", "failed", "finished"):
                setattr(self, name, type("S", (), {"connect": lambda self, slot: None})())

        def start(self):
            pass

        def isRunning(self):
            return False

    def swap_then_confirm(parent, title, prompt):
        monkeypatch.setattr(gui_app.disks, "list_removable_disks", lambda: [stick_b])
        return gui_app.confirm_word(), True

    monkeypatch.setattr(gui_app.EraseDialog, "get_text", staticmethod(swap_then_confirm))
    monkeypatch.setattr(gui_app, "InstallWorker", Worker)
    window.start_btn.click()
    assert requests == []
    assert dialogs[0][:2] == ("warning", "Disco cambiato")
    assert window.selected_disk() is None
    assert not window.start_btn.isEnabled()

    # Nothing happens until B is chosen and confirmed again.
    monkeypatch.setattr(
        gui_app.EraseDialog, "get_text", staticmethod(lambda *a: (gui_app.confirm_word(), True))
    )
    window.disk_combo.setCurrentIndex(0)
    assert window.selected_disk() == stick_b
    window.start_btn.click()
    assert len(requests) == 1
    assert requests[0].expected_disk == stick_b.identity()


def test_erase_dialog_requires_a_separate_button_action(window, qapp):
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog, QLineEdit, QPushButton

    observed: list[bool] = []

    def press_enter_in_field():
        dialog = qapp.activeModalWidget()
        if not isinstance(dialog, QDialog):
            return
        erase = dialog.findChild(QPushButton, "erase")
        field = dialog.findChild(QLineEdit)
        observed.append(erase.isEnabled())
        field.setText(gui_app.confirm_word())
        observed.append(erase.isEnabled())
        QTest.keyClick(field, Qt.Key.Key_Return)
        observed.append(dialog.isVisible())
        # Exercise the actual affirmative button after Enter was ignored.
        erase.click()

    QTimer.singleShot(0, press_enter_in_field)
    assert window._confirm_erase(FAKE_DISK)
    assert observed == [False, True, True]


@pytest.mark.parametrize("width", [520, 760])
def test_narrow_window_stacks_and_keeps_actions_in_reach(window, qapp, width):
    window.show()
    qapp.processEvents()
    window.resize(width, 530)
    window.show()
    qapp.processEvents()
    assert window.columns.direction() == gui_app.QBoxLayout.Direction.TopToBottom
    assert not window.scroll.horizontalScrollBar().maximum()
    window.scroll.ensureWidgetVisible(window.start_btn)
    qapp.processEvents()
    assert window.scroll.viewport().rect().contains(
        window.start_btn.mapTo(window.scroll.viewport(), window.start_btn.rect().center())
    )


def test_launch_view_has_no_install_action(window):
    window.launch_btn.click()
    assert window.launch_card.isVisibleTo(window)
    assert not window.start_btn.isVisibleTo(window)
    assert not window.check_btn.isVisibleTo(window)
    window.prepare_btn.click()
    assert window.start_btn.isVisibleTo(window)
    assert not window.launch_card.isVisibleTo(window)


# ----------------------------------------------------------------------
# Save log (#4)
# ----------------------------------------------------------------------
def test_the_save_log_button_works_with_the_log_collapsed(window):
    assert window.save_log_btn.text() == "Salva registro…"
    assert window.save_log_btn.isEnabled()


def test_saving_the_log_writes_header_and_log(window, tmp_path, monkeypatch):
    target = tmp_path / "registro.log"
    monkeypatch.setattr(gui_app.vm, "qemu_binary", lambda: None)
    monkeypatch.setattr(
        gui_app.QFileDialog,
        "getSaveFileName",
        staticmethod(lambda *a, **k: (str(target), "")),
    )
    window._log("riga di prova")
    window._save_log()
    text = target.read_text(encoding="utf-8")
    assert f"Versione: {gui_app.__version__}" in text
    assert "riga di prova" in text
    assert "Disco: /dev/sdz" in text
    assert "Registro salvato" in window.log.toPlainText()


def test_cancelling_the_save_dialog_writes_nothing(window, tmp_path, monkeypatch):
    monkeypatch.setattr(
        gui_app.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: ("", ""))
    )
    window._save_log()
    assert "Registro salvato" not in window.log.toPlainText()


def test_a_failed_save_is_reported(window, tmp_path, monkeypatch):
    warnings: list[str] = []
    monkeypatch.setattr(gui_app.vm, "qemu_binary", lambda: None)
    monkeypatch.setattr(
        gui_app.QFileDialog,
        "getSaveFileName",
        staticmethod(lambda *a, **k: (str(tmp_path / "manca" / "registro.log"), "")),
    )
    monkeypatch.setattr(
        gui_app.QMessageBox, "warning", staticmethod(lambda *a, **k: warnings.append(a[2]))
    )
    window._save_log()
    assert warnings
    assert "Impossibile salvare" in warnings[0]


def test_a_mode_this_machine_cannot_run_is_refused_before_confirmation(
    window, fake_iso, monkeypatch
):
    monkeypatch.setattr(
        gui_app.registry,
        "host_problem",
        lambda mode: "solo da Windows" if mode is InstallMode.WINDOWS_OFFLINE else "",
    )
    window.iso_edit.setText(fake_iso)
    select_mode(window, InstallMode.WINDOWS_OFFLINE)
    fill_offline_form(window, username="Mario")
    with pytest.raises(BackendError, match="solo da Windows"):
        window.build_request()


# ----------------------------------------------------------------------
# The window's language (#18, #64)
# ----------------------------------------------------------------------
def record_dialogs(monkeypatch, answer=None) -> list[tuple[str, ...]]:
    """Replace every dialog the window opens with one that writes down what it shows."""
    shown: list[tuple[str, ...]] = []

    def recorder(kind, result=None):
        def fake(parent, *args, **kwargs):
            shown.append((kind, *args))
            return result
        return staticmethod(fake)

    for kind in ("information", "warning", "critical"):
        monkeypatch.setattr(gui_app.QMessageBox, kind, recorder(kind))
    monkeypatch.setattr(gui_app.QMessageBox, "question", recorder("question", answer))
    monkeypatch.setattr(gui_app.QFileDialog, "getSaveFileName", recorder("save", ("", "")))
    monkeypatch.setattr(gui_app.QFileDialog, "getOpenFileName", recorder("open", ("", "")))
    return shown


class RunningWorker:
    def __init__(self):
        self.cancelled = False

    def isRunning(self):
        return True

    def cancel(self):
        self.cancelled = True

    def wait(self, milliseconds):
        return True


@pytest.fixture
def english(monkeypatch):
    """The interface in English, as INSTALL_OS_IN_USB_LANGUAGE=en gives it."""
    from install_os_in_usb.core import i18n

    monkeypatch.setenv(i18n.LANGUAGE_VARIABLE, "en")
    assert i18n.install() == "en"


@pytest.fixture
def english_window(english, window):
    # ``english`` runs first, so the window is built in English.
    return window


def test_the_erase_confirmation_in_italian_word_for_word(window, monkeypatch):
    asked: list[tuple[str, str]] = []
    monkeypatch.setattr(
        gui_app.EraseDialog,
        "get_text",
        staticmethod(lambda parent, title, label: asked.append((title, label)) or ("", False)),
    )
    assert window._confirm_erase(FAKE_DISK) is False
    assert asked == [
        (
            "Conferma cancellazione",
            "Il disco /dev/sdz (Test Drive, 64,0 GB) verrà cancellato completamente e tutti "
            "i dati andranno persi.\n\nScrivi CANCELLA per continuare:",
        )
    ]
    assert gui_app.confirm_word() == "CANCELLA"


@pytest.mark.parametrize(
    ("typed", "accepted"),
    [("CANCELLA", True), (" cancella ", True), ("ERASE", False), ("CANCELLA!", False)],
)
def test_in_italian_only_the_italian_word_erases(window, monkeypatch, typed, accepted):
    monkeypatch.setattr(
        gui_app.EraseDialog, "get_text", staticmethod(lambda *a: (typed, True))
    )
    assert window._confirm_erase(FAKE_DISK) is accepted


@pytest.mark.parametrize(
    ("typed", "accepted"),
    [("ERASE", True), (" erase ", True), ("CANCELLA", False), ("", False)],
)
def test_in_english_the_word_shown_is_the_word_asked_for(
    english_window, monkeypatch, typed, accepted
):
    asked: list[str] = []
    monkeypatch.setattr(
        gui_app.EraseDialog,
        "get_text",
        staticmethod(lambda parent, title, label: asked.append(label) or (typed, True)),
    )
    assert english_window._confirm_erase(FAKE_DISK) is accepted
    assert asked[0].endswith("\n\nType ERASE to continue:")
    assert asked[0].startswith("The drive /dev/sdz (Test Drive, 64.0 GB) will be completely")


def test_a_cancelled_confirmation_never_starts_in_english(english_window, fake_iso, monkeypatch):
    monkeypatch.setattr(
        gui_app.EraseDialog, "get_text", staticmethod(lambda *a: ("CANCELLA", True))
    )
    english_window.iso_edit.setText(fake_iso)
    english_window._start()
    assert not english_window.running
    assert "Installation cancelled before it started." in english_window.log.toPlainText()


def test_the_cancel_and_close_questions_in_italian(window, monkeypatch):
    shown = record_dialogs(monkeypatch, answer=gui_app.QMessageBox.StandardButton.Yes)
    worker = RunningWorker()
    window._worker = worker
    window._cancel()
    window.closeEvent(gui_app.QCloseEvent())
    window._worker = None
    assert shown == [
        (
            "question",
            "Annullare?",
            "Vuoi davvero interrompere l'installazione? "
            "Il disco resterà in uno stato non avviabile.",
        ),
        (
            "question",
            "Installazione in corso",
            "Un'installazione è ancora in corso. Chiudere adesso può lasciare il disco "
            "inutilizzabile.\n\nVuoi interrompere e uscire?",
        ),
    ]
    assert worker.cancelled
    assert "Richiesta di annullamento inviata…" in window.log.toPlainText()


def test_the_cancel_and_close_questions_in_english(english_window, monkeypatch):
    shown = record_dialogs(monkeypatch, answer=gui_app.QMessageBox.StandardButton.No)
    english_window._worker = RunningWorker()
    english_window._cancel()
    event = gui_app.QCloseEvent()
    english_window.closeEvent(event)
    english_window._worker = None
    assert [entry[1] for entry in shown] == ["Cancel?", "Installation in progress"]
    assert shown[1][2].endswith("\n\nDo you want to stop it and quit?")
    assert not event.isAccepted()


def test_the_save_log_dialogs_in_italian(window, tmp_path, monkeypatch):
    shown = record_dialogs(monkeypatch)
    monkeypatch.setattr(gui_app.vm, "qemu_binary", lambda: None)
    window._save_log()
    assert shown[0][0] == "save"
    assert shown[0][1] == "Salva registro"
    assert shown[0][3] == "Registro (*.log);;Tutti i file (*)"
    target = tmp_path / "manca" / "registro.log"
    monkeypatch.setattr(
        gui_app.QFileDialog, "getSaveFileName", staticmethod(lambda *a: (str(target), ""))
    )
    window._save_log()
    assert shown[1][:2] == ("warning", "Registro non salvato")
    assert shown[1][2].startswith(f"Impossibile salvare {target}: ")


def test_the_save_log_dialogs_in_english(english_window, tmp_path, monkeypatch):
    shown = record_dialogs(monkeypatch)
    monkeypatch.setattr(gui_app.vm, "qemu_binary", lambda: None)
    english_window._save_log()
    assert shown[0][1] == "Save log"
    assert shown[0][3] == "Log (*.log);;All files (*)"
    target = tmp_path / "saved.log"
    monkeypatch.setattr(
        gui_app.QFileDialog, "getSaveFileName", staticmethod(lambda *a: (str(target), ""))
    )
    english_window._save_log()
    assert f"Log saved to {target}." in english_window.log.toPlainText()


def test_success_and_failure_in_both_languages(window, monkeypatch):
    shown = record_dialogs(monkeypatch)
    window._on_success(gui_app.InstallResult("fatto"))
    window._on_failure(gui_app.InstallResult("disco occupato"))
    assert [entry[:2] for entry in shown] == [
        ("information", "Esito della macchina virtuale"),
        ("critical", "Installazione non riuscita"),
    ]
    from install_os_in_usb.core import i18n

    i18n.install("en")
    window._on_failure(gui_app.InstallResult("drive busy"))
    assert shown[-1][:2] == ("critical", "Installation failed")
    assert "ERROR: drive busy" in window.log.toPlainText()


def test_the_window_is_in_english_when_english_is_chosen(english_window):
    win = english_window
    assert win.windowTitle() == f"Install OS in USB {gui_app.__version__} — BETA"
    assert win.beta_banner.text().startswith(f"\u26a0  BETA VERSION {gui_app.__version__}")
    assert "keep a backup" in win.beta_banner.text().lower()
    assert win.start_btn.text() == "Review and confirm"
    assert win.save_log_btn.text() == "Save log…"
    assert win.mode_combo.itemText(0) == "Virtual machine (any ISO)"
    assert win.user_box.title() == "Settings for the installed system"
    assert win.advanced_box.title() == "Advanced options"
    assert "1 USB drive found." in win.log.toPlainText()


def test_an_english_window_has_no_italian_left(english_window):
    from PySide6.QtWidgets import QAbstractButton, QComboBox, QGroupBox, QLabel, QLineEdit

    texts = [english_window.windowTitle()]
    for widget in english_window.findChildren(gui_app.QWidget):
        texts.append(widget.toolTip())
        if isinstance(widget, (QLabel, QAbstractButton)):
            texts.append(widget.text())
        if isinstance(widget, QGroupBox):
            texts.append(widget.title())
        if isinstance(widget, QLineEdit):
            texts.append(widget.placeholderText())
        if isinstance(widget, QComboBox) and not widget.isEditable():
            texts += [widget.itemText(i) for i in range(widget.count())]
    words = " ".join(texts).lower()
    for italian in ("disco", "modalità", "registro", "nome", "avvia", "macchina", "senza"):
        assert italian not in words, italian


def test_qt_own_buttons_follow_the_interface_language(qapp):
    # Yes, No, Cancel... are Qt's texts, translated by the qtbase catalog.
    assert gui_app.install_qt_translations(qapp, "en") is False
    loaded = gui_app.install_qt_translations(qapp, "it")
    try:
        from PySide6.QtWidgets import QDialogButtonBox

        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        expected = "Annulla" if loaded else "Cancel"
        cancel = box.button(QDialogButtonBox.StandardButton.Cancel)
        assert cancel.text().replace("&", "") == expected
    finally:
        from PySide6.QtCore import QTranslator

        for translator in qapp.findChildren(QTranslator):
            qapp.removeTranslator(translator)
            translator.deleteLater()


def test_a_missing_qt_catalog_is_not_an_error(qapp):
    assert gui_app.install_qt_translations(qapp, "xx") is False


def test_qt_catalogs_are_also_looked_for_next_to_pyside6(qapp, monkeypatch, tmp_path):
    # A frozen build may not tell Qt where it put its translations.
    real = gui_app._qt_translation_folders()
    monkeypatch.setattr(
        gui_app, "_qt_translation_folders", lambda: [str(tmp_path), *real[1:]]
    )
    from PySide6.QtCore import QTranslator

    try:
        loaded = gui_app.install_qt_translations(qapp, "it")
        assert loaded == any((Path(folder) / "qtbase_it.qm").is_file() for folder in real[1:])
    finally:
        for translator in qapp.findChildren(QTranslator):
            qapp.removeTranslator(translator)
            translator.deleteLater()


# ----------------------------------------------------------------------
# What VM mode cannot promise about a Linux ISO is said before starting (#55)
# ----------------------------------------------------------------------
def _ubuntu_iso(tmp_path) -> str:
    from isoimage import build_iso

    return build_iso(tmp_path / "ubuntu.iso", {"casper/filesystem.squashfs": b"x"})


def _choose(window, monkeypatch, path: str) -> None:
    monkeypatch.setattr(
        gui_app.QFileDialog, "getOpenFileName", lambda *a, **k: (path, "")
    )
    window._choose_iso()


def test_choosing_a_linux_iso_in_vm_mode_says_what_vm_mode_cannot_promise(
    window, monkeypatch, tmp_path
):
    _choose(window, monkeypatch, _ubuntu_iso(tmp_path))
    assert "modalità offline Debian/Ubuntu" in window.log.toPlainText()


def test_the_note_is_said_once_however_often_the_mode_changes(window, monkeypatch, tmp_path):
    _choose(window, monkeypatch, _ubuntu_iso(tmp_path))
    for mode in (InstallMode.LINUX_OFFLINE, InstallMode.VM, InstallMode.LINUX_OFFLINE):
        window.mode_combo.setCurrentIndex(window.mode_combo.findData(mode.value))
    window.mode_combo.setCurrentIndex(window.mode_combo.findData(InstallMode.VM.value))
    assert window.log.toPlainText().count("adattato all'hardware della macchina virtuale") == 1


def test_no_note_while_an_offline_mode_is_selected(window, monkeypatch, tmp_path):
    window.mode_combo.setCurrentIndex(
        window.mode_combo.findData(InstallMode.LINUX_OFFLINE.value)
    )
    _choose(window, monkeypatch, _ubuntu_iso(tmp_path))
    assert "adattato all'hardware della macchina virtuale" not in window.log.toPlainText()
    # Back to VM mode, the note comes then.
    window.mode_combo.setCurrentIndex(window.mode_combo.findData(InstallMode.VM.value))
    assert "adattato all'hardware della macchina virtuale" in window.log.toPlainText()


def test_no_note_for_an_iso_that_is_not_linux(window, monkeypatch, fake_iso):
    _choose(window, monkeypatch, fake_iso)
    assert "ISO selezionata" in window.log.toPlainText()
    assert "adattato all'hardware della macchina virtuale" not in window.log.toPlainText()


# ----------------------------------------------------------------------
# Disk image mode (ChromeOS Flex, FydeOS)
# ----------------------------------------------------------------------
def test_image_mode_asks_for_nothing_but_the_file_and_the_drive(window):
    select_mode(window, InstallMode.IMAGE)
    assert window.user_box.isVisibleTo(window) is False
    assert window.advanced_box.isVisibleTo(window) is False


def test_image_mode_builds_a_request_without_an_account(window, tmp_path):
    image = tmp_path / "chromeos_flex.bin"
    image.write_bytes(b"\0" * 4096)
    window.iso_edit.setText(str(image))
    select_mode(window, InstallMode.IMAGE)
    request = window.build_request()
    assert request.mode is InstallMode.IMAGE
    assert request.user.username == ""


def test_image_mode_checks_the_image_size_not_three_times_it(window, tmp_path, monkeypatch):
    # The other modes want three times the ISO; an image is written as it is.
    image = tmp_path / "fydeos.img"
    image.write_bytes(b"\0" * 4096)
    window.iso_edit.setText(str(image))
    select_mode(window, InstallMode.IMAGE)
    checked = []
    monkeypatch.setattr(gui_app.image_writer, "check_fits", lambda path, disk: checked.append(path))
    monkeypatch.setattr(
        gui_app.disks, "check_capacity", lambda *a: pytest.fail("ISO rule used for an image")
    )
    window.build_request()
    assert checked == [str(image)]


def test_the_file_dialog_opens_on_images_in_image_mode(window):
    select_mode(window, InstallMode.IMAGE)
    assert "*.bin" in window._preferred_filter()
    select_mode(window, InstallMode.VM)
    assert window._preferred_filter().endswith("(*.iso)")


# ----------------------------------------------------------------------
# Review of the redesign (#84)
# ----------------------------------------------------------------------
def test_the_erase_prompt_is_never_cut(qapp):
    # The prompt carries the drive identifier and the word to type: sized
    # from sizeHint() alone, its first and last lines were clipped.
    prompt = (
        "Identificatore del disco · •••• 3456\n\n"
        "Il disco /dev/sdb (Samsung T7, 500,1 GB) verrà cancellato completamente "
        "e tutti i dati andranno persi.\n\nScrivi CANCELLA per continuare:"
    )
    window = gui_app.MainWindow()
    try:
        dialog = gui_app.EraseDialog.build(window, "Conferma cancellazione", prompt)
        dialog.show()
        qapp.processEvents()
        from PySide6.QtWidgets import QLabel

        label = dialog.findChild(QLabel)
        assert label.text() == prompt
        assert label.height() >= label.heightForWidth(label.width())
        dialog.reject()
    finally:
        window.close()


def test_a_zipped_image_is_measured_unpacked(window, tmp_path):
    import zipfile

    image = tmp_path / "chromeos_flex.bin.zip"
    with zipfile.ZipFile(image, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("chromeos_flex.bin", b"\0" * 3_000_000)
    small = Disk(device="/dev/sdz", model="Tiny", size_gb=0.002, removable=True,
                 size_bytes=2_000_000)
    select_mode(window, InstallMode.IMAGE)
    window.iso_edit.setText(str(image))
    use_disk(window, small)
    # 3 MB unpacked on a 2 MB drive: refused before review, not waved through
    # because the zip itself is smaller.
    assert window.space.text().startswith("Spazio insufficiente.")
    assert not window.start_btn.isEnabled()


def test_the_launch_page_also_explains_the_internal_disk(window):
    from PySide6.QtWidgets import QLabel

    texts = [w.text() for w in window.launch_card.findChildren(QLabel)]
    assert "Disco interno" in texts
