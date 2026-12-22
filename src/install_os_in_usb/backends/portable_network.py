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
  interface patterns of interfaces(5) (``auto /en*=...``: ifupdown expands
  patterns only for ``ifup -a``, which is what runs at boot), when the main
  file sources that directory, as Debian's does.  The price of ``auto`` is
  that a PC with no cable plugged in waits for DHCP at boot.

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

import contextlib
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
# "auto", not "allow-hotplug": ifupdown expands a pattern only for "ifup -a",
# which is what starts the network at boot.
auto /en*=install-os-in-usb-wired
auto /eth*=install-os-in-usb-wired
iface install-os-in-usb-wired inet dhcp
"""

_TIMEOUT_S = 600


def fix_script() -> str:
    """Shell script that makes the wired network portable in the system at ``$1``.

    ``$1`` is the root of the installed system, a directory where one of the
    drive's file systems is mounted.  The script runs as root on the host,
    so everything on that file system is untrusted: a symbolic link in it
    points into the *host's* tree.  So the script

    * resolves the root once and refuses any directory it writes into, or
      file it reads, that resolves outside it;
    * only reads regular files, never a link, a FIFO or a device node;
    * never overwrites anything: its own file is created under a temporary
      name with ``O_EXCL`` (``set -C``), which a planted link makes fail,
      then moved into place - so a full drive leaves no half-written YAML
      that would stop netplan from configuring any card at all.

    It prints one line per decision and exits 0 unless it could not even
    resolve the root.  It runs nothing from the installed system.
    """
    return f"""set -u
