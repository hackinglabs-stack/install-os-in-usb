"""Opt-in Linux/OVMF integration test. No physical media, network or root.

Run with INSTALL_OS_IN_USB_QEMU_TEST=1 pytest -q tests/test_portable_qemu.py
on a host with qemu-utils and OVMF 4M including its UEFI shell.
"""

from __future__ import annotations

import os
import shutil
import socket
import struct
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from install_os_in_usb.core import fatimage
from install_os_in_usb.portable.linux_disk import LinuxDisk
from install_os_in_usb.portable.qmp import QmpClient
from install_os_in_usb.portable.session import (
    Interruption,
    Session,
    StageCancelled,
    StagePhase,
    State,
)

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or os.getenv("INSTALL_OS_IN_USB_QEMU_TEST") != "1",
    reason="Optional Linux QEMU/OVMF integration test",
)
FIRMWARE = Path("/usr/share/OVMF")
CODE = FIRMWARE / "OVMF_CODE_4M.fd"
VARS = FIRMWARE / "OVMF_VARS_4M.fd"
ROOT = (fatimage.RESERVED_SECTORS + fatimage.FAT_COUNT * fatimage.FAT_SECTORS) * fatimage.SECTOR
ENTRY = b"PROVA   TXT"
STARTUP = (
    "@echo -off\r\n"
    "fs0:\r\n"
    "if exist fs0:\\PROVA.TXT then\r\n"
    " type fs0:\\PROVA.TXT\r\n"
    "else\r\n"
    " echo CREATING\r\n"
    " echo SES-9372 > fs0:\\PROVA.TXT\r\n"
    "endif\r\n"
    "reset -s\r\n"
).encode("ascii")


def _boot(folder: Path, disk: LinuxDisk, session: Session) -> bytes:
    shutil.copyfile(VARS, folder / "vars.fd")
    channel, peer = socket.socketpair()
    with channel, peer, (folder / "qemu.stderr").open("wb") as errors:
        client = QmpClient(channel, session)
        with subprocess.Popen(
            [
                "qemu-system-x86_64",
                "-machine",
                "q35,accel=tcg",
                "-cpu",
                "max",
                "-m",
                "256",
                "-display",
                "none",
                "-serial",
                "file:serial.txt",
                "-chardev",
                f"socket,id=qmp,fd={peer.fileno()}",
                "-mon",
                "chardev=qmp,mode=control",
                "-nic",
                "none",
                "-drive",
                f"if=pflash,unit=0,format=raw,readonly=on,file={CODE}",
                "-drive",
                "if=pflash,unit=1,format=raw,file=vars.fd",
                "-device",
                "ich9-ahci,id=ahci",
                *disk.disk_args(),
                "-device",
                "ide-hd,drive=sessiondisk,bus=ahci.0,bootindex=1",
            ],
            cwd=folder,
            pass_fds=(*disk.pass_fds, peer.fileno()),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=errors,
        ) as process:
            peer.close()
            try:
                client.negotiate(timeout=10)
                code = process.wait(timeout=90)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        assert client.finish(code) == State.DECIDING, (
            client.monitor_error,
            (folder / "qemu.stderr").read_text(),
        )
    return (folder / "serial.txt").read_bytes()


def _verify_overlay(disk: LinuxDisk) -> None:
    command = [
        "qemu-io",
        "--object",
        disk._secret,
        "--image-opts",
        "-r",
        "-c",
        f"read -v {ROOT} 512",
        disk._image,
    ]
    result = subprocess.run(
        command, pass_fds=disk.pass_fds, capture_output=True, timeout=60, check=True
    )
    assert ENTRY.hex(" ").encode() in result.stdout.lower()
    with os.fdopen(os.memfd_create("different"), "w+b") as wrong:
        wrong.write(os.urandom(32).hex().encode("ascii"))
        wrong.seek(0)
        command[2] = f"secret,id=session,file=/proc/self/fd/{wrong.fileno()}"
        result = subprocess.run(
            command,
            pass_fds=(*disk.pass_fds[:2], wrong.fileno()),
            capture_output=True,
            timeout=60,
            check=False,
            env={**os.environ, "LC_ALL": "C"},
        )
        assert result.returncode and b"key" in result.stderr.lower(), result.stderr


