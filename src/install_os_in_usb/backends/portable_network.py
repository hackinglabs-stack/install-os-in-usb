"""Wired network on any PC for a Linux system installed in VM mode (#55).

A distribution's installer that runs inside the virtual machine sees one
network card, QEMU's virtio card, and some installers write the network
configuration for that card *by its name* (``enp0s2``):

* Ubuntu Server's installer writes ``/etc/netplan/50-cloud-init.yaml`` with
  an ``ethernets: enp0s2: dhcp4: true`` entry and no ``match``, so on a PC
  whose card is called ``enp3s0`` nothing configures it (Launchpad bugs
  1882162 and 2066886 describe the same thing for a renamed card);
* Debian's installer, when no desktop is installed, writes
  ``allow-hotplug enp0s2`` / ``iface enp0s2 inet dhcp`` in
  ``/etc/network/interfaces``, with the same result.

A system where NetworkManager manages the cards (Ubuntu Desktop, Debian with
a desktop, Fedora) configures any card it finds and needs nothing.

After the virtual machine closes, on a Linux host, VM mode looks for the
installed system on the drive and, only where the network is configured by
name and NetworkManager is not in charge, *adds* one file that brings up any
wired card with DHCP:

* netplan: ``/etc/netplan/90-install-os-in-usb.yaml``, matching ``en*`` and
  ``eth*``, ``optional: true`` so that a PC without a cable does not wait for
  one at boot;
* ifupdown: ``/etc/network/interfaces.d/install-os-in-usb``, with the
  interface patterns of interfaces(5) (``allow-hotplug /en*=...``), when the
  main file sources that directory, as Debian's does.

Nothing is changed or removed: the installer's own entry for the virtual
card stays, and is the one used if the drive is ever started in a virtual
machine again.  Wi-Fi is not touched - it needs the network's name and
password, and on Debian a firmware package the installer did not add.

The scripts' own messages are English and not in the catalog, like the
messages of offline mode's scripts: they reach the log under a translated
heading.  The work needs root (the files belong to root, and the partition
is mounted read-write), so it runs through :func:`privileges.elevate_command`
- one more password prompt on a desktop where the program is not root.
"""

from __future__ import annotations

import json
import platform
import subprocess

from install_os_in_usb.backends.base import BackendError
from install_os_in_usb.core import disks, privileges, proc
from install_os_in_usb.core.disks import DiskIdentity
from install_os_in_usb.core.i18n import translate

# The file systems an installed Linux root can be on, as lsblk names them,
# and the LVM physical volume (Ubuntu Server's guided layout puts the root
# on LVM).  Anything else - vfat (the ESP), swap, LUKS - is not looked at.
ROOT_FILESYSTEMS = frozenset({"ext4", "ext3", "ext2", "xfs", "btrfs", "f2fs"})
LVM_MEMBER = "LVM2_member"

NETPLAN_FILE = "etc/netplan/90-install-os-in-usb.yaml"
IFUPDOWN_FILE = "etc/network/interfaces.d/install-os-in-usb"

NETPLAN_CONTENT = """\
# Written by Install OS in USB (virtual machine mode).
# The installer ran in a virtual machine and configured its network card by
# name; this brings up any wired card on the PCs the drive is started on.
network:
  version: 2
  ethernets:
    install-os-in-usb-en:
      match:
        name: "en*"
      dhcp4: true
      dhcp6: true
      optional: true
    install-os-in-usb-eth:
      match:
        name: "eth*"
      dhcp4: true
      dhcp6: true
      optional: true
"""

IFUPDOWN_CONTENT = """\
# Written by Install OS in USB (virtual machine mode).
# The installer ran in a virtual machine and configured its network card by
# name; this brings up any wired card on the PCs the drive is started on.
allow-hotplug /en*=install-os-in-usb-wired
allow-hotplug /eth*=install-os-in-usb-wired
iface install-os-in-usb-wired inet dhcp
"""

_TIMEOUT_S = 600


