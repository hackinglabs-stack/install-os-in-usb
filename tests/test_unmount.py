"""Tests for releasing the target drive."""

from __future__ import annotations

import json
import os
import subprocess

import pytest

from install_os_in_usb.backends.base import BackendError
from install_os_in_usb.core import i18n, proc, unmount, windisk

LSBLK_TREE = {
    "blockdevices": [
        {
            "path": "/dev/sdz",
            "type": "disk",
            "mountpoint": None,
            "children": [
                {"path": "/dev/sdz1", "type": "part", "mountpoint": "/media/usb"},
                {"path": "/dev/sdz2", "type": "part", "mountpoint": None},
            ],
        }
    ]
}


@pytest.fixture(autouse=True)
def windows_knows_nothing(monkeypatch):
    """A Windows that cannot be asked about its disks, and no volume held.

    The tests that need answers give them; none reaches a real disk.
    """

    def unknown(number):
        raise OSError(2, "The system cannot find the file specified")

    def never(*args, **kwargs):
        pytest.fail("this test must not touch the volumes")

    monkeypatch.setattr(windisk, "is_removable", unknown)
    monkeypatch.setattr(windisk, "is_offline", unknown)
    monkeypatch.setattr(windisk, "is_read_only", unknown)
    monkeypatch.setattr(windisk, "lock_volumes", never)
    monkeypatch.setattr(windisk, "volumes_on_disk", never)
    monkeypatch.setattr(windisk, "refresh_layout", never)
    monkeypatch.setattr(unmount, "_held", {})


def fake_lsblk(monkeypatch, tree=LSBLK_TREE):
    def run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(tree), stderr="")

    monkeypatch.setattr(unmount.subprocess, "run", run)
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")


# ----------------------------------------------------------------------
def test_partitions_of_lists_every_partition(monkeypatch):
    fake_lsblk(monkeypatch)
    assert unmount.partitions_of("/dev/sdz") == ["/dev/sdz1", "/dev/sdz2"]


def test_mounted_partitions_lists_only_the_mounted_ones(monkeypatch):
    fake_lsblk(monkeypatch)
    assert unmount.mounted_partitions("/dev/sdz") == ["/dev/sdz1"]


def test_partitions_of_survives_broken_json(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        unmount.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="not json", stderr=""),
    )
    assert unmount.partitions_of("/dev/sdz") == []


