"""Tests for disk image mode (ChromeOS Flex, FydeOS and other ready-made images).

Nothing here writes to a drive: the elevated script runs with stand-in
``dd``, ``head``, ``lsblk`` and ``blockdev`` that work on a file, and the
"drive" it checks is a loop device node that is never opened.
"""

from __future__ import annotations

import gzip
import lzma
import os
import stat
import struct
import subprocess
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from install_os_in_usb.backends import image_writer as iw
from install_os_in_usb.backends import registry
from install_os_in_usb.backends.base import (
    BackendError,
    DiskIdentity,
    InstallMode,
    InstallRequest,
    ResultDetail,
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
        size = len(data)  # read from the .xz index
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


@pytest.mark.parametrize(
    ("needed", "capacity", "said"),
    [
        (8_053_063_680, 8_004_304_896, "richiede 8,1 GB, il disco ha 8 GB"),
        (8_000_000_001, 7_999_999_999, "richiede 8,1 GB, il disco ha 7,9 GB"),
        (16_000_000_000, 15_931_539_456, "richiede 16 GB, il disco ha 15,9 GB"),
    ],
)
def test_too_small_never_says_the_image_needs_what_the_drive_has(needed, capacity, said):
    assert said in str(iw._too_small("/dev/sdz", needed, capacity))


def test_a_drive_smaller_than_the_image_is_refused(tmp_path):
    path = tmp_path / "image.bin"
    path.write_bytes(b"\0" * 4096)
    with pytest.raises(BackendError, match="troppo piccolo"):
        iw.check_fits(str(path), disk(4095))
    iw.check_fits(str(path), disk(4096))


def test_a_packed_image_of_unknown_size_is_not_refused(tmp_path):
    path = tmp_path / "image.img.gz"
    path.write_bytes(gzip.compress(b"\0" * 4096))
    iw.check_fits(str(path), disk(10))


def test_the_mode_runs_on_linux_and_on_windows_as_administrator(monkeypatch):
    assert registry.is_available(InstallMode.IMAGE)
    monkeypatch.setattr(iw.platform, "system", lambda: "Linux")
    assert registry.host_problem(InstallMode.IMAGE) == ""
    monkeypatch.setattr(iw.platform, "system", lambda: "Windows")
    monkeypatch.setattr(iw.privileges, "is_elevated", lambda: True)
    assert registry.host_problem(InstallMode.IMAGE) == ""
    monkeypatch.setattr(iw.privileges, "is_elevated", lambda: False)
    assert "amministratore" in registry.host_problem(InstallMode.IMAGE)
    monkeypatch.setattr(iw.platform, "system", lambda: "Darwin")
    assert "Windows" in registry.host_problem(InstallMode.IMAGE)


def test_on_windows_the_only_requirement_is_administrator_rights(monkeypatch):
    monkeypatch.setattr(iw.platform, "system", lambda: "Windows")
    monkeypatch.setattr(iw.privileges, "is_elevated", lambda: False)
    (requirement,) = iw.check_requirements()
    assert not requirement.found and requirement.detail
    assert iw.missing_requirements() == [requirement]
    monkeypatch.setattr(iw.privileges, "is_elevated", lambda: True)
    assert iw.missing_requirements() == []


# ----------------------------------------------------------------------
# The elevated script and the backend, with stand-in commands
# ----------------------------------------------------------------------
@pytest.fixture
def drive_node(tmp_path) -> str:
    """A block device node the script accepts as "the drive" but cannot write.

    As root: a node with a major number reserved for local use (240), which
    no driver serves, so any real open fails.  Otherwise /dev/loop0, which an
    unprivileged user cannot open for writing.  The stand-in dd never opens
    it either; tests also check the stand-ins were the ones used.
    """
    if os.name == "nt":
        pytest.skip("POSIX shell scripts")
    if os.geteuid() == 0:
        node = tmp_path / "sdfake"
        os.mknod(node, 0o600 | stat.S_IFBLK, os.makedev(240, 0))
        return str(node)
    if Path("/dev/loop0").is_block_device():
        return "/dev/loop0"
    pytest.skip("needs a block device node")


def fakes(
    tmp_path: Path,
    *,
    corrupt: bool = False,
    disk_type: str = "disk",
    mounted: str = "",
    rm_tran: str = "1 usb",
) -> dict[str, str]:
    """dd/head/lsblk/blockdev stand-ins: the "drive" is the file $FAKE/drive."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    read_back = 'printf "X"; tail -c +2 "$FAKE/drive"' if corrupt else 'cat "$FAKE/drive"'
    commands = {
        "dd": f"""case "$*" in
  *of=*) cat > "$FAKE/drive"; n=$(wc -c < "$FAKE/drive")
         echo "0+1 records in" >&2; echo "$n bytes (x MB) copied, 0.1 s, 1 MB/s" >&2 ;;
  *if=*) {read_back} ;;
