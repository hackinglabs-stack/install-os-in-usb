"""Tests for disk image mode (ChromeOS Flex, FydeOS and other ready-made images).

Nothing here writes to a drive: the elevated script runs with stand-in
``dd``, ``head``, ``lsblk`` and ``blockdev`` that work on a file, and the
"drive" it checks is a loop device node that is never opened.
"""

from __future__ import annotations

import gzip
import lzma
import os
import struct
import subprocess
import zipfile
from pathlib import Path

import pytest

from install_os_in_usb.backends import image_writer as iw
from install_os_in_usb.backends import registry
from install_os_in_usb.backends.base import (
    BackendError,
    DiskIdentity,
    InstallMode,
    InstallRequest,
)
from install_os_in_usb.core import disks


def chromeos_image(size: int = 2 * 1024 * 1024, names=("STATE", "KERN-A", "ROOT-A")) -> bytes:
    """A GPT image with ChromeOS's partition names and random contents."""
    image = bytearray(os.urandom(size))
    image[:512] = bytes(512)
    header = bytearray(92)
    header[:8] = b"EFI PART"
    struct.pack_into("<QII", header, 72, 2, 128, 128)
    image[512:604] = header
    image[1024 : 1024 + 128 * 128] = bytes(128 * 128)
    for index, name in enumerate(names):
        entry = bytearray(128)
        entry[:16] = b"\x01" * 16
        encoded = name.encode("utf-16-le")
        entry[56 : 56 + len(encoded)] = encoded
        image[1024 + index * 128 : 1024 + (index + 1) * 128] = entry
    return bytes(image)


# ----------------------------------------------------------------------
# Reading the image, however it was packed
# ----------------------------------------------------------------------
@pytest.mark.parametrize("packing", ["bin", "img", "zip", "xz", "gz"])
def test_every_packing_gives_the_same_bytes(tmp_path, packing):
    data = chromeos_image()
    if packing in ("bin", "img"):
        path = tmp_path / f"image.{packing}"
        path.write_bytes(data)
        size = len(data)
    elif packing == "zip":
        path = tmp_path / "chromeos_flex.bin.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("chromeos_flex.bin", data)
        size = len(data)
    elif packing == "xz":
        path = tmp_path / "fydeos.img.xz"
        path.write_bytes(lzma.compress(data))
        size = None
    else:
        path = tmp_path / "image.img.gz"
        path.write_bytes(gzip.compress(data))
        size = None
    opened = iw.open_image(str(path))
    try:
        assert opened.stream.read() == data
        assert opened.size == size
    finally:
        opened.close()


@pytest.mark.parametrize("members", [[], ["a.bin", "b.img"], ["readme.txt"]])
def test_a_zip_needs_exactly_one_image(tmp_path, members):
    path = tmp_path / "x.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for name in members:
            archive.writestr(name, b"x")
    with pytest.raises(BackendError, match="esattamente un'immagine"):
        iw.open_image(str(path))


def test_a_zip_with_one_image_and_other_files_is_fine(tmp_path):
    path = tmp_path / "x.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("readme.txt", b"hello")
        archive.writestr("image.bin", b"disk")
    opened = iw.open_image(str(path))
    try:
        assert opened.stream.read() == b"disk"
    finally:
        opened.close()


