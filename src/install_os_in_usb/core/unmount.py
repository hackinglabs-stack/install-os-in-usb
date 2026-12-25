"""Release the target drive before handing it to an installation backend.

A drive whose partitions are still mounted cannot be repartitioned, and QEMU
refuses to open a disk that another process holds.  On Linux every partition of
the drive is unmounted.  On Windows the whole disk is taken offline when
Windows allows it; it refuses for removable media, which most USB sticks are,
and then every volume of the disk is locked and dismounted instead, and kept
locked until :func:`restore_disk` (#82).  A volume nobody has locked or
dismounted would make Windows refuse QEMU's writes into it (KB 942448).
"""

from __future__ import annotations

import json
import platform
import re
import subprocess
from collections.abc import Callable
from contextlib import suppress

from install_os_in_usb.backends.base import BackendError
from install_os_in_usb.core import proc, windisk
from install_os_in_usb.core.i18n import translate

_WINDOWS_DEVICE_RE = re.compile(r"PhysicalDrive(\d+)$", re.IGNORECASE)

# Commands are short; a stuck helper must not freeze the interface.
_TIMEOUT_S = 30

# The volumes locked by release_disk(), by disk number, until restore_disk().
_held: dict[int, windisk.VolumeLocks] = {}


def _never() -> bool:
    return False