def _check_candidate(data: bytes) -> None:
    offset = data.index(ENTRY, ROOT, ROOT + fatimage.ROOT_ENTRIES * 32)
    cluster, size = struct.unpack_from("<HI", data, offset + 26)
    start = (fatimage.DATA_START + cluster - 2) * fatimage.SECTOR
    assert b"SES-9372" in data[start : start + size].replace(b"\x00", b"")


def test_discard_save_and_reboot(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("Run this integration test as an ordinary user")
    for path in (CODE, VARS):
        if not path.is_file():
            pytest.skip(f"Missing firmware: {path}")
    for tool in ("qemu-system-x86_64", "qemu-img", "qemu-io"):
        if not shutil.which(tool):
            pytest.skip(f"Missing {tool}")
    image_tool = Path(str(shutil.which("qemu-img"))).resolve()
    base = tmp_path / "Debian, città.raw"
    original = fatimage.build_image({"STARTUP.NSH": STARTUP}, label="SESSION")
    base.write_bytes(original)

    with LinuxDisk(base, image_tool) as disk:
        session = Session(disk)
        assert b"CREATING" in _boot(tmp_path, disk, session)
        _verify_overlay(disk)
        session.discard()
    assert base.read_bytes() == original

    with LinuxDisk(base, image_tool) as disk:
        session = Session(disk)
        assert b"CREATING" in _boot(tmp_path, disk, session)

        def stop_after_copy(phase: StagePhase) -> None:
            if phase is StagePhase.VERIFYING:
                raise StageCancelled

        with pytest.raises(StageCancelled):
            session.stage_save(progress=stop_after_copy)
        assert session.state is State.DECIDING
        assert not list(tmp_path.glob(".pending-*.raw"))
        assert base.read_bytes() == original

        phases = []

        def remember_phase(phase: StagePhase) -> None:
            assert session.state is State.SAVING
            phases.append(phase)

        candidate = session.stage_save(progress=remember_phase)
        assert phases == list(StagePhase)
        assert session.state is State.STAGED
    assert base.read_bytes() == original
    _check_candidate(candidate.read_bytes())

    with LinuxDisk(candidate, image_tool) as disk:
        session = Session(disk)
        log = _boot(tmp_path, disk, session)
        assert b"SES-9372" in log and b"CREATING" not in log
        session.discard()
    assert base.read_bytes() == original


def test_qemu_acknowledges_powerdown_but_host_exit_cannot_save() -> None:
    if os.geteuid() == 0:
        pytest.skip("Run this integration test as an ordinary user")
    if not shutil.which("qemu-system-x86_64"):
        pytest.skip("Missing qemu-system-x86_64")
    host, peer = socket.socketpair()
    with host, peer:
        session = Session(Mock())
        client = QmpClient(host, session)
        with subprocess.Popen(
            [
                "qemu-system-x86_64",
                "-machine",
                "q35,accel=tcg",
                "-S",
                "-nodefaults",
                "-display",
                "none",
                "-nic",
                "none",
                "-chardev",
                f"socket,id=qmp,fd={peer.fileno()}",
                "-mon",
                "chardev=qmp,mode=control",
            ],
            pass_fds=(peer.fileno(),),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
        ) as process:
            peer.close()
            try:
                client.negotiate(timeout=10)
                client.request_shutdown()
            finally:
                process.kill()
                code = process.wait()
        assert client.finish(code) is State.INTERRUPTED
        assert session.interruption is Interruption.PROCESS_EXIT_ERROR