@pytest.mark.parametrize("name", ["system.iso", "notes.txt", "image"])
def test_other_files_are_refused(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(b"x")
    with pytest.raises(BackendError):
        iw.open_image(str(path))
    assert not iw.is_image_name(str(path))


def test_a_broken_archive_is_an_error_not_a_crash(tmp_path):
    path = tmp_path / "broken.zip"
    path.write_bytes(b"PK not really")
    with pytest.raises(BackendError):
        iw.open_image(str(path))


# ----------------------------------------------------------------------
# Recognising ChromeOS
# ----------------------------------------------------------------------
def test_a_chromeos_layout_is_recognised():
    head = chromeos_image()[: 1024 * 1024]
    assert iw.gpt_partition_names(head)[:3] == ["STATE", "KERN-A", "ROOT-A"]
    assert iw.looks_like_chromeos(head)


def test_another_gpt_or_no_gpt_is_not_chromeos():
    assert not iw.looks_like_chromeos(chromeos_image(names=("EFI", "root")))
    assert iw.gpt_partition_names(os.urandom(64 * 1024)) == []
    assert iw.gpt_partition_names(b"") == []


def test_the_note_names_secure_boot_for_fydeos_only():
    assert "Secure Boot" in iw.first_boot_note(True, "/x/fydeos_v20.bin")
    assert "Secure Boot" not in iw.first_boot_note(True, "/x/chromeos_flex.bin")
    assert "ChromeOS" not in iw.first_boot_note(False, "/x/raspios.img")


# ----------------------------------------------------------------------
# Before anything is erased
# ----------------------------------------------------------------------
def disk(size: int) -> disks.Disk:
    return disks.Disk(
        device="/dev/sdz", model="Stick", size_gb=size / 1e9, removable=True, size_bytes=size
    )


def test_a_drive_smaller_than_the_image_is_refused(tmp_path):
    path = tmp_path / "image.bin"
    path.write_bytes(b"\0" * 4096)
    with pytest.raises(BackendError, match="troppo piccolo"):
        iw.check_fits(str(path), disk(4095))
    iw.check_fits(str(path), disk(4096))


def test_a_packed_image_of_unknown_size_is_not_refused(tmp_path):
    path = tmp_path / "image.img.xz"
    path.write_bytes(lzma.compress(b"\0" * 4096))
    iw.check_fits(str(path), disk(10))


def test_the_mode_is_registered_and_linux_only(monkeypatch):
    assert registry.is_available(InstallMode.IMAGE)
    monkeypatch.setattr(iw.platform, "system", lambda: "Windows")
    assert "Linux" in registry.host_problem(InstallMode.IMAGE)
    monkeypatch.setattr(iw.platform, "system", lambda: "Linux")
    assert registry.host_problem(InstallMode.IMAGE) == ""


# ----------------------------------------------------------------------
# The elevated script and the backend, with stand-in commands
# ----------------------------------------------------------------------
DISK = "/dev/loop0"
needs_block = pytest.mark.skipif(
    os.name == "nt" or not Path(DISK).is_block_device(), reason="needs the /dev/loop0 node"
)


def fakes(tmp_path: Path, *, corrupt: bool = False, disk_type: str = "disk") -> dict[str, str]:
    """dd/head/lsblk/blockdev stand-ins: the "drive" is the file $FAKE/drive."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    commands = {
        "dd": 'cat > "$FAKE/drive"; n=$(wc -c < "$FAKE/drive"); '
        'echo "0+1 records in" >&2; echo "$n bytes (x MB) copied, 0.1 s, 1 MB/s" >&2',
        "head": (
            'printf "X"; tail -c +2 "$FAKE/drive"' if corrupt else 'cat "$FAKE/drive"'
        ),
        "lsblk": f'case "$*" in *TYPE*) echo {disk_type} ;; esac',
        "blockdev": "exit 0",
        "partprobe": "exit 0",
    }
    for name, body in commands.items():
        path = bindir / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
    return {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "FAKE": str(tmp_path)}


def request(path: Path) -> InstallRequest:
    return InstallRequest(iso_path=str(path), disk_device=DISK, mode=InstallMode.IMAGE)


def run_backend(monkeypatch, tmp_path, image: Path, env: dict[str, str]):
    # The script runs in this process's environment: point it at the stand-ins.
    monkeypatch.setenv("PATH", env["PATH"])
    monkeypatch.setenv("FAKE", env["FAKE"])
    monkeypatch.setattr(iw.platform, "system", lambda: "Linux")
    monkeypatch.setattr(iw, "missing_requirements", list)
    monkeypatch.setattr(iw.unmount, "release_disk", lambda device: [f"{device} liberato."])
    monkeypatch.setattr(iw.unmount, "restore_disk", lambda device: [])
    monkeypatch.setattr(iw.disks, "ensure_unchanged", lambda device, expected: None)
    monkeypatch.setattr(iw.privileges, "elevate_command", list)
    events: list[tuple[int | None, str]] = []
    backend = iw.ImageWriterBackend()
    code = backend.run(request(image), lambda p, m: events.append((p, m)))
    return code, events


@needs_block
def test_the_image_is_written_and_checked(monkeypatch, tmp_path):
    data = chromeos_image(3 * 1024 * 1024 + 123)
    image = tmp_path / "chromeos_flex.bin.zip"
    with zipfile.ZipFile(image, "w") as archive:
        archive.writestr("chromeos_flex.bin", data)
    code, events = run_backend(monkeypatch, tmp_path, image, fakes(tmp_path))
    assert code == 0
    assert (tmp_path / "drive").read_bytes() == data
    messages = [m for _, m in events if m]
    assert any(m.startswith("Riconosciuta un'immagine ChromeOS") for m in messages)
    assert any(m.startswith("Verificato") for m in messages)
    assert events[-1] == (100, "Immagine scritta.")
    percentages = [p for p, _ in events if p is not None]
    assert percentages == sorted(percentages)


@needs_block
def test_a_drive_that_reads_back_wrong_is_an_error(monkeypatch, tmp_path):
    image = tmp_path / "image.img"
    image.write_bytes(os.urandom(1024 * 1024))
    with pytest.raises(BackendError, match="difettoso o falso"):
        run_backend(monkeypatch, tmp_path, image, fakes(tmp_path, corrupt=True))


@needs_block
def test_a_partition_is_not_written(monkeypatch, tmp_path):
    image = tmp_path / "image.img"
    image.write_bytes(os.urandom(4096))
    with pytest.raises(BackendError, match="not a whole drive"):
        run_backend(monkeypatch, tmp_path, image, fakes(tmp_path, disk_type="part"))
    assert not (tmp_path / "drive").exists()


@needs_block
def test_the_script_reports_a_failed_write(tmp_path):
    env = fakes(tmp_path)
    (tmp_path / "bin/dd").write_text(
        "#!/bin/sh\ncat >/dev/null\n"
        "echo \"dd: error writing '/dev/loop0': No space left on device\" >&2\nexit 1\n"
    )
    result = subprocess.run(
        ["sh", "-c", iw.write_script(), "sh", f"disk:{DISK}", "size:", "serial:", "cancel:"],
        input=b"data", capture_output=True, env=env, check=False,
    )
    assert result.stdout.decode().strip() == (
        "WRITE-FAILED dd: error writing '/dev/loop0': No space left on device"
    )


@needs_block
def test_a_cancelled_write_is_not_read_back(tmp_path):
    env = fakes(tmp_path)
    cancel = tmp_path / "cancel"
    cancel.write_text("")
    result = subprocess.run(
        ["sh", "-c", iw.write_script(), "sh", f"disk:{DISK}", "size:", "serial:",
         f"cancel:{cancel}"],
        input=b"data", capture_output=True, env=env, check=False,
    )
    assert result.stdout.decode().strip() == "CANCELLED"


def test_the_script_checks_the_drive_first(tmp_path):
    result = subprocess.run(
        ["sh", "-c", iw.write_script(), "sh", "disk:/dev/does-not-exist", "size:", "serial:",
         "cancel:"],
        input=b"data", capture_output=True, check=False,
    )
    assert result.stdout.decode().strip() == "The drive is no longer there: nothing was done."


def test_the_drive_identity_travels_to_the_script():
    identity = DiskIdentity(model="Stick", size_bytes=16_000_000_000, serial="ABC 1")
    assert iw.drivecheck.identity_args("/dev/sdz", identity) == [
        "disk:/dev/sdz", "size:16000000000", "serial:ABC 1"
    ]
    assert iw.drivecheck.identity_args("/dev/sdz", None) == ["disk:/dev/sdz", "size:", "serial:"]