def fix_script() -> str:
    """Shell script that makes the wired network portable in the system at ``$1``.

    ``$1`` is the root of the installed system (a mounted directory).  The
    script only ever creates its own two files, never overwrites one that is
    there (a second run says so and leaves it), and prints one line per
    decision.  It runs on the host, not inside the installed system, so it
    needs nothing from it.
    """
    return f"""set -u
root=$1
did=0
nm=0
for f in "$root/usr/sbin/NetworkManager" "$root/usr/bin/NetworkManager"; do
  if [ -e "$f" ]; then nm=1; fi
done
if [ -d "$root/etc/netplan" ]; then
  if grep -qsE "renderer:[[:space:]]*[\\"']?NetworkManager" "$root"/etc/netplan/*.yaml; then
    echo "netplan: NetworkManager manages every network card; nothing to change."
  elif [ -e "$root/{NETPLAN_FILE}" ]; then
    echo "netplan: /{NETPLAN_FILE} is already there."
    did=1
  else
    (umask 077 && cat > "$root/{NETPLAN_FILE}" <<'INSTALL_OS_IN_USB_EOF'
{NETPLAN_CONTENT}INSTALL_OS_IN_USB_EOF
    ) || exit 3
    chmod 600 "$root/{NETPLAN_FILE}"
    echo "netplan: wrote /{NETPLAN_FILE}: any wired card gets an address by DHCP."
    did=1
  fi
fi
if [ -f "$root/etc/network/interfaces" ] && [ "$did" = 0 ]; then
  if [ "$nm" = 1 ]; then
    echo "ifupdown: NetworkManager manages the cards not listed there; nothing to change."
  elif ! grep -qsE "^[[:space:]]*source(-directory)?[[:space:]].*interfaces\\.d" \\
      "$root/etc/network/interfaces"; then
    echo "ifupdown: /etc/network/interfaces does not read interfaces.d; not changed."
  elif [ -e "$root/{IFUPDOWN_FILE}" ]; then
    echo "ifupdown: /{IFUPDOWN_FILE} is already there."
    did=1
  else
    mkdir -p "$root/etc/network/interfaces.d" || exit 3
    cat > "$root/{IFUPDOWN_FILE}" <<'INSTALL_OS_IN_USB_EOF' || exit 3
{IFUPDOWN_CONTENT}INSTALL_OS_IN_USB_EOF
    chmod 644 "$root/{IFUPDOWN_FILE}"
    echo "ifupdown: wrote /{IFUPDOWN_FILE}: any wired card gets an address by DHCP."
    did=1
  fi
fi
if [ "$did" = 0 ] && [ ! -d "$root/etc/netplan" ] && [ ! -f "$root/etc/network/interfaces" ]; then
  echo "No netplan or ifupdown configuration: the system configures its cards itself."
fi
exit 0
"""


def mount_script() -> str:
    """Shell script that finds the installed system and runs ``$1`` on it.

    ``$1`` is :func:`fix_script`; every further argument is ``fs:<partition>``
    or ``lvm:<partition>`` from :func:`root_candidates`.  Each file system is
    mounted read-write in a new directory under ``/tmp``, looked at for a
    root (``etc`` and ``usr``; for btrfs also the ``@`` and ``root``
    subvolumes Ubuntu and Fedora use), and unmounted again whatever
    happened.

    An LVM volume group is looked at only through the drive's own partition
    (``--devices``, or a filter on LVM older than 2.03.12), is activated only
    if it was not active, and is deactivated again only if this script
    activated it.  A volume group with the same name as one of this
    computer's is left alone: activating it would clash with the computer's
    own volumes.
    """
    return r"""set -u
fix=$1
shift
found=0
try_root() {
  for r in "$1" "$1/@" "$1/root" "$1/@rootfs"; do
    if [ -d "$r/etc" ] && [ -d "$r/usr" ]; then
      sh -c "$fix" sh "$r"
      found=1
      return 0
    fi
  done
  return 1
}
try_fs() {
  dir=$(mktemp -d /tmp/install-os-in-usb-root.XXXXXX) || return 1
  if mount -o rw "$1" "$dir" 2>/dev/null; then
    try_root "$dir"
    sync
    umount "$dir" || echo "Could not unmount $1 from $dir."
  fi
  rmdir "$dir" 2>/dev/null
  return 0
}
lvm_only() {
  pv=$1
  shift
  lvm "$@" --devices "$pv" 2>/dev/null \
    || lvm "$@" --config "devices { filter = [ \"a|^$pv\$|\", \"r|.*|\" ] }" 2>/dev/null
}
try_lvm() {
  pv=$1
  if ! command -v lvm >/dev/null 2>&1; then
    echo "LVM tools are not installed: $pv not looked at."
    return 0
  fi
  for vg in $(lvm_only "$pv" pvs --noheadings -o vg_name); do
    if lvm pvs --noheadings -o vg_name,pv_name 2>/dev/null \
        | awk -v vg="$vg" -v pv="$pv" '$1 == vg && $2 != pv { f = 1 } END { exit !f }'; then
      echo "This computer has a volume group called $vg too: the drive's was left alone."
      continue
    fi
    activated=0
    if ! lvm_only "$pv" lvs --noheadings -o lv_active "$vg" | grep -qw active; then
      if ! lvm_only "$pv" vgchange -ay "$vg" >/dev/null; then
        echo "Could not activate the volume group $vg."
        continue
      fi
      activated=1
    fi
    for lv in $(lvm_only "$pv" lvs --noheadings -o lv_path "$vg"); do
      try_fs "$lv"
    done
    if [ "$activated" = 1 ]; then
      lvm_only "$pv" vgchange -an "$vg" >/dev/null \
        || echo "Could not deactivate the volume group $vg."
    fi
  done
}
for candidate in "$@"; do
  case $candidate in
    fs:*) try_fs "${candidate#fs:}" ;;
    lvm:*) try_lvm "${candidate#lvm:}" ;;
  esac
done
if [ "$found" = 0 ]; then
  echo "No installed Linux system was found on the drive."
fi
exit 0
"""


