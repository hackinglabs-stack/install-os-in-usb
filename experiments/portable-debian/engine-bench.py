"""Bench step for #78: the session engine of #80 on the Debian image of this bench.

Run by run.sh as an ordinary user, with PYTHONPATH pointing at a checkout that
contains ``install_os_in_usb.portable`` (#80). It opens ``images/system.vtoy`` on
the mounted exFAT volume with ``LinuxDisk`` and ``Session``, boots it in QEMU the
way the launcher would, and then either discards or stages the session.

It prints ``EXIT:``, ``ENGINE:`` and ``CANDIDATE:`` lines for run.sh to check.
The serial console of the session boot goes to ``--serial``.

Nothing here renames or activates an image: a staged candidate is inspected,
booted once through a second discarded session, and removed.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

from install_os_in_usb.portable.linux_disk import LinuxDisk
from install_os_in_usb.portable.qmp import QmpClient
from install_os_in_usb.portable.session import Session, State

ROOT_START = 133120 * 512  # p2 of system.vtoy, as built by run.sh


def digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as file:
        while block := file.read(1 << 20):
            sha.update(block)
    return sha.hexdigest()


def entries(folder: Path) -> str:
    """Names in the image folder other than the active image.

    exfat-fuse keeps an unlinked file that is still open as .fuse_hidden*: the
    session's own overlay while a disk is open, and briefly a removed candidate.
    Those are counted apart, after a short wait for the ones being released.
    """
    for _ in range(10):
        names = sorted(p.name for p in folder.iterdir() if p.name != "system.vtoy")
        hidden = [n for n in names if n.startswith(".fuse_hidden")]
        if not hidden:
            break
        time.sleep(0.5)
    other = [n for n in names if n not in hidden]
    return f"{' '.join(other) or 'none'} ({len(hidden)} fuse_hidden)"


def boot(args: argparse.Namespace, disk: LinuxDisk, session: Session, serial: Path) -> State:
    folder = args.work
    shutil.copyfile(args.vars, folder / "vars.fd")
    channel, peer = socket.socketpair()
    with channel, peer, (folder / "qemu.stderr").open("wb") as errors:
        client = QmpClient(channel, session)
        command = [
            "qemu-system-x86_64",
            "-machine", "q35,accel=tcg",
            "-m", "1024",
            "-smp", "2",
            "-display", "none",
            "-no-reboot",
            "-nic", "none",
            "-serial", f"file:{serial}",
            "-chardev", f"socket,id=qmp,fd={peer.fileno()}",
            "-mon", "chardev=qmp,mode=control",
            "-drive", f"if=pflash,unit=0,format=raw,readonly=on,file={args.code}",
            "-drive", f"if=pflash,unit=1,format=raw,file={folder / 'vars.fd'}",
            *disk.disk_args(),
            "-device", "virtio-blk-pci,drive=sessiondisk,bootindex=1",
            "-drive", f"file={args.control},format=raw,if=virtio,readonly=on",
        ]  # fmt: skip
        with subprocess.Popen(
            command,
            pass_fds=(*disk.pass_fds, peer.fileno()),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=errors,
        ) as process:
            peer.close()
            deadline = time.monotonic() + args.wait
            try:
                client.negotiate(timeout=30)
                if args.second_open:
                    # A second launcher on the same PC while the session runs.
                    try:
                        LinuxDisk(disk.base, args.qemu_img).close()
                        print("ENGINE: second open ALLOWED")
                    except BlockingIOError:
                        print("ENGINE: second open refused")
                    args.second_open = False
                while process.poll() is None and time.monotonic() < deadline:
                    if not client.pump(0.5):
                        break
                code = process.wait(timeout=max(1.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                code = -1
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        state = client.finish(code)
    if state is State.DECIDING:
        print("EXIT: halted")
    else:
        print(f"EXIT: {state.value} {session.interruption}")
    return state


def candidate_files(candidate: Path) -> str:
    """List /root of the candidate's root file system, read-only, without booting."""
    result = subprocess.run(
        ["debugfs", "-R", "ls /root", f"{candidate}?offset={ROOT_START}"],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )
    names = sorted(n[len("bench-") :] for n in result.stdout.split() if n.startswith("bench-"))
    return " ".join(names)


def serial_files(serial: Path) -> str:
    for line in serial.read_bytes().decode("utf-8", "replace").splitlines():
        if "BENCH: files" in line:
            return line.split("BENCH: files", 1)[1].strip()
    return "(no BENCH line)"


def fill(volume: Path, keep: int) -> Path:
    """Leave less than ``keep`` bytes free on the volume."""
    filler = volume / "filler.bin"
    space = os.statvfs(volume)
    free = space.f_bavail * space.f_frsize
    with filler.open("wb") as file:
        chunk = b"\0" * (1 << 20)
        for _ in range(max(0, free - keep) // len(chunk) + 1):
            file.write(chunk)
        file.flush()
        os.fsync(file.fileno())
    return filler


def run(args: argparse.Namespace) -> int:
    base = args.volume / "images" / "system.vtoy"
    before = digest(base)
    serial = args.work / "session.serial"
    with LinuxDisk(base, args.qemu_img) as disk:
        session = Session(disk)
        if boot(args, disk, session, serial) is not State.DECIDING:
            session.discard()
            return 1
        if args.mode == "discard":
            session.discard()
            print(f"ENGINE: {session.state.value}")
        else:
            size = base.stat().st_size
            filler = fill(args.volume, size // 2)
            try:
                session.stage_save()
                print("ENGINE: staged with no room (unexpected)")
            except OSError as error:
                if error.errno == errno.ENOSPC:
                    print(f"ENGINE: no room refused, state {session.state.value}")
            finally:
                filler.unlink()
            print(f"ENGINE: after refusal {entries(base.parent)}")
            candidate = session.stage_save()
            print(f"ENGINE: {session.state.value} {candidate.name[:9]}*")
    after = digest(base)
    print(f"ENGINE: base {'unchanged' if after == before else 'CHANGED'}")
    if args.mode == "stage":
        print(f"ENGINE: candidate {'differs' if digest(candidate) != before else 'SAME'}")
        print(f"CANDIDATE: debugfs files {candidate_files(candidate)}")
        # Boot the candidate once through a second session, then discard it.
        args.control = args.empty_control
        check = args.work / "candidate.serial"
        with LinuxDisk(candidate, args.qemu_img) as disk:
            session = Session(disk)
            boot(args, disk, session, check)
            session.discard()
        print(f"CANDIDATE: booted files {serial_files(check)}")
        candidate.unlink()
        print(f"ENGINE: base still {'unchanged' if digest(base) == before else 'CHANGED'}")
    print(f"ENGINE: leftovers {entries(base.parent)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("discard", "stage"))
    parser.add_argument("--volume", type=Path, required=True)
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--empty-control", type=Path)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--code", type=Path, required=True)
    parser.add_argument("--vars", type=Path, required=True)
    parser.add_argument("--wait", type=float, default=900)
    parser.add_argument("--second-open", action="store_true")
    args = parser.parse_args()
    args.qemu_img = Path(str(shutil.which("qemu-img"))).resolve()
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
