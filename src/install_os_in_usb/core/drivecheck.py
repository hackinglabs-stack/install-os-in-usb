"""The drive check an elevated shell script makes before it touches the drive.

The program checks the drive (:func:`disks.ensure_unchanged`) before it asks
for the password; a script that then runs as root on Linux checks again,
because the prompt can stay open for as long as the user likes and a drive
can be swapped meanwhile.  Shared by every script that writes to the drive,
so the check is the same everywhere.
"""

from __future__ import annotations

from install_os_in_usb.backends.base import DiskIdentity

# Shell code, run with ``set -u`` after ``disk``, ``size``, ``serial`` and
# ``attach`` (the kernel's ``diskseq``) are set (empty means unknown).  Prints
# one line and exits 0 when the device is not the confirmed drive - plugged in
# again, or no longer a removable or USB drive, the only
# kind the program offers - so the caller logs it and carries on; defines
# ``trim`` and ``of_drive`` ("this partition is on the drive") for the rest
# of the script.  LC_ALL=C: lsblk and dd are read by the script.
IDENTITY_CHECK = r"""export LC_ALL=C
trim() { printf '%s' "$1" | tr -d ' \t\n'; }
if [ -z "$disk" ] || [ ! -b "$disk" ]; then
  echo "The drive is no longer there: nothing was done."
  exit 0
fi
if [ -n "$size" ] && [ "$(trim "$(lsblk -dnbo SIZE -- "$disk" 2>/dev/null)")" != "$size" ]; then
  echo "$disk is not the drive that was confirmed (another size): nothing was done."
  exit 0
fi
if [ -n "$serial" ] \
    && [ "$(trim "$(lsblk -dno SERIAL -- "$disk" 2>/dev/null)")" != "$(trim "$serial")" ]; then
  echo "$disk is not the drive that was confirmed (another serial): nothing was done."
  exit 0
fi
if [ -n "$attach" ] \
    && [ "$(trim "$(cat -- "/sys/block/${disk##*/}/diskseq" 2>/dev/null)")" != "$attach" ]; then
  echo "$disk is not the drive that was confirmed (unplugged or replaced): nothing was done."
  exit 0
fi
case " $(lsblk -dnro RM,TRAN -- "$disk" 2>/dev/null) " in
  " 1 "*|*" usb "*) ;;
  *)
    echo "$disk is not a removable or USB drive: nothing was done."
    exit 0
    ;;
esac
disk_name=${disk##*/}
of_drive() {
  [ -b "$1" ] && [ "$(trim "$(lsblk -no PKNAME -- "$1" 2>/dev/null | head -n 1)")" = "$disk_name" ]
}
"""


def identity_args(device: str, expected: DiskIdentity | None) -> list[str]:
    """``disk:``, ``size:``, ``serial:`` and ``attach:`` arguments for a script
    with the check."""
    size = expected.size_bytes if expected else 0
    serial = expected.serial if expected else ""
    attach = expected.attach_id if expected else ""
    return [f"disk:{device}", f"size:{size or ''}", f"serial:{serial}", f"attach:{attach}"]