def partitions_of(device: str) -> list[str]:
    """Return the partition device nodes of a Linux disk (empty elsewhere)."""
    if platform.system() != "Linux":
        return []
    try:
        out = subprocess.run(
            ["lsblk", "-J", "-o", "NAME,PATH,TYPE,MOUNTPOINT", device],
            capture_output=True,
            text=True,
            check=True,
            timeout=_TIMEOUT_S,
            creationflags=proc.no_window_flags(),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    try:
        tree = json.loads(out).get("blockdevices", [])
    except json.JSONDecodeError:
        return []
    found: list[str] = []

    def walk(nodes: list[dict]) -> None:
        for node in nodes:
            if node.get("type") == "part" and node.get("path"):
                found.append(node["path"])
            walk(node.get("children", []))

    walk(tree)
    return found


def mounted_partitions(device: str) -> list[str]:
    """Return the partitions of ``device`` that are currently mounted."""
    if platform.system() != "Linux":
        return []
    try:
        out = subprocess.run(
            ["lsblk", "-J", "-o", "PATH,TYPE,MOUNTPOINT", device],
            capture_output=True,
            text=True,
            check=True,
            timeout=_TIMEOUT_S,
            creationflags=proc.no_window_flags(),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    try:
        tree = json.loads(out).get("blockdevices", [])
    except json.JSONDecodeError:
        return []
    found: list[str] = []

    def walk(nodes: list[dict]) -> None:
        for node in nodes:
            # Any node: a file system can sit on the whole disk (a "superfloppy",
            # an ISO written as it is) or on LUKS/LVM inside a partition.
            if node.get("mountpoint") and node.get("path"):
                found.append(node["path"])
            walk(node.get("children", []))

    walk(tree)
    return found


def windows_disk_number(device: str) -> int | None:
    """Extract the disk number from ``\\\\.\\PhysicalDriveN``."""
    match = _WINDOWS_DEVICE_RE.search(device)
    return int(match.group(1)) if match else None


def _unmount_linux_partition(partition: str) -> bool:
    """Try udisksctl first (no password needed), then umount."""
    for command in (
        ["udisksctl", "unmount", "-b", partition],
        ["umount", partition],
    ):
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=_TIMEOUT_S,
                check=False,
                creationflags=proc.no_window_flags(),
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode == 0:
            return True
    return False


def release_disk(device: str, stop: Callable[[], bool] = _never) -> list[str]:
    """Release ``device`` and return log lines describing what was done.

    Raises :class:`BackendError` when the drive is still held afterwards.
    On Windows ``stop`` ends the wait for a volume a program is using; the
    caller then sees its own cancel, with nothing held.
    """
    system = platform.system()
    if system == "Linux":
        return _release_linux(device)
    if system == "Windows":
        return _release_windows(device, stop)
    raise BackendError(
        translate("unmount", "Unsupported operating system: {system}").format(system=system)
    )


def _release_linux(device: str) -> list[str]:
    messages: list[str] = []
    mounted = mounted_partitions(device)
    if not mounted:
        return [translate("unmount", "No partition mounted on {device}.").format(device=device)]
    failed: list[str] = []
    for partition in mounted:
        if _unmount_linux_partition(partition):
            done = translate("unmount", "Unmounted {partition}.")
            messages.append(done.format(partition=partition))
        else:
            failed.append(partition)
    if failed:
        raise BackendError(
            translate(
                "unmount",
                "Could not unmount {partitions}. Close the programs that are using "
                "the drive and try again.",
            ).format(partitions=", ".join(failed))
        )
    return messages


def set_disk_script(number: int, *settings: str) -> str:
    """PowerShell running ``Set-Disk`` once per setting, in order; a failure exits 1.

    ``powershell -Command`` reports only how its last statement went, so two
    ``Set-Disk`` in a row hid a refused first one: VM mode logged "taken
    offline" for a disk that was not (#82).  Here each call stops on its own
    error, and the catch exits 1 with the message.  The message goes out in
    UTF-8, which is how it is read: in the console's own code page, a
    Windows in Italian lost its accented letters.
    """
    steps = "; ".join(
        f"Set-Disk -Number {number} {setting} -ErrorAction Stop" for setting in settings
    )
    return (
        "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false; "
        f"try {{ {steps} }} "
        "catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }"
    )


def _set_disk(number: int, *settings: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         set_disk_script(number, *settings)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=_TIMEOUT_S,
        check=False,
        creationflags=proc.no_window_flags(),
    )


def _detail(result: subprocess.CompletedProcess[str]) -> str:
    """Windows's reason on one line: a CIM error spans several."""
    return " ".join((result.stderr or result.stdout or "").split())


def _offline_now(number: int, default: bool) -> bool:
    """What Windows says about disk ``number``; ``default`` when it cannot say."""
    try:
        return windisk.is_offline(number)
    except OSError:
        return default


def _take_offline(number: int) -> str | None:
    """Take disk ``number`` offline: ``None`` when it is, else why it is not.

    Read-only is cleared first, while the disk is online: Windows sets most
    attributes of an online disk only.  ``Set-Disk`` succeeding is not
    enough: the disk counts as offline when Windows lists it so afterwards,
    or when Windows cannot be asked.
    """
    try:
        result = _set_disk(number, "-IsReadOnly $false", "-IsOffline $true")
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    if result.returncode != 0:
        return _detail(result)
    # Set-Disk now reports its failures, so a disk Windows cannot be asked
    # about is taken at its word.
    return None if _offline_now(number, default=True) else ""


def _release_windows(device: str, stop: Callable[[], bool]) -> list[str]:
    number = windows_disk_number(device)
    if number is None:
        raise BackendError(
            translate("unmount", "Unrecognised drive name: {device}").format(device=device)
        )
    try:
        removable = windisk.is_removable(number)
    except OSError:
        removable = False  # Set-Disk and the check after it will tell
    if removable:
        reason = translate(
            "unmount",
            "Disk {number} is removable media, which Windows does not take offline: "
            "its volumes are locked and dismounted instead.",
        ).format(number=number)
    else:
        detail = _take_offline(number)
        if detail is None:
            return [translate("unmount", "Disk {number} taken offline.").format(number=number)]
        reason = translate(
            "unmount",
            "Windows did not take disk {number} offline, so its volumes are locked and "
            "dismounted instead. {detail}",
        ).format(number=number, detail=detail).strip()
    return _lock_instead(number, reason, stop)


def _read_only_now(number: int) -> bool:
    """Whether disk ``number`` has the read-only attribute; ``False`` when Windows cannot say."""
    try:
        return windisk.is_read_only(number)
    except OSError:
        return False


def _make_writable(number: int) -> None:
    """Clear the read-only attribute of a disk that stays online; refuse when it stays.

    An offline disk loses it in the same script that takes it offline.  A
    stick never goes there, and QEMU would fail every write to a read-only
    disk, which the installer inside shows as disk errors with no reason.
    """
    if not _read_only_now(number):
        return
    try:
        detail = _detail(_set_disk(number, "-IsReadOnly $false"))
    except (OSError, subprocess.SubprocessError) as exc:
        detail = str(exc)
    if _read_only_now(number):
        raise BackendError(
            translate(
                "unmount",
                "Disk {number} is read-only, and Windows did not make it writable: the "
                "virtual machine could not write it. Nothing was written. {detail}",
            ).format(number=number, detail=detail).strip()
        )


def _lock_instead(number: int, reason: str, stop: Callable[[], bool]) -> list[str]:
    """Lock every volume of disk ``number`` and keep the locks until restore_disk()."""
    previous = _held.pop(number, None)
    if previous is not None:
        previous.release()
    _make_writable(number)
    messages = [reason]
    try:
        _held[number] = windisk.lock_volumes(number, messages.append, stop=stop)
    except windisk.Cancelled:
        # lock_volumes() let go of what it had taken; the caller sees its cancel.
        return messages
    except BackendError as exc:
        raise BackendError(f"{reason} {exc}") from exc
    return messages


def holds_locks(device: str) -> bool:
    """Whether :func:`release_disk` left ``device``'s volumes locked by this program.

    Only then does the drive depend on the program staying alive until
    :func:`restore_disk`: a disk taken offline stays offline whatever
    happens to the program.
    """
    number = windows_disk_number(device)
    return number is not None and number in _held


def restore_disk(device: str) -> list[str]:
    """Undo :func:`release_disk` where the platform needs it.

    Only Windows does: a disk left offline stays invisible in Explorer after the
    installation, which looks exactly like a drive that was destroyed, and
    locked volumes stay locked until they are let go.  Linux partitions simply
    stay unmounted, which is the expected state.

    This runs in a ``finally`` block, so it reports problems instead of raising:
    a failure to tidy up must not mask the result of the installation itself.
    """
    if platform.system() != "Windows":
        return []
    number = windows_disk_number(device)
    if number is None:
        return []
    messages: list[str] = []
    locks = _held.pop(number, None)
    if locks is not None:
        messages += _unlock(number, locks)
    # A disk Windows cannot be asked about is brought online as before,
    # unless it was only its volumes that were locked: Set-Disk on a stick
    # would only fail.
    if _offline_now(number, default=locks is None):
        messages += _bring_online(number)
    return messages


def _unlock(number: int, locks: windisk.VolumeLocks) -> list[str]:
    """Let go of the volumes of disk ``number``, once Windows has read its new table."""
    messages: list[str] = []
    # Windows reads a partition table again when told to, or after a USB
    # reset of removable media.  New volumes on the disk now mean it did so
    # while the virtual machine was writing, and may have mounted them.
    with suppress(OSError, BackendError):
        if set(windisk.volumes_on_disk(number)) - locks.volumes():
            messages.append(
                translate(
                    "unmount",
                    "Warning: while the virtual machine was writing disk {number}, Windows "
                    "found its new partitions and may have mounted them. If the "
                    "installation reported disk errors, start it again.",
                ).format(number=number)
            )
    held = bool(locks.locks)
    windisk.refresh_layout(number)
    locks.release()
    if held:
        messages.append(
            translate("unmount", "The volumes of disk {number} are unlocked.").format(
                number=number
            )
        )
    return messages


def _bring_online(number: int) -> list[str]:
    try:
        result = _set_disk(number, "-IsOffline $false", "-IsReadOnly $false")
    except (OSError, subprocess.SubprocessError) as exc:
        return [
            translate("unmount", "Warning: could not bring disk {number} back online: {error}")
            .format(number=number, error=exc)
        ]
    if result.returncode != 0 or _offline_now(number, default=False):
        # "Disk Management" is the name Windows gives the tool in English.
        return [
            translate(
                "unmount",
                "Warning: disk {number} is still offline. Bring it back online from "
                "Disk Management. {detail}",
            )
            .format(number=number, detail=_detail(result))
            .strip()
        ]
    return [translate("unmount", "Disk {number} back online.").format(number=number)]
