"""Tests for the wired-network fix VM mode applies after the virtual machine (#55).

The fix script runs here on plain directories laid out like the systems the
installers leave behind; nothing is mounted and nothing needs root.  The
mounting script is checked with stand-in ``mount``/``lvm`` commands.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from install_os_in_usb.backends import portable_network as pn
from install_os_in_usb.backends import vm
from install_os_in_usb.core import esp

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX shell scripts")

UBUNTU_SERVER_NETPLAN = """\
network:
  ethernets:
    enp0s2:
      dhcp4: true
  version: 2
"""

DEBIAN_INTERFACES = """\
# This file describes the network interfaces available on your system
source /etc/network/interfaces.d/*

auto lo
iface lo inet loopback

allow-hotplug enp0s2
iface enp0s2 inet dhcp
"""


def system(root: Path, files: dict[str, str]) -> Path:
    (root / "usr").mkdir(parents=True, exist_ok=True)
    (root / "etc").mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return root


def run_fix(root: Path) -> list[str]:
    result = subprocess.run(
        ["sh", "-c", pn.fix_script(), "sh", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.splitlines()


# ----------------------------------------------------------------------
# What the fix writes
# ----------------------------------------------------------------------
def test_ubuntu_server_gets_a_netplan_file_for_any_wired_card(tmp_path):
    root = system(tmp_path, {"etc/netplan/50-cloud-init.yaml": UBUNTU_SERVER_NETPLAN})
    out = run_fix(root)
    written = root / pn.NETPLAN_FILE
    assert written.read_text() == pn.NETPLAN_CONTENT
    # netplan warns about, and future versions refuse, readable files.
    assert stat.S_IMODE(written.stat().st_mode) == 0o600
    assert out == [
        "netplan: wrote /etc/netplan/90-install-os-in-usb.yaml: "
        "any wired card gets an address by DHCP."
    ]
    # The installer's own file is left exactly as it was.
    assert (root / "etc/netplan/50-cloud-init.yaml").read_text() == UBUNTU_SERVER_NETPLAN


def test_the_netplan_file_matches_cards_by_pattern_and_waits_for_none():
    yaml = pytest.importorskip("yaml")
    config = yaml.safe_load(pn.NETPLAN_CONTENT)["network"]
    assert config["version"] == 2
    entries = config["ethernets"].values()
    assert {entry["match"]["name"] for entry in entries} == {"en*", "eth*"}
    for entry in entries:
        assert entry["dhcp4"] is True
        # A PC with no cable plugged in must not wait for one at boot.
        assert entry["optional"] is True


def test_a_second_run_leaves_the_file_alone(tmp_path):
    root = system(tmp_path, {"etc/netplan/50-cloud-init.yaml": UBUNTU_SERVER_NETPLAN})
    run_fix(root)
    (root / pn.NETPLAN_FILE).write_text("# edited by the user\n")
    out = run_fix(root)
    assert out == ["netplan: /etc/netplan/90-install-os-in-usb.yaml is already there."]
    assert (root / pn.NETPLAN_FILE).read_text() == "# edited by the user\n"


@pytest.mark.parametrize("renderer", ["NetworkManager", '"NetworkManager"', "'NetworkManager'"])
def test_a_desktop_with_network_manager_is_not_touched(tmp_path, renderer):
    root = system(
        tmp_path,
        {"etc/netplan/01-network-manager-all.yaml": f"network:\n  version: 2\n"
         f"  renderer: {renderer}\n"},
    )
    out = run_fix(root)
    assert not (root / pn.NETPLAN_FILE).exists()
    assert out == ["netplan: NetworkManager manages every network card; nothing to change."]


def test_debian_without_a_desktop_gets_an_ifupdown_file(tmp_path):
    root = system(tmp_path, {"etc/network/interfaces": DEBIAN_INTERFACES})
    out = run_fix(root)
    written = (root / pn.IFUPDOWN_FILE).read_text()
    assert written == pn.IFUPDOWN_CONTENT
    # "auto": ifupdown expands patterns for "ifup -a" only (see the test
    # with the real ifup below).
    assert "auto /en*=install-os-in-usb-wired" in written
    assert "iface install-os-in-usb-wired inet dhcp" in written
    assert (root / "etc/network/interfaces").read_text() == DEBIAN_INTERFACES
    assert out == [
        "ifupdown: wrote /etc/network/interfaces.d/install-os-in-usb: "
        "any wired card gets an address by DHCP."
    ]


def test_the_ifupdown_file_name_is_one_source_directory_reads():
    # interfaces(5): source-directory skips names outside [a-zA-Z0-9_-].
    name = Path(pn.IFUPDOWN_FILE).name
    assert all(c.isalnum() or c in "_-" for c in name)


def test_debian_with_network_manager_is_not_touched(tmp_path):
    root = system(
        tmp_path,
        {"etc/network/interfaces": DEBIAN_INTERFACES, "usr/sbin/NetworkManager": ""},
    )
    out = run_fix(root)
    assert not (root / pn.IFUPDOWN_FILE).exists()
    assert out == [
        "ifupdown: NetworkManager manages the cards not listed there; nothing to change."
    ]


def test_an_interfaces_file_that_reads_no_directory_is_not_changed(tmp_path):
    lone = DEBIAN_INTERFACES.replace("source /etc/network/interfaces.d/*\n", "")
    root = system(tmp_path, {"etc/network/interfaces": lone})
    out = run_fix(root)
    assert not (root / pn.IFUPDOWN_FILE).exists()
    assert out == ["ifupdown: /etc/network/interfaces does not read interfaces.d; not changed."]


def test_source_directory_counts_too(tmp_path):
    other = DEBIAN_INTERFACES.replace(
        "source /etc/network/interfaces.d/*", "source-directory /etc/network/interfaces.d"
    )
    root = system(tmp_path, {"etc/network/interfaces": other})
    run_fix(root)
    assert (root / pn.IFUPDOWN_FILE).exists()


def test_netplan_wins_over_ifupdown_when_both_are_there(tmp_path):
    root = system(
        tmp_path,
        {
            "etc/netplan/50-cloud-init.yaml": UBUNTU_SERVER_NETPLAN,
            "etc/network/interfaces": DEBIAN_INTERFACES,
        },
    )
    run_fix(root)
    assert (root / pn.NETPLAN_FILE).exists()
    assert not (root / pn.IFUPDOWN_FILE).exists()


def test_a_system_with_neither_says_so(tmp_path):
    root = system(tmp_path, {})
    assert run_fix(root) == [
        "No netplan or ifupdown configuration: the system configures its cards itself."
    ]
    assert sorted(p.name for p in (root / "etc").iterdir()) == []


# ----------------------------------------------------------------------
# Finding the system
# ----------------------------------------------------------------------
def lsblk(*partitions: tuple[str, str | None]) -> str:
    return json.dumps({
        "blockdevices": [{
            "path": "/dev/sdz",
            "fstype": None,
            "type": "disk",
            "children": [
                {"path": path, "fstype": fstype, "type": "part"}
                for path, fstype in partitions
            ],
        }]
    })


def test_root_candidates_take_linux_file_systems_and_lvm():
    listing = lsblk(
        ("/dev/sdz1", "vfat"),
        ("/dev/sdz2", "ext4"),
        ("/dev/sdz3", "LVM2_member"),
        ("/dev/sdz4", "swap"),
        ("/dev/sdz5", "btrfs"),
        ("/dev/sdz6", "crypto_LUKS"),
        ("/dev/sdz7", None),
    )
    assert pn.root_candidates(listing) == [
        "fs:/dev/sdz2", "lvm:/dev/sdz3", "fs:/dev/sdz5"
    ]


def test_root_candidates_ignore_active_volumes_of_another_group():
    listing = json.dumps({"blockdevices": [{
        "path": "/dev/sdz", "type": "disk", "fstype": None, "children": [{
            "path": "/dev/sdz3", "type": "part", "fstype": "LVM2_member", "children": [
                {"path": "/dev/mapper/vg-root", "type": "lvm", "fstype": "ext4"},
            ],
        }],
    }]})
    assert pn.root_candidates(listing) == ["lvm:/dev/sdz3"]


def test_an_unreadable_listing_is_an_error():
    with pytest.raises(pn.BackendError):
        pn.root_candidates("not json")


def test_an_empty_netplan_directory_does_not_count(tmp_path):
    # Debian with netplan.io installed but configured by ifupdown.
    root = system(tmp_path, {"etc/network/interfaces": DEBIAN_INTERFACES})
    (root / "etc/netplan").mkdir()
    run_fix(root)
    assert not (root / pn.NETPLAN_FILE).exists()
    assert (root / pn.IFUPDOWN_FILE).exists()


def test_the_ifupdown_file_is_read_by_the_real_ifup(tmp_path):
    # "ifup -a" is what Debian's networking.service runs at boot; with
    # "allow-hotplug" patterns it would bring up nothing but lo.
    ifup = shutil.which("ifup") or shutil.which("ifup", path="/usr/sbin:/sbin")
    net = Path("/sys/class/net")
    cards = sorted(c.name for c in net.iterdir() if c.name.startswith(("en", "eth"))) if (
        net.is_dir()
    ) else []
    if not ifup or not cards:
        pytest.skip("needs ifupdown and a wired card")
    interfaces = tmp_path / "interfaces"
    interfaces.write_text("auto lo\niface lo inet loopback\n\n" + pn.IFUPDOWN_CONTENT)
    result = subprocess.run(
        [ifup, "-n", "-a", "-i", str(interfaces), "--state-dir", str(tmp_path)],
        capture_output=True, text=True, check=False,
    )
    said = result.stdout + result.stderr
    assert any(client in said for client in ("dhclient", "dhcpcd", "udhcpc")), said
    assert cards[0] in said


# ----------------------------------------------------------------------
# Links on the drive must not lead root into this computer's files
# ----------------------------------------------------------------------
def test_a_netplan_directory_linked_outside_is_refused(tmp_path):
    outside = tmp_path / "host-netplan"
    outside.mkdir()
    (outside / "50-cloud-init.yaml").write_text(UBUNTU_SERVER_NETPLAN)
    root = system(tmp_path / "drive", {})
    (root / "etc/netplan").symlink_to(outside)
    run_fix(root)
    assert sorted(p.name for p in outside.iterdir()) == ["50-cloud-init.yaml"]


def test_an_etc_linked_outside_is_refused(tmp_path):
    outside = tmp_path / "host-etc"
    (outside / "network").mkdir(parents=True)
    (outside / "network/interfaces").write_text(DEBIAN_INTERFACES)
    root = tmp_path / "drive"
    (root / "usr").mkdir(parents=True)
    (root / "etc").symlink_to(outside)
    run_fix(root)
    assert not (outside / "network/interfaces.d").exists()


def test_a_dangling_link_in_place_of_the_file_is_not_followed(tmp_path):
    target = tmp_path / "host-sudoers-like"
    root = system(tmp_path / "drive", {"etc/netplan/50-cloud-init.yaml": UBUNTU_SERVER_NETPLAN})
    (root / pn.NETPLAN_FILE).symlink_to(target)
    out = run_fix(root)
    assert not target.exists()
    assert out == ["netplan: /etc/netplan/90-install-os-in-usb.yaml is already there."]


def test_a_linked_netplan_file_is_not_read(tmp_path):
    # A FIFO or a host file behind a link would make grep block or read it.
    host = tmp_path / "host.yaml"
    host.write_text("network:\n  renderer: NetworkManager\n")
    root = system(tmp_path / "drive", {"etc/netplan/50-cloud-init.yaml": UBUNTU_SERVER_NETPLAN})
    (root / "etc/netplan/01-link.yaml").symlink_to(host)
    os.mkfifo(root / "etc/netplan/02-fifo.yaml")
    out = run_fix(root)
    assert out[0].startswith("netplan: wrote")


def test_a_failed_write_says_so_and_leaves_nothing_half_written(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root can write into a read-only directory")
    root = system(tmp_path, {"etc/netplan/50-cloud-init.yaml": UBUNTU_SERVER_NETPLAN})
    (root / "etc/netplan").chmod(0o555)
    try:
        out = run_fix(root)
    finally:
        (root / "etc/netplan").chmod(0o755)
    assert out == [
        "netplan: could not write /etc/netplan/90-install-os-in-usb.yaml; nothing changed."
    ]
    assert sorted(p.name for p in (root / "etc/netplan").iterdir()) == ["50-cloud-init.yaml"]


# ----------------------------------------------------------------------
# The mounting script, with stand-in commands
# ----------------------------------------------------------------------
# The script checks with "[ -b ]" that the drive and its partitions are block
# devices; loop devices exist on most Linux machines and CI runners, and the
# stand-in commands never touch them.
DISK, PART = "/dev/loop0", "/dev/loop1"
needs_block = pytest.mark.skipif(
    not (Path(DISK).is_block_device() and Path(PART).is_block_device()),
    reason="needs /dev/loop0 and /dev/loop1",
)


def fake_bin(tmp_path: Path, **commands: str) -> dict[str, str]:
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    for name, body in commands.items():
        path = bindir / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
    return {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "FAKE": str(tmp_path)}


# lsblk: the drive is 1000 bytes, serial ABC, and PART is its partition.
LSBLK = f"""case "$*" in
  *"RM,TRAN"*) echo "1 usb" ;;
  *"-dnbo SIZE"*) echo 1000 ;;
  *"-dno SERIAL"*) echo "  ABC" ;;
  *"-no PKNAME -- {PART}"*) echo loop0 ;;
  *"-no PKNAME"*) echo sda ;;
esac"""
# mount: the "file system" is the directory $FAKE/fs, copied in and back.
MOUNT = 'eval "dir=\\${$#}"; cp -a "$FAKE/fs/." "$dir/"; echo "$*" >> "$FAKE/mounts"'
UMOUNT = (
    'eval "dir=\\${$#}"; rm -rf "$FAKE/fs"; mkdir "$FAKE/fs"; cp -a "$dir/." "$FAKE/fs/"; '
    'find "$dir" -mindepth 1 -delete; echo "umount $dir" >> "$FAKE/mounts"'
)


def run_mount(env: dict[str, str], *args: str) -> list[str]:
    result = subprocess.run(
        ["sh", "-c", pn.mount_script(), "sh", pn.fix_script(), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.splitlines()


def drive(tmp_path: Path, files: dict[str, str]) -> dict[str, str]:
    system(tmp_path / "fs", files)
    return fake_bin(tmp_path, lsblk=LSBLK, mount=MOUNT, umount=UMOUNT, sync="exit 0")


IDENTITY = (f"disk:{DISK}", "size:1000", "serial:ABC")


@needs_block
def test_the_whole_run_mounts_fixes_and_unmounts(tmp_path):
    env = drive(tmp_path, {"etc/netplan/50-cloud-init.yaml": UBUNTU_SERVER_NETPLAN})
    before = set(Path("/tmp").glob("install-os-in-usb-root.*"))
    out = run_mount(env, *IDENTITY, f"fs:{PART}")
    assert out == [
        "netplan: wrote /etc/netplan/90-install-os-in-usb.yaml: "
        "any wired card gets an address by DHCP."
    ]
    assert (tmp_path / "fs" / pn.NETPLAN_FILE).read_text() == pn.NETPLAN_CONTENT
    mounts = (tmp_path / "mounts").read_text().splitlines()
    assert mounts[0].startswith(f"-o rw,nosuid,nodev,noexec -- {PART} /tmp/install-os-in-usb-root.")
    assert mounts[1].startswith("umount /tmp/install-os-in-usb-root.")
    assert set(Path("/tmp").glob("install-os-in-usb-root.*")) == before


@needs_block
def test_ubuntus_btrfs_subvolume_is_found(tmp_path):
    env = drive(tmp_path, {"@/etc/netplan/00-installer-config.yaml": UBUNTU_SERVER_NETPLAN})
    (tmp_path / "fs/usr").rmdir()
    (tmp_path / "fs/etc").rmdir()
    (tmp_path / "fs/@/usr").mkdir()
    run_mount(env, *IDENTITY, f"fs:{PART}")
    assert (tmp_path / "fs/@" / pn.NETPLAN_FILE).exists()


@needs_block
def test_a_subvolume_linked_outside_is_not_a_root(tmp_path):
    host = system(tmp_path / "host", {"etc/netplan/50-cloud-init.yaml": UBUNTU_SERVER_NETPLAN})
    env = drive(tmp_path, {})
    (tmp_path / "fs/usr").rmdir()
    (tmp_path / "fs/etc").rmdir()
    (tmp_path / "fs/@").symlink_to(host)
    out = run_mount(env, *IDENTITY, f"fs:{PART}")
    assert out == ["No installed Linux system was found on the drive."]
    assert not (host / pn.NETPLAN_FILE).exists()


@needs_block
@pytest.mark.parametrize(
    ("identity", "said"),
    [
        (("disk:/dev/sdz-gone", "size:1000", "serial:ABC"), "no longer there"),
        ((f"disk:{DISK}", "size:2000", "serial:ABC"), "another size"),
        ((f"disk:{DISK}", "size:1000", "serial:XYZ"), "another serial"),
        # The same model, size and serial, but plugged in again: the kernel
        # gave it another diskseq than the one the user confirmed.
        ((f"disk:{DISK}", "size:1000", "serial:ABC", "attach:999999999"), "unplugged or replaced"),
    ],
)
def test_a_drive_swapped_during_the_password_prompt_is_not_mounted(tmp_path, identity, said):
    env = drive(tmp_path, {"etc/netplan/50-cloud-init.yaml": UBUNTU_SERVER_NETPLAN})
    out = run_mount(env, *identity, f"fs:{PART}")
    assert said in out[0]
    assert not (tmp_path / "mounts").exists()


@needs_block
@pytest.mark.skipif(
    not Path("/sys/block/loop0/diskseq").exists(), reason="needs Linux 5.15+ diskseq"
)
def test_the_same_drive_still_attached_passes_the_diskseq_check(tmp_path):
    env = drive(tmp_path, {"etc/netplan/50-cloud-init.yaml": UBUNTU_SERVER_NETPLAN})
    seq = Path("/sys/block/loop0/diskseq").read_text().strip()
    out = run_mount(env, *IDENTITY, f"attach:{seq}", f"fs:{PART}")
    assert out[0].startswith("netplan: wrote")


@needs_block
def test_a_partition_of_another_disk_is_not_mounted(tmp_path):
    env = drive(tmp_path, {"etc/netplan/50-cloud-init.yaml": UBUNTU_SERVER_NETPLAN})
    out = run_mount(env, *IDENTITY, f"fs:{DISK}")
    assert out[0] == f"{DISK} is not on {DISK}: skipped."
    assert not (tmp_path / "mounts").exists()


@needs_block
def test_a_partition_that_does_not_mount_is_skipped(tmp_path):
    env = fake_bin(tmp_path, lsblk=LSBLK, mount="exit 32", umount="exit 0")
    assert run_mount(env, *IDENTITY, f"fs:{PART}") == [
        "No installed Linux system was found on the drive."
    ]


@needs_block
def test_lvm_without_the_tools_is_said(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for tool in ("sh", "mktemp", "rmdir", "awk", "grep", "tr", "head", "readlink"):
        found = shutil.which(tool)
        if found:
            (bindir / tool).symlink_to(found)
    env = fake_bin(tmp_path, lsblk=LSBLK)
    env["PATH"] = str(bindir)
    out = run_mount(env, *IDENTITY, f"lvm:{PART}")
    assert out == [
        "LVM tools are not installed: the drive's volume groups were not looked at.",
        "No installed Linux system was found on the drive.",
    ]


def fake_lvm(host_pvs: str, *, active: bool = False, host_fails: bool = False) -> str:
    """A stand-in lvm: the drive's group "drive-vg" has one volume, PART."""
    return f"""echo "$*" >> "$FAKE/lvm"
case "$*" in
  *"--help"*) echo "  --devices PV" ;;
  "pvs --noheadings -o vg_name,pv_name") {"exit 5" if host_fails else f"printf '{host_pvs}'"} ;;
  *"pvs --noheadings -o vg_name --devices"*) echo "  drive-vg" ;;
  *"lvs --noheadings -o lv_active"*) {"echo '  active'" if active else "echo ''"} ;;
  *"lvs --noheadings -o lv_path"*) echo "  {PART}" ;;
  *vgchange*) exit 0 ;;
esac"""


@needs_block
def test_lvm_is_activated_looked_at_and_deactivated(tmp_path):
    env = drive(tmp_path, {"etc/netplan/50-cloud-init.yaml": UBUNTU_SERVER_NETPLAN})
    fake_bin(tmp_path, lvm=fake_lvm("  hostvg /dev/sda3\\n"))
    run_mount(env, *IDENTITY, f"lvm:{PART}")
    calls = (tmp_path / "lvm").read_text().splitlines()
    assert f"vgchange -ay drive-vg --devices {PART}" in calls
    assert f"vgchange -an drive-vg --devices {PART}" in calls
    assert (tmp_path / "fs" / pn.NETPLAN_FILE).exists()


@needs_block
def test_an_already_active_group_is_left_active(tmp_path):
    env = drive(tmp_path, {"etc/netplan/50-cloud-init.yaml": UBUNTU_SERVER_NETPLAN})
    fake_bin(tmp_path, lvm=fake_lvm("", active=True))
    run_mount(env, *IDENTITY, f"lvm:{PART}")
    calls = (tmp_path / "lvm").read_text()
    assert "vgchange" not in calls


@needs_block
def test_a_volume_group_named_like_one_of_this_computer_is_left_alone(tmp_path):
    env = drive(tmp_path, {})
    fake_bin(tmp_path, lvm=fake_lvm(f"  drive-vg /dev/nvme0n1p3\\n  drive-vg {PART}\\n"))
    out = run_mount(env, *IDENTITY, f"lvm:{PART}")
    assert out[0] == (
        "This computer has a volume group called drive-vg too: the drive's was left alone."
    )
    assert "vgchange" not in (tmp_path / "lvm").read_text()


@needs_block
def test_when_this_computers_groups_cannot_be_listed_nothing_is_activated(tmp_path):
    env = drive(tmp_path, {})
    fake_bin(tmp_path, lvm=fake_lvm("", host_fails=True))
    out = run_mount(env, *IDENTITY, f"lvm:{PART}")
    assert out[0] == (
        "This computer's volume groups could not be listed: the drive's were left alone."
    )
    assert "vgchange" not in (tmp_path / "lvm").read_text()


# ----------------------------------------------------------------------
# make_network_portable and VM mode
# ----------------------------------------------------------------------
class Completed:
    def __init__(self, stdout: str = "", returncode: int = 0, stderr: str = "") -> None:
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr


def test_make_network_portable_runs_the_scripts_elevated(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(command, timeout=0):
        calls.append(command)
        if command[0] == "lsblk":
            return Completed(lsblk(("/dev/sdz1", "vfat"), ("/dev/sdz2", "ext4")))
        if command[0] == "pkexec":
            return Completed("netplan: wrote /etc/netplan/90-install-os-in-usb.yaml: x\n")
        return Completed()

    monkeypatch.setattr(pn.platform, "system", lambda: "Linux")
    monkeypatch.setattr(pn, "_run", fake_run)
    monkeypatch.setattr(pn.disks, "ensure_unchanged", lambda device, expected: None)
    monkeypatch.setattr(pn.privileges, "elevate_command", lambda cmd: ["pkexec", *cmd])
    lines = pn.make_network_portable("/dev/sdz")
    elevated = calls[-1]
    assert elevated[:4] == ["pkexec", "sh", "-c", pn.mount_script()]
    assert elevated[4:] == [
        "sh", pn.fix_script(), "disk:/dev/sdz", "size:", "serial:", "attach:", "fs:/dev/sdz2"
    ]
    assert lines[0].startswith("Rete via cavo sugli altri PC")
    assert lines[1].startswith("netplan: wrote")


def test_make_network_portable_does_nothing_off_linux(monkeypatch):
    monkeypatch.setattr(pn.platform, "system", lambda: "Windows")
    monkeypatch.setattr(pn, "_run", lambda *a, **k: pytest.fail("ran a command"))
    assert pn.make_network_portable(r"\\.\PhysicalDrive3") == []


def test_a_swapped_drive_is_not_mounted(monkeypatch):
    monkeypatch.setattr(pn.platform, "system", lambda: "Linux")
    monkeypatch.setattr(pn, "_run", lambda *a, **k: pytest.fail("ran a command"))

    def changed(device, expected):
        raise pn.BackendError("il disco è cambiato")

    monkeypatch.setattr(pn.disks, "ensure_unchanged", changed)
    lines = pn.make_network_portable("/dev/sdz", object())  # type: ignore[arg-type]
    assert "il disco è cambiato" in lines[-1]
    assert lines[-1].startswith("Attenzione")


def test_a_refused_password_is_a_warning_not_an_error(monkeypatch):
    def fake_run(command, timeout=0):
        if command[0] == "lsblk":
            return Completed(lsblk(("/dev/sdz2", "ext4")))
        if command[0] == "pkexec":
            return Completed("", 126, "Not authorized")
        return Completed()

    monkeypatch.setattr(pn.platform, "system", lambda: "Linux")
    monkeypatch.setattr(pn, "_run", fake_run)
    monkeypatch.setattr(pn.disks, "ensure_unchanged", lambda device, expected: None)
    monkeypatch.setattr(pn.privileges, "elevate_command", lambda cmd: ["pkexec", *cmd])
    lines = pn.make_network_portable("/dev/sdz")
    assert "126" in lines[-1]
    assert "Not authorized" in lines[-1]


def test_no_linux_partition_needs_no_password(monkeypatch):
    def fake_run(command, timeout=0):
        if command[0] == "lsblk":
            return Completed(lsblk(("/dev/sdz1", "vfat"), ("/dev/sdz2", "ntfs")))
        if command[0] == "pkexec":
            pytest.fail("asked for a password")
        return Completed()

    monkeypatch.setattr(pn.platform, "system", lambda: "Linux")
    monkeypatch.setattr(pn, "_run", fake_run)
    monkeypatch.setattr(pn.disks, "ensure_unchanged", lambda device, expected: None)
    monkeypatch.setattr(pn.privileges, "elevate_command", lambda cmd: ["pkexec", *cmd])
    lines = pn.make_network_portable("/dev/sdz")
    assert lines[-1] == "Nessuna partizione Linux sul disco: niente da modificare."


@pytest.mark.parametrize(
    ("host", "windows", "status", "expected"),
    [
        ("Linux", False, "ok", True),
        ("Linux", False, "failed", True),
        ("Linux", True, "ok", False),
        ("Linux", False, "missing", False),
        ("Linux", False, "no-esp", False),
        ("Windows", False, "ok", False),
    ],
)
def test_when_vm_mode_looks_at_the_network(monkeypatch, host, windows, status, expected):
    monkeypatch.setattr(vm.platform, "system", lambda: host)
    monkeypatch.setattr(vm, "looks_like_windows_iso", lambda path: windows)
    assert vm.should_fix_network("x.iso", esp.BootCheck(status)) is expected