def root_candidates(lsblk_json: str) -> list[str]:
    """``fs:``/``lvm:`` arguments for :func:`mount_script`, from ``lsblk -J``.

    Only partitions (``TYPE part``) are taken: the drive's own volumes, not
    the volumes of a volume group that happens to be active.
    """
    try:
        nodes = json.loads(lsblk_json or "{}").get("blockdevices", [])
    except json.JSONDecodeError as exc:
        raise BackendError(
            translate("portable_network", "unreadable answer from lsblk")
        ) from exc
    found: list[str] = []
    stack = list(nodes)
    while stack:
        node = stack.pop(0)
        stack.extend(node.get("children") or [])
        path = node.get("path")
        if node.get("type") != "part" or not path:
            continue
        fstype = node.get("fstype") or ""
        if fstype in ROOT_FILESYSTEMS:
            found.append(f"fs:{path}")
        elif fstype == LVM_MEMBER:
            found.append(f"lvm:{path}")
    return found


def _run(command: list[str], timeout: float = _TIMEOUT_S) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        creationflags=proc.no_window_flags(),
    )


def make_network_portable(device: str, expected_disk: DiskIdentity | None = None) -> list[str]:
    """Look for the installed system on ``device`` and fix its wired network.

    Returns the lines for the log.  Never raises: like the boot-file check,
    this runs after the installation and must not turn a finished drive into
    an error.  Linux hosts only - Windows cannot mount the installed system.
    """
    if platform.system() != "Linux":
        return []
    heading = translate(
        "portable_network",
        "Wired network on other PCs: looking for the installed system on the drive "
        "(the system may ask for your password)…",
    )
    try:
        # The virtual machine can run for hours: a drive swapped meanwhile
        # must not get a partition mounted read-write.
        disks.ensure_unchanged(device, expected_disk)
        _run(["udevadm", "settle"], timeout=60)
        listing = _run(["lsblk", "-J", "-o", "PATH,FSTYPE,TYPE", device], timeout=60)
        if listing.returncode != 0:
            detail = (listing.stderr or listing.stdout or "").strip()
            raise BackendError(
                translate("portable_network", "lsblk could not read {device}: {detail}").format(
                    device=device, detail=detail
                )
            )
        candidates = root_candidates(listing.stdout)
        if not candidates:
            return [
                heading,
                translate(
                    "portable_network",
                    "No Linux partition on the drive: nothing to change.",
                ),
            ]
        command = privileges.elevate_command(
            ["sh", "-c", mount_script(), "sh", fix_script(), *candidates]
        )
        result = _run(command)
    except (OSError, subprocess.SubprocessError, BackendError) as exc:
        return [
            heading,
            translate(
                "portable_network",
                "Warning: the network configuration was not checked ({error}). If the "
                "drive has no wired network on another PC, see issue #55.",
            ).format(error=exc),
        ]
    lines = [heading]
    output = [line for line in (result.stdout or "").splitlines() if line.strip()]
    lines.extend(output)
    if result.returncode != 0:
        detail = (result.stderr or "").strip()
        lines.append(
            translate(
                "portable_network",
                "Warning: the network configuration was not checked (code {code}). {detail}",
            ).format(code=result.returncode, detail=detail).rstrip()
        )
    return lines