def test_partitions_of_survives_a_missing_lsblk(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")

    def missing(cmd, **kwargs):
        raise FileNotFoundError("lsblk")

    monkeypatch.setattr(unmount.subprocess, "run", missing)
    assert unmount.partitions_of("/dev/sdz") == []


def test_partitions_of_is_empty_off_linux(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")
    assert unmount.partitions_of("/dev/sdz") == []


# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("device", "expected"),
    [
        (r"\\.\PhysicalDrive0", 0),
        (r"\\.\PhysicalDrive12", 12),
        (r"\\.\physicaldrive3", 3),
        ("/dev/sdz", None),
        ("", None),
    ],
)
def test_windows_disk_number(device, expected):
    assert unmount.windows_disk_number(device) == expected


# ----------------------------------------------------------------------
def test_release_disk_reports_when_nothing_is_mounted(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")
    monkeypatch.setattr(unmount, "mounted_partitions", lambda device: [])
    assert unmount.release_disk("/dev/sdz") == ["Nessuna partizione montata su /dev/sdz."]


def test_release_disk_unmounts_every_mounted_partition(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")
    monkeypatch.setattr(unmount, "mounted_partitions", lambda device: ["/dev/sdz1", "/dev/sdz2"])
    monkeypatch.setattr(unmount, "_unmount_linux_partition", lambda part: True)
    messages = unmount.release_disk("/dev/sdz")
    assert messages == ["Smontata /dev/sdz1.", "Smontata /dev/sdz2."]


def test_release_disk_raises_when_a_partition_stays_mounted(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")
    monkeypatch.setattr(unmount, "mounted_partitions", lambda device: ["/dev/sdz1"])
    monkeypatch.setattr(unmount, "_unmount_linux_partition", lambda part: False)
    with pytest.raises(BackendError, match="/dev/sdz1"):
        unmount.release_disk("/dev/sdz")


def test_unmount_falls_back_from_udisksctl_to_umount(monkeypatch):
    attempted: list[list[str]] = []

    def run(cmd, **kwargs):
        attempted.append(cmd)
        code = 1 if cmd[0] == "udisksctl" else 0
        return subprocess.CompletedProcess(cmd, code, stdout="", stderr="")

    monkeypatch.setattr(unmount.subprocess, "run", run)
    assert unmount._unmount_linux_partition("/dev/sdz1") is True
    assert attempted[0][0] == "udisksctl"
    assert attempted[1][0] == "umount"


def test_unmount_reports_failure_when_every_tool_fails(monkeypatch):
    monkeypatch.setattr(
        unmount.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="busy"),
    )
    assert unmount._unmount_linux_partition("/dev/sdz1") is False


# ----------------------------------------------------------------------
def test_release_disk_takes_a_windows_disk_offline(monkeypatch):
    calls: list[list[str]] = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")
    monkeypatch.setattr(unmount.subprocess, "run", run)
    messages = unmount.release_disk(r"\\.\PhysicalDrive4")
    assert messages == ["Disco 4 messo offline."]
    script = calls[0][-1]
    # Read-only is cleared while the disk is still online.
    assert script.index("Set-Disk -Number 4 -IsReadOnly $false") < script.index(
        "Set-Disk -Number 4 -IsOffline $true"
    )


def test_release_disk_rejects_an_unknown_windows_device(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")
    with pytest.raises(BackendError, match="non riconosciuto"):
        unmount.release_disk("D:")


def test_release_disk_rejects_other_systems(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Darwin")
    with pytest.raises(BackendError, match="non supportato"):
        unmount.release_disk("/dev/disk2")


# ----------------------------------------------------------------------
# Windows: offline when it can be, locked volumes when it cannot (#82)
# ----------------------------------------------------------------------
E = "\\\\?\\Volume{e}\\"
F = "\\\\?\\Volume{f}\\"
NEW = "\\\\?\\Volume{new}\\"
REFUSED = (
    "Not Supported\r\nExtended information: \r\nRemovable media cannot be set to "
    "offline.\r\n\r\nActivity ID: {1234}"
)


class FakeLocks(windisk.VolumeLocks):
    def __init__(self, volumes: list[str], events: list[str]):
        super().__init__([windisk._Lock(volume, volume, 0) for volume in volumes])
        self.events = events

    def release(self):
        self.events.append("release")
        self.locks.clear()


class FakeWindows:
    """Disk 4 as Windows and Set-Disk see it, and what is done to it."""

    def __init__(
        self,
        monkeypatch,
        removable: bool = False,
        refuse: str = "",
        stays_online: bool = False,
        busy: bool = False,
    ):
        self.offline = False
        self.stuck_offline = False
        self.read_only = False
        self.stuck_read_only = False
        # What subprocess.run raises instead of running PowerShell.
        self.error: BaseException | None = None
        self.removable = removable
        self.refuse = refuse
        self.stays_online = stays_online
        self.busy = busy
        self.volumes = [E, F]
        # The volumes Windows lists once it has read the guest's table.
        self.after_refresh = [NEW]
        self.scripts: list[str] = []
        self.events: list[str] = []
        self.stop = None
        monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")
        monkeypatch.setattr(unmount.subprocess, "run", self.run)
        monkeypatch.setattr(windisk, "is_removable", lambda number: self.removable)
        monkeypatch.setattr(windisk, "is_offline", lambda number: self.offline)
        monkeypatch.setattr(windisk, "is_read_only", lambda number: self.read_only)
        monkeypatch.setattr(windisk, "lock_volumes", self.lock_volumes)
        monkeypatch.setattr(windisk, "volumes_on_disk", lambda number: list(self.volumes))
        monkeypatch.setattr(windisk, "refresh_layout", self.refresh_layout)

    def run(self, cmd, **kwargs):
        """PowerShell's exit status, as it really comes out.

        A Set-Disk with -ErrorAction Stop ends the script with 1; without it
        the script goes on, and only the last statement decides the status.
        """
        if self.error is not None:
            raise self.error
        script = cmd[-1]
        self.scripts.append(script)
        status = True
        for step in script.split("Set-Disk")[1:]:
            status = self.apply(step)
            if not status and "-ErrorAction Stop" in step:
                break
        code = 0 if status else 1
        return subprocess.CompletedProcess(
            cmd, code, stdout="", stderr=self.refuse if code else ""
        )

    def apply(self, step: str) -> bool:
        if "-IsOffline $true" in step:
            if self.refuse:
                return False
            self.offline = not self.stays_online
        elif "-IsOffline $false" in step:
            self.offline = self.stuck_offline
        elif "-IsReadOnly $false" in step:
            self.read_only = self.stuck_read_only
        return True

    def refresh_layout(self, number):
        self.events.append(f"refresh {number}")
        self.volumes = list(self.after_refresh)

    def lock_volumes(self, number, log, stop):
        self.stop = stop
        self.events.append(f"lock {number}")
        if self.busy:
            raise BackendError(
                "Windows non riesce a bloccare E: perché un programma lo sta usando."
            )
        for volume in self.volumes:
            log(f"{volume} bloccato e smontato.")
        return FakeLocks(self.volumes, self.events)


DRIVE = r"\\.\PhysicalDrive4"


def test_a_removable_stick_is_never_called_offline_its_volumes_are_locked(monkeypatch):
    windows = FakeWindows(monkeypatch, removable=True)
    messages = unmount.release_disk(DRIVE)
    assert windows.scripts == []  # Windows refuses removable media: not even asked
    assert messages == [
        "Il disco 4 è un supporto rimovibile, che Windows non mette offline: i suoi "
        "volumi vengono invece bloccati e smontati.",
        f"{E} bloccato e smontato.",
        f"{F} bloccato e smontato.",
    ]
    # Held while QEMU runs: nothing is let go before restore_disk().
    assert windows.events == ["lock 4"]
    assert unmount.restore_disk(DRIVE) == ["I volumi del disco 4 sono sbloccati."]
    # Windows reads the new table while the old volumes are still locked.
    assert windows.events == ["lock 4", "refresh 4", "release"]
    assert windows.scripts == []  # online all along: nothing to bring back
    assert unmount.restore_disk(DRIVE) == []  # and only once


def test_the_program_holds_a_sticks_locks_until_it_is_given_back(monkeypatch):
    # What VM mode asks before it ties QEMU to the program (#86).
    FakeWindows(monkeypatch, removable=True)
    assert not unmount.holds_locks(DRIVE)
    unmount.release_disk(DRIVE)
    assert unmount.holds_locks(DRIVE)
    assert not unmount.holds_locks(r"\\.\PhysicalDrive5")
    unmount.restore_disk(DRIVE)
    assert not unmount.holds_locks(DRIVE)


def test_a_disk_taken_offline_holds_no_locks(monkeypatch):
    FakeWindows(monkeypatch)
    unmount.release_disk(DRIVE)
    assert not unmount.holds_locks(DRIVE)


def test_a_linux_drive_holds_no_locks():
    assert not unmount.holds_locks("/dev/sdb")


def test_a_refused_offline_is_no_longer_reported_as_done(monkeypatch):
    # The bug of #82: the refusal was hidden by the Set-Disk after it.  The
    # stand-in exits as PowerShell does, so the old script would pass here.
    windows = FakeWindows(monkeypatch, refuse=REFUSED)
    messages = unmount.release_disk(DRIVE)
    assert "Disco 4 messo offline." not in messages
    assert messages[0] == (
        "Windows non ha messo offline il disco 4, quindi i suoi volumi vengono invece "
        "bloccati e smontati. Not Supported Extended information: Removable media "
        "cannot be set to offline. Activity ID: {1234}"
    )
    assert windows.events == ["lock 4"]
    assert "-ErrorAction Stop" in windows.scripts[0]


def test_a_disk_windows_still_lists_online_is_locked_too(monkeypatch):
    windows = FakeWindows(monkeypatch, stays_online=True)
    messages = unmount.release_disk(DRIVE)
    assert messages[0] == (
        "Windows non ha messo offline il disco 4, quindi i suoi volumi vengono invece "
        "bloccati e smontati."
    )
    assert windows.events == ["lock 4"]
    unmount.restore_disk(DRIVE)
    assert windows.events[-1] == "release"
    assert len(windows.scripts) == 1  # never offline, so never brought online


def test_a_disk_that_goes_offline_comes_back_online(monkeypatch):
    windows = FakeWindows(monkeypatch)
    assert unmount.release_disk(DRIVE) == ["Disco 4 messo offline."]
    assert windows.offline and windows.events == []
    assert unmount.restore_disk(DRIVE) == ["Disco 4 rimesso online."]
    assert not windows.offline
    # Online first: Windows clears read-only on an online disk.
    script = windows.scripts[-1]
    assert script.index("-IsOffline $false") < script.index("-IsReadOnly $false")


def test_a_disk_still_offline_after_set_disk_is_reported(monkeypatch):
    windows = FakeWindows(monkeypatch)
    unmount.release_disk(DRIVE)
    windows.stuck_offline = True  # Set-Disk says yes, Windows lists it offline
    assert unmount.restore_disk(DRIVE) == [
        "Attenzione: il disco 4 è rimasto offline. Rimettilo online da Gestione dischi."
    ]


def test_volumes_that_cannot_be_locked_stop_the_run_with_both_reasons(monkeypatch):
    windows = FakeWindows(monkeypatch, removable=True, busy=True)
    with pytest.raises(BackendError) as raised:
        unmount.release_disk(DRIVE)
    assert str(raised.value) == (
        "Il disco 4 è un supporto rimovibile, che Windows non mette offline: i suoi "
        "volumi vengono invece bloccati e smontati. Windows non riesce a bloccare E: "
        "perché un programma lo sta usando."
    )
    assert unmount._held == {}
    # Giving it back is harmless: nothing held, and the disk is online.
    assert unmount.restore_disk(DRIVE) == []
    assert windows.scripts == []


def test_the_callers_cancel_reaches_the_wait_for_a_volume(monkeypatch):
    windows = FakeWindows(monkeypatch, removable=True)
    cancel = [False]
    unmount.release_disk(DRIVE, stop=lambda: cancel[0])
    # Its own flag, not a constant: a volume busy for a moment is waited for.
    assert windows.stop() is False
    cancel[0] = True
    assert windows.stop() is True


def test_a_cancel_while_waiting_for_a_volume_holds_nothing(monkeypatch):
    FakeWindows(monkeypatch, removable=True)

    def cancelled(number, log, stop):
        raise windisk.Cancelled

    monkeypatch.setattr(windisk, "lock_volumes", cancelled)
    messages = unmount.release_disk(DRIVE, stop=lambda: True)
    assert len(messages) == 1 and "rimovibile" in messages[0]
    assert unmount._held == {}


def test_new_volumes_found_during_the_run_are_reported(monkeypatch):
    windows = FakeWindows(monkeypatch, removable=True)
    unmount.release_disk(DRIVE)
    # A USB reset made Windows read the guest's new table mid-run.
    windows.volumes = [NEW]
    messages = unmount.restore_disk(DRIVE)
    assert messages[0].startswith("Attenzione: mentre la macchina virtuale scriveva il disco 4")
    assert messages[1] == "I volumi del disco 4 sono sbloccati."
    assert windows.events[-2:] == ["refresh 4", "release"]


def test_the_guests_table_read_at_the_end_is_no_warning(monkeypatch):
    # refresh_layout() makes Windows list the guest's volumes: looked for
    # after it, they would be found after every installation.
    windows = FakeWindows(monkeypatch, removable=True)
    unmount.release_disk(DRIVE)
    assert unmount.restore_disk(DRIVE) == ["I volumi del disco 4 sono sbloccati."]
    assert windows.volumes == [NEW]


def test_volumes_windows_cannot_list_at_the_end_still_get_unlocked(monkeypatch):
    windows = FakeWindows(monkeypatch, removable=True)
    unmount.release_disk(DRIVE)

    def spanned(number):
        raise BackendError("Il volume E: è sul disco 4 e anche su un altro disco")

    monkeypatch.setattr(windisk, "volumes_on_disk", spanned)
    assert unmount.restore_disk(DRIVE) == ["I volumi del disco 4 sono sbloccati."]
    assert windows.events == ["lock 4", "refresh 4", "release"]


def test_a_set_disk_that_times_out_falls_back_to_the_locks(monkeypatch):
    windows = FakeWindows(monkeypatch)
    windows.error = subprocess.TimeoutExpired(["powershell"], 30)
    messages = unmount.release_disk(DRIVE)
    assert messages[0].startswith("Windows non ha messo offline il disco 4")
    assert "30 seconds" in messages[0]
    assert windows.events == ["lock 4"]


def test_a_second_release_lets_go_of_the_first_locks(monkeypatch):
    windows = FakeWindows(monkeypatch, removable=True)
    unmount.release_disk(DRIVE)
    unmount.release_disk(DRIVE)
    assert windows.events == ["lock 4", "release", "lock 4"]


def test_a_read_only_stick_is_made_writable_before_its_volumes_are_locked(monkeypatch):
    # The old script cleared read-only on a stick by chance; QEMU cannot write
    # a read-only disk, and the guest would only show disk errors.
    windows = FakeWindows(monkeypatch, removable=True)
    windows.read_only = True
    unmount.release_disk(DRIVE)
    assert not windows.read_only
    assert len(windows.scripts) == 1
    assert "-IsReadOnly $false" in windows.scripts[0]
    assert "-IsOffline" not in windows.scripts[0]
    assert windows.events == ["lock 4"]


def test_a_stick_that_stays_read_only_is_refused_before_anything(monkeypatch):
    windows = FakeWindows(monkeypatch, removable=True, refuse="Not Supported")
    windows.read_only = windows.stuck_read_only = True
    with pytest.raises(BackendError) as raised:
        unmount.release_disk(DRIVE)
    assert str(raised.value) == (
        "Il disco 4 è in sola lettura, e Windows non l'ha reso scrivibile: la macchina "
        "virtuale non potrebbe scriverlo. Non è stato scritto nulla."
    )
    assert windows.events == []
    assert unmount._held == {}


def test_a_blank_stick_still_gets_its_new_table_read(monkeypatch):
    windows = FakeWindows(monkeypatch, removable=True)
    windows.volumes = []
    unmount.release_disk(DRIVE)
    assert unmount.restore_disk(DRIVE) == []
    assert windows.events == ["lock 4", "refresh 4", "release"]


def test_a_disk_windows_cannot_be_asked_about_is_only_unlocked(monkeypatch):
    windows = FakeWindows(monkeypatch, removable=True)
    unmount.release_disk(DRIVE)

    def unknown(number):
        raise OSError(21, "The device is not ready")

    monkeypatch.setattr(windisk, "is_offline", unknown)
    assert unmount.restore_disk(DRIVE) == ["I volumi del disco 4 sono sbloccati."]
    assert windows.scripts == []


def test_each_set_disk_stops_on_its_own_error():
    script = unmount.set_disk_script(3, "-IsReadOnly $false", "-IsOffline $true")
    assert script.count("-ErrorAction Stop") == 2
    assert "exit 1" in script


@pytest.mark.skipif(os.name != "nt", reason="runs Windows PowerShell")
@pytest.mark.parametrize("refused", ["-IsReadOnly", "-IsOffline", ""])
def test_the_script_fails_whichever_set_disk_refuses(refused):
    """The real PowerShell, with a function standing in for Set-Disk.

    A function wins over the cmdlet of the same name, and its Write-Error
    is the same kind of error a refused Set-Disk writes: one that does not
    stop the script by itself.  No disk is touched.
    """
    stand_in = (
        "function Set-Disk { [CmdletBinding()] param([int]$Number, $IsOffline, $IsReadOnly) "
        "Write-Output \"ran $($PSBoundParameters.Keys -join ',')\"; "
        f"if ('{refused}' -and $PSBoundParameters.ContainsKey('{refused[1:]}')) "
        "{ Write-Error 'proprietà rifiutata' } }; "
    )
    # Started as _set_disk() starts it: with no console of its own, PowerShell
    # writes in the OEM code page unless the script says otherwise.
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         stand_in + unmount.set_disk_script(3, "-IsReadOnly $false", "-IsOffline $true")],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=False, timeout=60, creationflags=proc.no_window_flags(),
    )
    if not refused:
        assert result.returncode == 0, result.stderr
        assert result.stdout.count("ran ") == 2
        return
    assert result.returncode == 1
    assert "proprietà rifiutata" in result.stderr
    # A refused first step stops the second.
    assert result.stdout.count("ran ") == (1 if refused == "-IsReadOnly" else 2)


# ----------------------------------------------------------------------
# Putting the drive back
# ----------------------------------------------------------------------
def test_restore_disk_does_nothing_on_linux(monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")
    monkeypatch.setattr(unmount.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    assert unmount.restore_disk("/dev/sdz") == []
    assert calls == []


def test_restore_disk_brings_a_windows_disk_back_online(monkeypatch):
    calls: list[list[str]] = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")
    monkeypatch.setattr(unmount.subprocess, "run", run)
    assert unmount.restore_disk(r"\\.\PhysicalDrive2") == ["Disco 2 rimesso online."]
    assert "Set-Disk -Number 2 -IsOffline $false" in calls[0][-1]


def test_restore_disk_warns_instead_of_raising(monkeypatch):
    # It runs in a finally block: a failure here must not hide the real result.
    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")
    monkeypatch.setattr(
        unmount.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="denied"),
    )
    messages = unmount.restore_disk(r"\\.\PhysicalDrive2")
    assert messages and "rimasto offline" in messages[0]


def test_restore_disk_survives_a_missing_powershell(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")

    def missing(cmd, **kwargs):
        raise FileNotFoundError("powershell")

    monkeypatch.setattr(unmount.subprocess, "run", missing)
    assert unmount.restore_disk(r"\\.\PhysicalDrive2")[0].startswith("Attenzione")


def test_restore_disk_ignores_an_unknown_device(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")
    assert unmount.restore_disk("D:") == []


# ----------------------------------------------------------------------
# The messages in English (v0.5, #18).  The Italian ones are pinned by the
# tests above; these check the English source text.
# ----------------------------------------------------------------------
def test_releasing_on_linux_in_english(monkeypatch):
    i18n.install("en")
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")
    monkeypatch.setattr(unmount, "mounted_partitions", lambda device: [])
    assert unmount.release_disk("/dev/sdz") == ["No partition mounted on /dev/sdz."]
    monkeypatch.setattr(unmount, "mounted_partitions", lambda device: ["/dev/sdz1", "/dev/sdz2"])
    monkeypatch.setattr(unmount, "_unmount_linux_partition", lambda part: part.endswith("1"))
    with pytest.raises(BackendError) as raised:
        unmount.release_disk("/dev/sdz")
    assert str(raised.value) == (
        "Could not unmount /dev/sdz2. Close the programs that are using the drive "
        "and try again."
    )


def test_the_unmount_failure_in_italian_word_for_word(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Linux")
    monkeypatch.setattr(unmount, "mounted_partitions", lambda device: ["/dev/sdz1", "/dev/sdz2"])
    monkeypatch.setattr(unmount, "_unmount_linux_partition", lambda part: False)
    with pytest.raises(BackendError) as raised:
        unmount.release_disk("/dev/sdz")
    assert str(raised.value) == (
        "Impossibile smontare: /dev/sdz1, /dev/sdz2. Chiudi i programmi che stanno "
        "usando il disco e riprova."
    )


def test_windows_disks_in_english(monkeypatch):
    i18n.install("en")
    windows = FakeWindows(monkeypatch)
    assert unmount.release_disk(DRIVE) == ["Disk 4 taken offline."]
    assert unmount.restore_disk(DRIVE) == ["Disk 4 back online."]
    windows.refuse = "denied"
    assert unmount.release_disk(DRIVE)[0] == (
        "Windows did not take disk 4 offline, so its volumes are locked and dismounted "
        "instead. denied"
    )
    windows.volumes = [NEW]
    assert unmount.restore_disk(DRIVE) == [
        "Warning: while the virtual machine was writing disk 4, Windows found its new "
        "partitions and may have mounted them. If the installation reported disk "
        "errors, start it again.",
        "The volumes of disk 4 are unlocked.",
    ]
    windows.removable = True
    assert unmount.release_disk(DRIVE)[0] == (
        "Disk 4 is removable media, which Windows does not take offline: its volumes "
        "are locked and dismounted instead."
    )
    windows.offline = True
    windows.refuse = ""
    monkeypatch.setattr(
        unmount.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="denied"),
    )
    assert unmount.restore_disk(DRIVE)[-1] == (
        "Warning: disk 4 is still offline. Bring it back online from Disk Management. denied"
    )


def test_a_disk_left_offline_without_details_ends_with_no_space(monkeypatch):
    monkeypatch.setattr(unmount.platform, "system", lambda: "Windows")
    monkeypatch.setattr(
        unmount.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr=""),
    )
    assert unmount.restore_disk(r"\\.\PhysicalDrive4") == [
        "Attenzione: il disco 4 è rimasto offline. Rimettilo online da Gestione dischi."
    ]