root=$(readlink -f -- "$1") || exit 3
inside() {{
  real=$(readlink -f -- "$1") || return 1
  case $real in "$root"/*) return 0 ;; esac
  return 1
}}
regular() {{ [ -f "$1" ] && [ ! -L "$1" ] && inside "$1"; }}
usable_dir() {{ [ -d "$1" ] && [ ! -L "$1" ] && inside "$1"; }}
put() {{
  target=$1
  mode=$2
  if [ -L "$target" ] || [ -e "$target" ]; then
    echo "$3: /${{target#"$root"/}} is already there."
    return 0
  fi
  tmp="${{target%/*}}/.install-os-in-usb.$$"
  if ! (set -C && umask 077 && cat > "$tmp") 2>/dev/null; then
    [ -f "$tmp" ] && [ ! -L "$tmp" ] && rm -f -- "$tmp"
    echo "$3: could not write /${{target#"$root"/}}; nothing changed."
    return 1
  fi
  if ! chmod "$mode" "$tmp" || ! mv -fT -- "$tmp" "$target"; then
    rm -f -- "$tmp"
    echo "$3: could not write /${{target#"$root"/}}; nothing changed."
    return 1
  fi
  echo "$3: wrote /${{target#"$root"/}}: any wired card gets an address by DHCP."
}}
nm=0
for f in "$root/usr/sbin/NetworkManager" "$root/usr/bin/NetworkManager"; do
  if [ -e "$f" ] || [ -L "$f" ]; then nm=1; fi
done
netplan=0
nm_renderer=0
if usable_dir "$root/etc/netplan"; then
  for f in "$root"/etc/netplan/*.yaml; do
    regular "$f" || continue
    netplan=1
    if grep -qsE "renderer:[[:space:]]*[\\"']?NetworkManager" -- "$f"; then nm_renderer=1; fi
  done
fi
interfaces="$root/etc/network/interfaces"
if [ "$netplan" = 1 ]; then
  if [ "$nm_renderer" = 1 ]; then
    echo "netplan: NetworkManager manages every network card; nothing to change."
  else
    put "$root/{NETPLAN_FILE}" 600 netplan <<'INSTALL_OS_IN_USB_EOF'
{NETPLAN_CONTENT}INSTALL_OS_IN_USB_EOF
  fi
elif regular "$interfaces"; then
  if [ "$nm" = 1 ]; then
    echo "ifupdown: NetworkManager manages the cards not listed there; nothing to change."
  elif ! grep -qsE "^[[:space:]]*source(-directory)?[[:space:]].*interfaces\\.d" \\
      -- "$interfaces"; then
    echo "ifupdown: /etc/network/interfaces does not read interfaces.d; not changed."
  elif ! usable_dir "$root/etc/network"; then
    echo "ifupdown: /etc/network is not a plain directory of this system; not changed."
  else
    if [ ! -e "$root/etc/network/interfaces.d" ] && [ ! -L "$root/etc/network/interfaces.d" ]; then
      mkdir -m 755 -- "$root/etc/network/interfaces.d"
    fi
    if usable_dir "$root/etc/network/interfaces.d"; then
      put "$root/{IFUPDOWN_FILE}" 644 ifupdown <<'INSTALL_OS_IN_USB_EOF'
{IFUPDOWN_CONTENT}INSTALL_OS_IN_USB_EOF
    else
      echo "ifupdown: /etc/network/interfaces.d is not a plain directory; not changed."
    fi
  fi
else
  echo "No netplan or ifupdown configuration: the system configures its cards itself."
fi
exit 0
"""


def mount_script() -> str:
    """Shell script that finds the installed system on the drive and fixes it.

    Arguments: :func:`fix_script`, then ``disk:<device>``, ``size:<bytes>``
    and ``serial:<serial>`` (empty values mean unknown), then the
    ``fs:<partition>`` and ``lvm:<partition>`` candidates of
    :func:`root_candidates`.

    The script runs as root, after a password prompt that can take any
    time, so it checks first that the device is still the drive the user
    confirmed (size and serial), and that every candidate is a partition of
    it.  Each file system is mounted ``nosuid,nodev,noexec`` in a new
    directory under ``/tmp``, looked at for a root (``etc`` and ``usr``;
    for btrfs also the ``@`` and ``root`` subvolumes Ubuntu and Fedora use,
    never through a link), and unmounted; a trap unmounts and deactivates
    whatever is still in use if the script is interrupted.

    LVM is looked at only through the drive's own physical volumes
    (``--devices``, or a filter on LVM older than 2.03.12).  A volume group
    is activated only if it was not active and deactivated only if this
    script activated it, and one named like a group of this computer's -
    or when this computer's groups cannot be listed - is left alone:
    activating it would clash with the computer's own volumes.
    """
    return r"""set -u
fix=$1
shift
disk=
size=
serial=
pvs_of_drive=
for arg in "$@"; do
  case $arg in
    disk:*) disk=${arg#disk:} ;;
    size:*) size=${arg#size:} ;;
    serial:*) serial=${arg#serial:} ;;
    lvm:*) pvs_of_drive="$pvs_of_drive ${arg#lvm:}" ;;
  esac
done
mounted=
activated=
cleanup() {
  if [ -n "$mounted" ]; then
    umount -- "$mounted" 2>/dev/null || umount -l -- "$mounted" 2>/dev/null
    rmdir -- "$mounted" 2>/dev/null
    mounted=
  fi
  for vg in $activated; do
    lvm_drive vgchange -an "$vg" >/dev/null 2>&1
  done
  activated=
}
trap 'cleanup' EXIT
trap 'exit 1' HUP INT TERM PIPE
trim() { printf '%s' "$1" | tr -d ' \t\n'; }
if [ -z "$disk" ] || [ ! -b "$disk" ]; then
  echo "The drive is no longer there: nothing was mounted."
  exit 0
fi
if [ -n "$size" ] && [ "$(trim "$(lsblk -dnbo SIZE -- "$disk" 2>/dev/null)")" != "$size" ]; then
  echo "$disk is not the drive that was confirmed (another size): nothing was mounted."
  exit 0
fi
if [ -n "$serial" ] \
    && [ "$(trim "$(lsblk -dno SERIAL -- "$disk" 2>/dev/null)")" != "$(trim "$serial")" ]; then
  echo "$disk is not the drive that was confirmed (another serial): nothing was mounted."
  exit 0
fi
disk_name=${disk##*/}
of_drive() {
  [ -b "$1" ] && [ "$(trim "$(lsblk -no PKNAME -- "$1" 2>/dev/null | head -n 1)")" = "$disk_name" ]
}
found=0
try_root() {
  base=$(readlink -f -- "$1") || return 1
  for r in "$1" "$1/@" "$1/root" "$1/@rootfs"; do
    [ -d "$r" ] && [ ! -L "$r" ] || continue
    real=$(readlink -f -- "$r") || continue
    case $real/ in "$base"/*) ;; *) continue ;; esac
    if [ -d "$r/etc" ] && [ ! -L "$r/etc" ] && [ -d "$r/usr" ] && [ ! -L "$r/usr" ]; then
      sh -c "$fix" sh "$r"
      found=1
      return 0
    fi
  done
  return 1
}
try_fs() {
  dir=$(mktemp -d /tmp/install-os-in-usb-root.XXXXXX) || return 1
  mounted=$dir
  if mount -o rw,nosuid,nodev,noexec -- "$1" "$dir" 2>/dev/null; then
    try_root "$dir"
    sync
    if ! umount -- "$dir"; then
      echo "Could not unmount $1 from $dir."
      mounted=
      return 0
    fi
  fi
  rmdir -- "$dir" 2>/dev/null
  mounted=
  return 0
}
lvm_has_devices=0
devices_list=
filter=
lvm_drive() {
  if [ "$lvm_has_devices" = 1 ]; then
    lvm "$@" --devices "$devices_list"
  else
    lvm "$@" --config "global { use_lvmetad = 0 } devices {
      global_filter = [ $filter \"r|.*|\" ] filter = [ $filter \"r|.*|\" ] }"
  fi
}
try_lvm() {
  if ! command -v lvm >/dev/null 2>&1; then
    echo "LVM tools are not installed: the drive's volume groups were not looked at."
    return 0
  fi
  for pv in $pvs_of_drive; do
    devices_list=${devices_list:+$devices_list,}$pv
    filter="$filter \"a|^$pv\$|\","
  done
  if lvm pvs --help 2>&1 | grep -q -- '--devices'; then lvm_has_devices=1; fi
  if ! host=$(lvm pvs --noheadings -o vg_name,pv_name 2>/dev/null); then
    echo "This computer's volume groups could not be listed: the drive's were left alone."
    return 0
  fi
  for vg in $(lvm_drive pvs --noheadings -o vg_name 2>/dev/null | sort -u); do
    case $vg in *[!A-Za-z0-9+_.-]*|'') continue ;; esac
    if printf '%s\n' "$host" | awk -v vg="$vg" -v pvs=" $pvs_of_drive " '
        $1 == vg && index(pvs, " " $2 " ") == 0 { f = 1 } END { exit !f }'; then
      echo "This computer has a volume group called $vg too: the drive's was left alone."
      continue
    fi
    if ! lvm_drive lvs --noheadings -o lv_active "$vg" 2>/dev/null | grep -qw active; then
      if ! lvm_drive vgchange -ay "$vg" >/dev/null 2>&1; then
        echo "Could not activate the volume group $vg."
        continue
      fi
      activated="$activated $vg"
    fi
    for lv in $(lvm_drive lvs --noheadings -o lv_path "$vg" 2>/dev/null); do
      [ -b "$lv" ] && try_fs "$lv"
    done
    case " $activated " in
      *" $vg "*)
        lvm_drive vgchange -an "$vg" >/dev/null 2>&1 \
          || echo "Could not deactivate the volume group $vg."
        activated=$(printf '%s\n' $activated | grep -vx -- "$vg" | tr '\n' ' ')
        ;;
    esac
  done
}
for candidate in "$@"; do
  case $candidate in
    fs:*)
      part=${candidate#fs:}
      if of_drive "$part"; then try_fs "$part"; else echo "$part is not on $disk: skipped."; fi
      ;;
  esac
done
if [ -n "$pvs_of_drive" ]; then
  ok=
  for pv in $pvs_of_drive; do
    if of_drive "$pv"; then ok="$ok $pv"; else echo "$pv is not on $disk: skipped."; fi
  done
  pvs_of_drive=$ok
  [ -n "$pvs_of_drive" ] && try_lvm
fi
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
        data = json.loads(lsblk_json or "{}")
        nodes = data.get("blockdevices") if isinstance(data, dict) else None
    except json.JSONDecodeError as exc:
        raise BackendError(
            translate("portable_network", "unreadable answer from lsblk")
        ) from exc
    found: list[str] = []
    stack = [node for node in nodes or [] if isinstance(node, dict)]
    while stack:
        node = stack.pop(0)
        stack.extend(child for child in node.get("children") or [] if isinstance(child, dict))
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
        # Output from the drive's file systems need not be UTF-8.
        errors="replace",
        timeout=timeout,
        check=False,
        creationflags=proc.no_window_flags(),
    )


def make_network_portable(device: str, expected_disk: DiskIdentity | None = None) -> list[str]:
    """Look for the installed system on ``device`` and fix its wired network.

    Returns the lines for the log.  Never raises: like the boot-file check,
    this runs after the installation and must not turn a finished drive into
    an error.  Linux hosts only - Windows cannot mount the installed system.

    The drive is checked here, and again by the script after the password
    prompt (size, serial, and that every partition belongs to it): the
    prompt can wait for as long as the user likes.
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
        # Best effort: udev may still be creating the partitions' nodes.
        with contextlib.suppress(OSError, subprocess.SubprocessError):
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
        size = expected_disk.size_bytes if expected_disk else 0
        serial = expected_disk.serial if expected_disk else ""
        identity = [f"disk:{device}", f"size:{size or ''}", f"serial:{serial}"]
        command = privileges.elevate_command(
            ["sh", "-c", mount_script(), "sh", fix_script(), *identity, *candidates]
        )
        result = _run(command)
    except Exception as exc:  # never turn a finished drive into an error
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
    if result.returncode == 0:
        lines.extend(line for line in (result.stderr or "").splitlines() if line.strip())
    else:
        detail = (result.stderr or "").strip()
        lines.append(
            translate(
                "portable_network",
                "Warning: the network configuration was not checked (code {code}). {detail}",
            ).format(code=result.returncode, detail=detail).rstrip()
        )
    return lines