esac""",
        "head": read_back,
        "lsblk": f"""case "$*" in
  *TYPE*) echo {disk_type} ;;
  *MOUNTPOINT*) printf '%s\\n' "{mounted}" ;;
  *RM,TRAN*) echo "{rm_tran}" ;;
esac""",
        "blockdev": "exit 0",
        "partprobe": "exit 0",
    }
    for name, body in commands.items():
        path = bindir / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
    return {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "FAKE": str(tmp_path)}


def run_backend(monkeypatch, tmp_path, image: Path, env: dict[str, str], device: str, **kw):
    # The script runs in this process's environment: point it at the stand-ins.
    monkeypatch.setenv("PATH", env["PATH"])
    monkeypatch.setenv("FAKE", env["FAKE"])
    monkeypatch.setattr(iw.platform, "system", lambda: "Linux")
    monkeypatch.setattr(iw, "missing_requirements", list)
    monkeypatch.setattr(iw.unmount, "release_disk", lambda d: [f"{d} liberato."])
    monkeypatch.setattr(iw.unmount, "restore_disk", lambda d: [])
    monkeypatch.setattr(iw.disks, "ensure_unchanged", lambda d, expected: None)
    monkeypatch.setattr(iw.privileges, "elevate_command", list)
    events: list[tuple[int | None, str]] = []
    backend = kw.get("backend") or iw.ImageWriterBackend()
    request = InstallRequest(iso_path=str(image), disk_device=device, mode=InstallMode.IMAGE)
    code = backend.run(request, lambda p, m: events.append((p, m)))
    return code, events


def zipped(tmp_path: Path, data: bytes) -> Path:
    image = tmp_path / "chromeos_flex.bin.zip"
    with zipfile.ZipFile(image, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("chromeos_flex.bin", data)
    return image


def test_the_image_is_written_and_checked(monkeypatch, tmp_path, drive_node):
    data = chromeos_image(3 * 1024 * 1024 + 512)
    code, events = run_backend(
        monkeypatch, tmp_path, zipped(tmp_path, data), fakes(tmp_path), drive_node
    )
    assert code == 0
    assert (tmp_path / "drive").read_bytes() == data  # the stand-in dd was used
    messages = [m for _, m in events if m]
    assert any(m.startswith("Riconosciuta un'immagine ChromeOS") for m in messages)
    details = [m for m in messages if isinstance(m, ResultDetail)]
    assert any(m.startswith("Verificato") and "SHA-256" in m for m in details)
    assert any(m.startswith("Immagine ChromeOS:") for m in details)
    assert events[-1] == (100, "Immagine scritta.")
    percentages = [p for p, _ in events if p is not None]
    assert percentages == sorted(percentages)


def test_an_odd_sized_image_is_read_back_too(monkeypatch, tmp_path, drive_node):
    image = tmp_path / "odd.img"
    image.write_bytes(os.urandom(1000))
    code, events = run_backend(monkeypatch, tmp_path, image, fakes(tmp_path), drive_node)
    assert code == 0
    assert events[-1] == (100, "Immagine scritta.")


def test_a_drive_that_reads_back_wrong_is_an_error(monkeypatch, tmp_path, drive_node):
    image = tmp_path / "image.img"
    image.write_bytes(os.urandom(1024 * 1024))
    with pytest.raises(BackendError, match="difettoso o falso"):
        run_backend(monkeypatch, tmp_path, image, fakes(tmp_path, corrupt=True), drive_node)


@pytest.mark.parametrize(
    ("options", "said"),
    [
        ({"disk_type": "part"}, "not a whole drive"),
        ({"mounted": "/media/mario/STICK"}, "still in use"),
        ({"rm_tran": "0 sata"}, "not a removable or USB drive"),
    ],
)
def test_the_script_refuses_before_writing(monkeypatch, tmp_path, drive_node, options, said):
    image = tmp_path / "image.img"
    image.write_bytes(os.urandom(4096))
    with pytest.raises(BackendError, match=said):
        run_backend(monkeypatch, tmp_path, image, fakes(tmp_path, **options), drive_node)
    assert not (tmp_path / "drive").exists()


def test_a_corrupt_archive_stops_the_script_and_leaves_nothing_running(
    monkeypatch, tmp_path, drive_node
):
    data = os.urandom(3 * 1024 * 1024)
    image = zipped(tmp_path, data)
    raw = bytearray(image.read_bytes())
    # Damage the middle of the compressed data, past the first chunk read.
    middle = len(raw) // 2
    raw[middle : middle + 64] = bytes(64)
    image.write_bytes(bytes(raw))
    backend = iw.ImageWriterBackend()
    with pytest.raises(BackendError):
        run_backend(monkeypatch, tmp_path, image, fakes(tmp_path), drive_node, backend=backend)
    # The script was told to stop before reading back, and was waited for.
    assert backend.cancelled


def test_cancel_before_the_password_writes_nothing(tmp_path, drive_node):
    env = fakes(tmp_path)
    cancel = tmp_path / "cancel"
    cancel.write_text("")
    result = subprocess.run(
        ["sh", "-c", iw.write_script(), "sh", f"disk:{drive_node}", "size:", "serial:",
         f"cancel:{cancel}"],
        input=b"data", capture_output=True, env=env, check=False,
    )
    assert result.stdout.decode().strip() == "CANCELLED"
    assert not (tmp_path / "drive").exists()


def test_a_write_verified_after_cancel_stays_verified(monkeypatch, tmp_path, drive_node):
    class LateCancel(iw.ImageWriterBackend):
        def _finish(self, *args, **kwargs):
            self._cancelled = True  # pressed while the drive was read back
            return super()._finish(*args, **kwargs)

    image = tmp_path / "image.img"
    image.write_bytes(os.urandom(8192))
    _, events = run_backend(
        monkeypatch, tmp_path, image, fakes(tmp_path), drive_node, backend=LateCancel()
    )
    assert events[-1] == (100, "Immagine scritta.")


def test_the_script_reports_a_failed_write(tmp_path, drive_node):
    env = fakes(tmp_path)
    (tmp_path / "bin/dd").write_text(
        "#!/bin/sh\ncat >/dev/null\n"
        "echo \"dd: error writing '/dev/sdz': No space left on device\" >&2\nexit 1\n"
    )
    result = subprocess.run(
        ["sh", "-c", iw.write_script(), "sh", f"disk:{drive_node}", "size:", "serial:",
         "cancel:"],
        input=b"data", capture_output=True, env=env, check=False,
    )
    assert result.stdout.decode().strip() == (
        "WRITE-FAILED dd: error writing '/dev/sdz': No space left on device"
    )


def test_the_script_checks_the_drive_first(tmp_path):
    result = subprocess.run(
        ["sh", "-c", iw.write_script(), "sh", "disk:/dev/does-not-exist", "size:", "serial:",
         "cancel:"],
        input=b"data", capture_output=True, check=False,
    )
    assert result.stdout.decode().strip() == "The drive is no longer there: nothing was done."


def test_the_drive_identity_travels_to_the_script():
    identity = DiskIdentity(
        model="Stick", size_bytes=16_000_000_000, serial="ABC 1", attach_id="42"
    )
    assert iw.drivecheck.identity_args("/dev/sdz", identity) == [
        "disk:/dev/sdz", "size:16000000000", "serial:ABC 1", "attach:42"
    ]
    assert iw.drivecheck.identity_args("/dev/sdz", None) == [
        "disk:/dev/sdz", "size:", "serial:", "attach:"
    ]


# ----------------------------------------------------------------------
# Archives seen in the wild
# ----------------------------------------------------------------------
def test_a_zip_made_on_a_mac_is_accepted(tmp_path):
    path = tmp_path / "x.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("image.bin", b"disk")
        archive.writestr("__MACOSX/._image.bin", b"apple metadata")
    opened = iw.open_image(str(path))
    try:
        assert opened.stream.read() == b"disk"
    finally:
        opened.close()


def test_the_size_of_an_xz_image_is_known_before_writing(tmp_path):
    path = tmp_path / "fydeos.img.xz"
    path.write_bytes(lzma.compress(b"\0" * 5000))
    assert iw.image_size(str(path)) == 5000
    with pytest.raises(BackendError, match="troppo piccolo"):
        iw.check_fits(str(path), disk(4999))


def test_an_invalid_xz_is_an_error_not_a_crash(monkeypatch, tmp_path, drive_node):
    image = tmp_path / "broken.img.xz"
    image.write_bytes(b"\xfd7zXZ\x00" + os.urandom(4000))
    with pytest.raises(BackendError):
        run_backend(monkeypatch, tmp_path, image, fakes(tmp_path), drive_node)
    assert not (tmp_path / "drive").exists()


# ----------------------------------------------------------------------
# Windows: the program writes the drive itself, here a drive in memory
# ----------------------------------------------------------------------
class MemoryDrive:
    """Stands in for windisk.PhysicalDrive: whole sectors, from a small buffer."""

    def __init__(self, size: int, sector: int = 512, buffer_size: int = iw.CHUNK):
        self.path = r"\\.\PhysicalDrive7"
        self.size = size
        self.sector_size = sector
        self.buffer_size = buffer_size
        self.data = bytearray(b"\xee" * size)
        self.writes: list[tuple[int, int]] = []
        self.events: list[str] = []
        self.corrupt = False
        self.fail_at: int | None = None
        self.read_error: OSError | None = None

    def write_at(self, offset: int, data: bytes) -> None:
        assert offset % self.sector_size == 0 and len(data) % self.sector_size == 0
        assert 0 < len(data) <= self.buffer_size
        assert offset + len(data) <= self.size
        if self.fail_at is not None and offset <= self.fail_at < offset + len(data):
            raise OSError(5, "Access denied")
        self.writes.append((offset, len(data)))
        self.events.append("write")
        self.data[offset : offset + len(data)] = data

    def read_at(self, offset: int, size: int) -> bytes:
        assert offset % self.sector_size == 0 and size % self.sector_size == 0
        if self.read_error is not None:
            raise self.read_error
        data = bytes(self.data[offset : offset + size])
        if self.corrupt and offset == 0:
            data = b"X" + data[1:]
        return data

    def flush(self) -> None:
        self.events.append("flush")

    def update_properties(self) -> None:
        self.events.append("update")


MIB = 1024 * 1024


def chromeos_zip(tmp_path: Path, size: int) -> tuple[Path, bytes]:
    data = chromeos_image(size)
    image = tmp_path / "chromeos_flex.bin.zip"
    with zipfile.ZipFile(image, "w") as archive:
        archive.writestr("chromeos_flex.bin", data)
    return image, data


@dataclass
class Run:
    """How run_on_windows runs, and what it saw."""

    cancel_after: int = 0  # writes, then Cancel
    cancel_on_read: bool = False
    expected_size: int | None = None
    calls: list = field(default_factory=list)
    events: list = field(default_factory=list)


def run_on_windows(monkeypatch, image: Path, drive: MemoryDrive, run: Run | None = None):
    """Run the backend as on Windows, with ``drive`` claimed by stand-in locks."""
    run = Run() if run is None else run
    calls, events = run.calls, run.events
    monkeypatch.setattr(iw.platform, "system", lambda: "Windows")
    monkeypatch.setattr(iw.privileges, "is_elevated", lambda: True)
    monkeypatch.setattr(
        iw.disks, "ensure_unchanged",
        lambda device, expected: calls.append(("ensure", device, expected)),
    )
    backend = iw.ImageWriterBackend()

    @contextmanager
    def claim(number, expected, log, buffer_size, stop):
        calls.append(("claim", number, expected))
        log("E: locked and dismounted.")
        yield drive
        calls.append(("released",))

    monkeypatch.setattr(iw.windisk, "claim", claim)

    def progress(percent, message):
        events.append((percent, message))
        if run.cancel_after and len(drive.writes) >= run.cancel_after:
            backend.cancel()
        if run.cancel_on_read and percent is not None and percent > 85:
            backend.cancel()

    size = run.expected_size if run.expected_size is not None else drive.size
    expected = DiskIdentity(size_bytes=size)
    code = backend.run(
        InstallRequest(
            iso_path=str(image), disk_device=drive.path, mode=InstallMode.IMAGE,
            expected_disk=expected,
        ),
        progress,
    )
    return code, events, backend


def messages(events) -> list[str]:
    return [m for _, m in events if m]


def test_on_windows_the_drive_is_checked_again_before_it_is_claimed(monkeypatch, tmp_path):
    image = tmp_path / "image.img"
    image.write_bytes(b"\x03" * 4096)
    drive = MemoryDrive(4 * MIB)
    run = Run(expected_size=15_931_539_456)
    run_on_windows(monkeypatch, image, drive, run)
    identity = DiskIdentity(size_bytes=15_931_539_456)
    assert run.calls == [
        ("ensure", drive.path, identity), ("claim", 7, 15_931_539_456), ("released",)
    ]


def test_on_windows_the_image_is_written_with_its_first_megabyte_last(monkeypatch, tmp_path):
    image, data = chromeos_zip(tmp_path, 9 * MIB + 1000)
    drive = MemoryDrive(32 * MIB)
    code, events, _ = run_on_windows(monkeypatch, image, drive)
    assert code == 0
    assert bytes(drive.data[: len(data)]) == data
    # The last sector is padded with zeros; the old backup partition table at
    # the end of the drive is gone; nothing else is touched.
    end = len(data) + (-len(data) % 512)
    assert bytes(drive.data[len(data) : end]) == bytes(end - len(data))
    assert drive.data[end : drive.size - MIB] == b"\xee" * (drive.size - MIB - end)
    assert bytes(drive.data[drive.size - MIB :]) == bytes(MIB)
    # First the old partition table is emptied and Windows told so, then the
    # image goes out with its first megabyte last, then the drive is flushed.
    assert drive.writes[:2] == [(0, MIB), (drive.size - MIB, MIB)]
    assert drive.events[:4] == ["write", "write", "flush", "update"]
    assert all(offset >= MIB for offset, _ in drive.writes[2:-1])
    assert drive.writes[-1] == (0, MIB)
    assert drive.events[-1] == "flush"
    shown = messages(events)
    assert "E: locked and dismounted." in shown
    assert any(m.startswith("Riconosciuta un'immagine ChromeOS") for m in shown)
    assert any(m.startswith("Verificato") for m in shown)
    assert any("scegli Annulla" in m for m in shown)  # do not let Windows format it
    assert events[-1] == (100, "Immagine scritta.")
    percentages = [p for p, _ in events if p is not None]
    assert percentages == sorted(percentages)


def test_on_windows_an_image_smaller_than_a_megabyte_is_padded(monkeypatch, tmp_path):
    image = tmp_path / "tiny.img"
    image.write_bytes(b"\x01" * 1000)
    drive = MemoryDrive(MIB)
    code, events, _ = run_on_windows(monkeypatch, image, drive)
    assert code == 0
    assert drive.writes == [(0, MIB), (0, 1024)]
    assert bytes(drive.data[:1024]) == b"\x01" * 1000 + bytes(24)
    assert events[-1] == (100, "Immagine scritta.")


def test_on_windows_a_drive_with_4096_byte_sectors_is_refused(monkeypatch, tmp_path):
    image, _ = chromeos_zip(tmp_path, 2 * MIB)
    drive = MemoryDrive(8 * MIB, sector=4096)
    with pytest.raises(BackendError, match="4096 byte"):
        run_on_windows(monkeypatch, image, drive)
    assert drive.writes == []


def test_on_windows_an_image_known_to_be_too_large_is_refused_first(monkeypatch, tmp_path):
    # The .xz index says how big the image is.
    image = tmp_path / "image.img.xz"
    image.write_bytes(lzma.compress(b"\x02" * (5 * MIB)))
    drive = MemoryDrive(4 * MIB)
    with pytest.raises(BackendError, match="l'immagine richiede"):
        run_on_windows(monkeypatch, image, drive)
    assert drive.writes == []


def test_on_windows_an_image_of_unknown_size_stops_at_the_end_of_the_drive(
    monkeypatch, tmp_path
):
    image = tmp_path / "image.img.gz"
    image.write_bytes(gzip.compress(b"\x02" * (5 * MIB)))
    drive = MemoryDrive(4 * MIB)
    with pytest.raises(BackendError, match="più grande del disco"):
        run_on_windows(monkeypatch, image, drive)
    assert drive.data[:MIB] == bytes(MIB)  # the partition table stays empty


def test_on_windows_a_drive_that_reads_back_wrong_is_an_error(monkeypatch, tmp_path):
    image = tmp_path / "image.img"
    image.write_bytes(os.urandom(3 * MIB))
    drive = MemoryDrive(8 * MIB)
    drive.corrupt = True
    with pytest.raises(BackendError, match="difettoso o falso"):
        run_on_windows(monkeypatch, image, drive)


def test_on_windows_a_cancelled_write_leaves_an_empty_partition_table(monkeypatch, tmp_path):
    image = tmp_path / "image.img"
    image.write_bytes(os.urandom(3 * iw.CHUNK))
    drive = MemoryDrive(32 * MIB)
    code, events, backend = run_on_windows(monkeypatch, image, drive, Run(cancel_after=3))
    assert code == 0 and backend.cancelled
    assert all(offset >= MIB for offset, _ in drive.writes[2:])
    assert drive.data[:MIB] == bytes(MIB)
    assert events[-1][1].startswith("Annullato")
    # The table is empty: formatting the drive is now the right thing to do.
    assert not any("scegli Annulla" in m for m in messages(events))


def test_on_windows_a_cancel_before_the_first_write_leaves_the_drive_alone(
    monkeypatch, tmp_path
):
    """Cancel pressed while the drive was checked or its volumes locked."""
    image = tmp_path / "image.img"
    image.write_bytes(b"\x03" * 4096)
    drive = MemoryDrive(4 * MIB)
    monkeypatch.setattr(iw.platform, "system", lambda: "Windows")
    monkeypatch.setattr(iw.privileges, "is_elevated", lambda: True)
    monkeypatch.setattr(iw.disks, "ensure_unchanged", lambda device, expected: None)
    backend = iw.ImageWriterBackend()

    @contextmanager
    def claim(number, expected, log, buffer_size, stop):
        backend.cancel()  # every lock was taken: no Cancelled from the wait
        yield drive

    monkeypatch.setattr(iw.windisk, "claim", claim)
    request = InstallRequest(iso_path=str(image), disk_device=drive.path, mode=InstallMode.IMAGE)
    assert backend.run(request, lambda percent, message: None) == 0
    assert backend.cancelled
    assert drive.writes == [] and drive.events == []
    assert drive.data == b"\xee" * drive.size


def test_on_windows_a_cancel_while_reading_back_still_warns_about_formatting(
    monkeypatch, tmp_path
):
    image, data = chromeos_zip(tmp_path, 9 * MIB)
    drive = MemoryDrive(16 * MIB, buffer_size=MIB)
    code, events, backend = run_on_windows(monkeypatch, image, drive, Run(cancel_on_read=True))
    assert code == 0 and backend.cancelled
    assert bytes(drive.data[: len(data)]) == data
    shown = messages(events)
    assert any("scegli Annulla" in m for m in shown)
    assert shown[-1].startswith("Verifica annullata")


def test_on_windows_a_cancel_while_waiting_for_a_volume_writes_nothing(monkeypatch, tmp_path):
    image = tmp_path / "image.img"
    image.write_bytes(b"\x03" * 4096)
    monkeypatch.setattr(iw.platform, "system", lambda: "Windows")
    monkeypatch.setattr(iw.privileges, "is_elevated", lambda: True)
    monkeypatch.setattr(iw.disks, "ensure_unchanged", lambda device, expected: None)
    backend = iw.ImageWriterBackend()

    @contextmanager
    def claim(number, expected, log, buffer_size, stop):
        backend.cancel()
        assert stop()
        raise iw.windisk.Cancelled
        yield  # pragma: no cover

    monkeypatch.setattr(iw.windisk, "claim", claim)
    request = InstallRequest(
        iso_path=str(image), disk_device=r"\\.\PhysicalDrive7", mode=InstallMode.IMAGE
    )
    assert backend.run(request, lambda percent, message: None) == 0
    assert backend.cancelled


def test_on_windows_a_failed_write_is_an_error_with_windows_words(monkeypatch, tmp_path):
    image = tmp_path / "image.img"
    image.write_bytes(os.urandom(3 * MIB))
    drive = MemoryDrive(8 * MIB)
    drive.fail_at = 2 * MIB
    run = Run()
    with pytest.raises(BackendError, match=r"Scrittura dell'immagine non riuscita .*Access denied"):
        run_on_windows(monkeypatch, image, drive, run)
    assert drive.data[:MIB] == bytes(MIB)
    assert not any("scegli Annulla" in m for m in messages(run.events))


def test_on_windows_a_failed_read_back_is_not_called_a_failed_write(monkeypatch, tmp_path):
    image, _ = chromeos_zip(tmp_path, 2 * MIB)
    drive = MemoryDrive(8 * MIB)
    drive.read_error = OSError(1167, "The device is not connected.")
    run = Run()
    with pytest.raises(BackendError, match="è stata scritta, ma la rilettura") as error:
        run_on_windows(monkeypatch, image, drive, run)
    assert "1167" in str(error.value)
    assert ".." not in str(error.value)  # Windows's own full stop is not doubled
    assert drive.writes[-1] == (0, MIB)  # the whole image is on the drive
    assert any("scegli Annulla" in m for m in messages(run.events))


def test_on_windows_a_drive_name_that_is_not_a_physical_drive_is_refused(monkeypatch, tmp_path):
    image = tmp_path / "image.img"
    image.write_bytes(b"\x03" * 4096)
    monkeypatch.setattr(iw.platform, "system", lambda: "Windows")
    monkeypatch.setattr(iw.privileges, "is_elevated", lambda: True)
    monkeypatch.setattr(iw.disks, "ensure_unchanged", lambda device, expected: None)
    monkeypatch.setattr(iw.windisk, "claim", lambda *args, **kwargs: pytest.fail("claimed"))
    with pytest.raises(BackendError, match="E:"):
        iw.ImageWriterBackend().run(
            InstallRequest(iso_path=str(image), disk_device="E:", mode=InstallMode.IMAGE),
            lambda percent, message: None,
        )
