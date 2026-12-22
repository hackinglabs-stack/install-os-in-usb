"""Tests for the wired-network fix VM mode applies after the virtual machine (#55).

The fix script runs here on plain directories laid out like the systems the
installers leave behind; nothing is mounted and nothing needs root.  The
mounting script is checked with stand-in ``mount``/``lvm`` commands.
"""

from __future__ import annotations

import json
import os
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
    assert "allow-hotplug /en*=install-os-in-usb-wired" in written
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


def fake_bin(tmp_path: Path, **commands: str) -> dict[str, str]:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in commands.items():
        path = bindir / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
    return {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"}


def run_mount(env: dict[str, str], *candidates: str) -> list[str]:
    result = subprocess.run(
        ["sh", "-c", pn.mount_script(), "sh", pn.fix_script(), *candidates],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.splitlines()


def test_a_partition_that_does_not_mount_is_skipped(tmp_path):
    env = fake_bin(tmp_path, mount="exit 32", umount="exit 0")
    assert run_mount(env, "fs:/dev/sdz2") == [
        "No installed Linux system was found on the drive."
    ]


def test_lvm_without_the_tools_is_said(tmp_path):
    # PATH without lvm: the stand-in directory only, plus the shell's basics.
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for tool in ("sh", "mktemp", "rmdir", "awk", "grep"):
        found = subprocess.run(
            ["sh", "-c", f"command -v {tool}"], capture_output=True, text=True, check=False
        ).stdout.strip()
        if found:
            (bindir / tool).symlink_to(found)
    env = {**os.environ, "PATH": str(bindir)}
    out = run_mount(env, "lvm:/dev/sdz3")
    assert out == [
        "LVM tools are not installed: /dev/sdz3 not looked at.",
        "No installed Linux system was found on the drive.",
    ]


def test_a_volume_group_named_like_one_of_this_computer_is_left_alone(tmp_path):
    # "pvs" for the drive answers "ubuntu-vg"; unrestricted, this computer
    # has a "ubuntu-vg" of its own on /dev/nvme0n1p3.
    env = fake_bin(
        tmp_path,
        lvm="""case "$*" in
  *"pvs --noheadings -o vg_name,pv_name"*)
    echo "  ubuntu-vg /dev/nvme0n1p3"
    echo "  ubuntu-vg /dev/sdz3" ;;
  *"pvs --noheadings -o vg_name"*) echo "  ubuntu-vg" ;;
  *vgchange*) echo "vgchange called" >&2; exit 1 ;;
esac""",
    )
    out = run_mount(env, "lvm:/dev/sdz3")
    assert out == [
        "This computer has a volume group called ubuntu-vg too: the drive's was left alone.",
        "No installed Linux system was found on the drive.",
    ]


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
    assert elevated[4:] == ["sh", pn.fix_script(), "fs:/dev/sdz2"]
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
