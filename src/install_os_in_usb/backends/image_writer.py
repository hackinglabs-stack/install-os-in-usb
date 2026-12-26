"""Disk image mode: write a ready-made disk image to the drive, byte for byte.

ChromeOS Flex and FydeOS are not distributed as ISOs but as images of a
whole disk (``.bin``; FydeOS also ``.img``, older builds ``.img.xz``), often
zipped.  Their makers write them to a USB drive unchanged - with Chromebook
Recovery Utility, Rufus, balenaEtcher, or ``dd`` on Linux - and the drive
then starts the system, to try it or to install it on a PC.  This mode does
the same, with the program's drive safety around it:

* the image is read straight from the ``.zip``, ``.xz`` or ``.gz`` it came
  in, so nobody has to unpack a 7 GB file first;
* the drive is checked before the password prompt and, by the elevated
  script, again after it (:mod:`core.drivecheck`);
* the elevated script writes with ``dd ... conv=fsync``, flushes the
  kernel's buffers for the device, reads the written bytes back and prints
  their SHA-256, which is compared with the SHA-256 of what was sent - so
  "done" means the bytes on the drive are the image's;
* a ChromeOS image is recognised from its GPT partition names (``STATE``,
  ``KERN-A``, ``ROOT-A``) and gets a note on what to expect at first boot.

On Windows there is no script and no password prompt: the program already
runs as administrator, like offline Windows mode, and writes
``\\\\.\\PhysicalDriveN`` itself (:mod:`core.windisk`).  The drive's
volumes are locked and dismounted first and stay locked to the end; the
old partition table is emptied (first and last megabyte) so no old
partition can come back; the image goes out in whole sectors, the last one
padded with zeros; its first megabyte, which holds the new partition
table, is written last, so Windows never sees the new partitions of a
half-written drive and never mounts one in the middle of the writing; then
the bytes are read back and compared, as on Linux.  Drives whose sectors
are not 512 bytes are refused: the images are laid out for those.

The script's own messages are English and not in the catalog, like the
other scripts'.
"""

from __future__ import annotations

import gzip
import hashlib
import lzma
import os
import platform
import shutil
import struct
import subprocess
import tempfile
import zipfile
import zlib
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import IO

from install_os_in_usb.backends.base import (
    BackendError,
    InstallRequest,
    ProgressCallback,
    Requirement,
    ResultDetail,
)
from install_os_in_usb.core import disks, drivecheck, privileges, proc, unmount, windisk
from install_os_in_usb.core.i18n import format_decimal, translate

# The images this mode writes, and what they may be packed in.
IMAGE_SUFFIXES = (".bin", ".img", ".raw")
PACKED_SUFFIXES = (".zip", ".xz", ".gz")
# For the file dialog.
FILE_PATTERNS = tuple(f"*{s}" for s in (*IMAGE_SUFFIXES, *PACKED_SUFFIXES))

CHUNK = 4 * 1024 * 1024
# Enough to hold the primary GPT of a 512-byte-sector image: header at
# LBA 1, then up to 128 entries of 128 bytes from LBA 2.
_HEAD = 1024 * 1024
_SECTOR = 512
_CHROMEOS_PARTITIONS = frozenset({"STATE", "KERN-A", "ROOT-A"})
# GPT layout (UEFI specification, chapter 5): a 92-byte header, entries of at
# least 128 bytes with the name, UTF-16LE, in bytes 56-127.
_GPT_HEADER_SIZE = 92
_GPT_ENTRY_SIZE = 128
_GPT_MAX_ENTRIES = 1024

_READ_BACK_TIMEOUT_S = 6 * 3600


@dataclass
class OpenedImage:
    """A readable stream of the image's bytes, however it was packed."""

    stream: IO[bytes]
    # Bytes the image has once unpacked; None when the packing does not say
    # (.xz, .gz).
    size: int | None
    # Where the reading is in the file on disk, for progress when the size
    # is not known.
    position: Callable[[], int]
    file_size: int
    closers: tuple[IO[bytes], ...]

    def close(self) -> None:
        for item in self.closers:
            with suppress(OSError):
                item.close()


# What reading a damaged or unusual archive can raise: a corrupt deflate or
# gzip stream (zlib.error, BadGzipFile is an OSError), a Deflate64 or
# encrypted zip member (NotImplementedError, RuntimeError), a truncated file.
READ_ERRORS = (
    OSError,
    EOFError,
    ValueError,
    RuntimeError,
    NotImplementedError,
    zlib.error,
    lzma.LZMAError,
    zipfile.BadZipFile,
)

_XZ_FOOTER_MAGIC = b"YZ"
_XZ_FOOTER_SIZE = 12
_VARINT_BITS = 7
_VARINT_MORE = 0x80


def _varint(data: bytes, offset: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[offset]
        offset += 1
        value |= (byte & ~_VARINT_MORE & 0xFF) << shift
        if not byte & _VARINT_MORE:
            return value, offset
        shift += _VARINT_BITS


def xz_uncompressed_size(raw: IO[bytes]) -> int | None:
    """The unpacked size of a single-stream .xz file, from its index; None if unknown.

    An .xz file ends with an index listing every block's unpacked size
    (xz file format 1.0.4, sections 2.1.2.4 and 4), so the size is known
    without unpacking anything - which lets the drive's size be checked
    before it is erased.  Several concatenated streams, or stream padding,
    give None: the write then simply stops at the end of the drive.
    """
    try:
        raw.seek(-_XZ_FOOTER_SIZE, os.SEEK_END)
        footer = raw.read(_XZ_FOOTER_SIZE)
        if len(footer) != _XZ_FOOTER_SIZE or footer[10:] != _XZ_FOOTER_MAGIC:
            return None
        index_size = (struct.unpack_from("<I", footer, 4)[0] + 1) * 4
        raw.seek(-_XZ_FOOTER_SIZE - index_size, os.SEEK_END)
        index = raw.read(index_size)
        if not index or index[0] != 0:
            return None
        count, offset = _varint(index, 1)
        total = 0
        for _ in range(count):
            _, offset = _varint(index, offset)  # unpadded size
            unpacked, offset = _varint(index, offset)
            total += unpacked
        return total
    except (OSError, IndexError, struct.error):
        return None


@dataclass(frozen=True)
class _Sent:
    """What was sent to the drive: its size, its SHA-256, and whether it is ChromeOS."""

    size: int
    sha256: str
    chromeos: bool


def _suffix(path: str) -> str:
    return os.path.splitext(path)[1].lower()


def _read_full(stream: IO[bytes], size: int) -> bytes:
    """``size`` bytes of ``stream``, fewer only where the image ends."""
    data = bytearray()
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            break
        data += chunk
    return bytes(data)


def _padded(data: bytes, sector: int) -> bytes:
    """``data`` with zeros up to a whole number of sectors."""
    return data + bytes(-len(data) % sector)


def is_image_name(path: str) -> bool:
    """Whether ``path`` has a name this mode accepts."""
    return _suffix(path) in (*IMAGE_SUFFIXES, *PACKED_SUFFIXES)


def _zip_member(archive: zipfile.ZipFile) -> zipfile.ZipInfo:
    images = [
        info
        for info in archive.infolist()
        if not info.is_dir()
        and _suffix(info.filename) in IMAGE_SUFFIXES
        # A zip made on a Mac carries "__MACOSX/._name" copies of metadata.
        and not info.filename.startswith("__MACOSX/")
        and not os.path.basename(info.filename).startswith("._")
    ]
    if len(images) != 1:
        raise BackendError(
            translate(
                "image_writer",
                "The zip file must contain exactly one disk image (.bin, .img or .raw); "
                "this one contains {count}.",
            ).format(count=len(images))
        )
    return images[0]


def open_image(path: str) -> OpenedImage:
    """Open ``path`` for reading the image inside it.

    Raises :class:`BackendError` for a name this mode does not take, a zip
    without exactly one image, or a file that cannot be read.
    """
    suffix = _suffix(path)
    try:
        raw = open(path, "rb")  # noqa: SIM115 - closed by OpenedImage.close()
    except OSError as exc:
        raise BackendError(
            translate("image_writer", "Cannot read {path}: {error}").format(path=path, error=exc)
        ) from exc
    file_size = os.fstat(raw.fileno()).st_size
    try:
        if suffix in IMAGE_SUFFIXES:
            return OpenedImage(raw, file_size, raw.tell, file_size, (raw,))
        if suffix == ".zip":
            archive = zipfile.ZipFile(raw)
            member = _zip_member(archive)
            stream = archive.open(member)
            return OpenedImage(
                stream, member.file_size, raw.tell, file_size, (stream, archive, raw)
            )
        if suffix == ".xz":
            size = xz_uncompressed_size(raw)
            raw.seek(0)
            stream = lzma.open(raw)  # noqa: SIM115 - closed by OpenedImage.close()
            return OpenedImage(stream, size, raw.tell, file_size, (stream, raw))
        if suffix == ".gz":
            stream = gzip.open(raw)  # noqa: SIM115 - closed by OpenedImage.close()
            return OpenedImage(stream, None, raw.tell, file_size, (stream, raw))
    except READ_ERRORS as exc:
        raw.close()
        raise BackendError(
            translate("image_writer", "Cannot read {path}: {error}").format(path=path, error=exc)
        ) from exc
    except BackendError:
        raw.close()
        raise
    raw.close()
    raise BackendError(
        translate(
            "image_writer",
            "Not a disk image this mode can write: {path}. Choose a .bin, .img or .raw "
            "file, or one packed as .zip, .xz or .gz.",
        ).format(path=path)
    )


def image_size(path: str) -> int | None:
    """The unpacked size of the image in ``path``, or None when not known."""
    opened = open_image(path)
    try:
        return opened.size
    finally:
        opened.close()


def check_fits(path: str, disk: disks.Disk) -> None:
    """Refuse a drive smaller than the image, before anything is erased.

    A packed image whose size is not known (.xz, .gz) passes; ``dd`` then
    stops at the end of the drive and the run reports it.
    """
    size = image_size(path)
    capacity = disk.identity().size_bytes
    if size is None or capacity <= 0 or size <= capacity:
        return
    raise _too_small(disk.device, size, capacity)


def _too_small(device: str, needed: int, capacity: int) -> BackendError:
    return BackendError(
        translate(
            "image_writer",
            "The drive {device} is too small for this image: the image needs {needed} GB, "
            "the drive has {size} GB.",
        ).format(device=device, needed=_gb_up(needed), size=disks.format_gb(capacity))
    )


def _gb_up(size: int) -> str:
    """Like :func:`disks.format_gb`, rounded up: what an image needs is never understated.

    Rounded down like the drive, an 8.05 GB image would "need 8 GB" of a drive
    that "has 8 GB".
    """
    step = disks.GB // 10
    tenths = -(-size // step)
    if tenths % 10 == 0:
        return str(tenths // 10)
    return format_decimal(tenths / 10, 1)


def _win_code(exc: OSError) -> int | None:
    """The Windows error code of ``exc``, or its errno where there is none."""
    return getattr(exc, "winerror", None) or exc.errno


def _windows_format_note() -> str:
    return translate(
        "image_writer",
        "If Windows now offers to format a partition of the drive, choose Cancel: "
        "formatting it would break the system on the drive.",
    )


def gpt_partition_names(head: bytes, sector: int = _SECTOR) -> list[str]:
    """The partition names in the primary GPT at the start of ``head``.

    Empty when there is no GPT there (or it does not fit in ``head``).
    """
    header = head[sector : sector + _GPT_HEADER_SIZE]
    if len(header) < _GPT_HEADER_SIZE or header[:8] != b"EFI PART":
        return []
    entries_lba, count, entry_size = struct.unpack_from("<QII", header, 72)
    if entry_size < _GPT_ENTRY_SIZE or count > _GPT_MAX_ENTRIES:
        return []
    names: list[str] = []
    start = entries_lba * sector
    for index in range(count):
        entry = head[start + index * entry_size : start + (index + 1) * entry_size]
        if len(entry) < _GPT_ENTRY_SIZE:
            break
        if entry[:16] == b"\x00" * 16:
            continue
        name = entry[56:128].decode("utf-16-le", errors="replace").split("\x00", 1)[0]
        names.append(name)
    return names


def looks_like_chromeos(head: bytes) -> bool:
    """A ChromeOS disk layout: ChromeOS Flex, FydeOS and other builds of it."""
    return set(gpt_partition_names(head)) >= _CHROMEOS_PARTITIONS


def write_script() -> str:
    """The elevated script: check the drive, write stdin to it, read it back.

    Arguments: ``disk:``/``size:``/``serial:``/``attach:`` (:func:`drivecheck.identity_args`),
    then ``cancel:<path>`` - a file the program creates when the user cancels,
    checked before the first byte is written (the user may cancel while the
    password prompt is open) and before the read-back.  Prints
    ``WRITTEN <bytes> <sha256>`` on success, ``CANCELLED``, or
    ``WRITE-FAILED <why>``.

    * Nothing on the drive may be in use: a file system still mounted (on a
      partition, the whole disk, LUKS or LVM) would rewrite its superblock
      over the image after it was verified.
    * ``dd`` gets ``nocreat``: a drive unplugged at the last moment must not
      become a regular file in ``/dev`` that then "verifies".
    * While writing and reading back, the drive is locked with ``flock``,
      which systemd-udevd honours: no partition-table rescan and no
      automount of the new partitions until the check is done.
    * The read-back bypasses the page cache (``iflag=direct``) and fails if
      the read fails, so a fake or faulty drive cannot pass from memory.
    """
    return r"""set -u
disk=
size=
serial=
attach=
cancel=
for arg in "$@"; do
  case $arg in
    disk:*) disk=${arg#disk:} ;;
    size:*) size=${arg#size:} ;;
    serial:*) serial=${arg#serial:} ;;
    attach:*) attach=${arg#attach:} ;;
    cancel:*) cancel=${arg#cancel:} ;;
  esac
done
cancelled() { [ -n "$cancel" ] && [ -e "$cancel" ]; }
@IDENTITY_CHECK@
if [ "$(trim "$(lsblk -dno TYPE -- "$disk" 2>/dev/null)")" != "disk" ]; then
  echo "$disk is not a whole drive: nothing was done."
  exit 0
fi
if ! used=$(lsblk -nro MOUNTPOINT -- "$disk" 2>/dev/null); then
  echo "Could not tell whether $disk is in use: nothing was done."
  exit 0
fi
if [ -n "$(trim "$used")" ] \
    || [ -n "$(ls -A "/sys/block/$disk_name/holders" 2>/dev/null)" ] \
    || ls -d "/sys/block/$disk_name/$disk_name"*/holders/* >/dev/null 2>&1; then
  echo "Something on $disk is still in use (mounted, LVM, encryption): nothing was done."
  exit 0
fi
if cancelled; then
  echo "CANCELLED"
  exit 0
fi
locked=0
# Probed in a subshell first: a failed "exec" redirection ends a POSIX shell.
if command -v flock >/dev/null 2>&1 && (exec 9<"$disk") 2>/dev/null; then
  exec 9<"$disk"
  if flock -x -w 30 9; then locked=1; fi
fi
if ! stats=$(dd of="$disk" bs=4M iflag=fullblock conv=fsync,nocreat 2>&1 >/dev/null); then
  why=$(printf '%s\n' "$stats" | grep -m 1 '^dd:' || printf '%s\n' "$stats" | tail -n 1)
  echo "WRITE-FAILED $why"
  exit 3
fi
if cancelled; then
  echo "CANCELLED"
  exit 0
fi
n=$(printf '%s\n' "$stats" | awk '/bytes/ { print $1; exit }')
case $n in ''|*[!0-9]*) echo "WRITE-FAILED could not read how much dd wrote"; exit 3 ;; esac
if [ ! -b "$disk" ]; then
  echo "WRITE-FAILED $disk disappeared while it was being written"
  exit 3
fi
if ! blockdev --flushbufs "$disk"; then
  echo "WRITE-FAILED could not empty the cache to read the drive back"
  exit 3
fi
status=$(mktemp) || { echo "WRITE-FAILED could not create a temporary file"; exit 3; }
if [ $((n % 512)) -eq 0 ]; then
  sum=$( (dd if="$disk" bs=4M iflag=direct,count_bytes count="$n" status=none; echo $? >"$status") \
    | sha256sum | cut -d' ' -f1)
else
  sum=$( (head -c "$n" -- "$disk"; echo $? >"$status") | sha256sum | cut -d' ' -f1)
fi
read_status=$(cat "$status")
rm -f -- "$status"
if [ "$read_status" != 0 ]; then
  echo "WRITE-FAILED the drive could not be read back"
  exit 3
fi
echo "WRITTEN $n $sum"
if [ "$locked" = 1 ]; then exec 9<&-; fi
blockdev --rereadpt "$disk" 2>/dev/null || partprobe "$disk" 2>/dev/null || true
exit 0
""".replace("@IDENTITY_CHECK@", drivecheck.IDENTITY_CHECK)


def host_problem() -> str:
    """Why this machine cannot run the mode at all; empty when it can.

    On Windows the program writes the drive itself, so it has to be running
    as administrator already, as for offline Windows mode.
    """
    system = platform.system()
    if system == "Windows":
        if privileges.is_elevated():
            return ""
        # The installed executable always asks for elevation, so this mostly
        # reaches people running from source; the advice names their build.
        return translate(
            "image_writer",
            "Writing a disk image from Windows needs administrator privileges: the "
            "program writes the whole drive itself. {hint}",
        ).format(hint=privileges.run_as_admin_hint())
    if system != "Linux":
        return translate("image_writer", "Writing a disk image works from Linux and Windows.")
    return ""


_TOOLS = ("dd", "sha256sum", "head", "blockdev", "lsblk")


def check_requirements() -> list[Requirement]:
    if platform.system() == "Windows":
        # Nothing to install: kernel32 does the writing.
        elevated = privileges.is_elevated()
        return [
            Requirement(
                name=translate("image_writer", "Administrator rights"),
                found=elevated,
                detail=translate("image_writer", "yes")
                if elevated
                else privileges.run_as_admin_detail(),
            )
        ]
    requirements = [
        Requirement(
            name=tool,
            found=shutil.which(tool) is not None
            or os.path.exists(f"/usr/sbin/{tool}")
            or os.path.exists(f"/sbin/{tool}"),
            detail=translate("image_writer", "coreutils / util-linux"),
        )
        for tool in _TOOLS
    ]
    tool = privileges.elevation_tool()
    requirements.append(
        Requirement(
            name=translate("image_writer", "Administrator rights"),
            found=privileges.is_elevated() or tool is not None,
            detail=tool or translate("image_writer", "pkexec or sudo not found"),
        )
    )
    return requirements


def missing_requirements() -> list[Requirement]:
    return [r for r in check_requirements() if not r.found and not r.optional]


def first_boot_note(chromeos: bool, path: str) -> str:
    if not chromeos:
        return translate(
            "image_writer",
            "The drive now holds exactly the image: start the PC from it as its maker "
            "describes.",
        )
    note = translate(
        "image_writer",
        "ChromeOS image: start the PC from the drive and choose whether to try the "
        "system or install it on the PC's internal disk (installing erases that disk). "
        "Run from the drive, ChromeOS Flex is meant for trying it, with little room "
        "for files.",
    )
    if "fyde" in os.path.basename(path).lower():
        note += " " + translate(
            "image_writer",
            "FydeOS asks for Secure Boot to be turned off in the PC's firmware settings.",
        )
    return note


class ImageWriterBackend:
    """Writes the image of :attr:`InstallRequest.iso_path` to the drive."""

    def __init__(self) -> None:
        self._cancelled = False
        self._released_device: str | None = None
        self._workdir: str | None = None

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def cancel(self) -> None:
        self._cancelled = True
        if self._workdir:
            with suppress(OSError), open(os.path.join(self._workdir, "cancel"), "w"):
                pass

    def run(self, request: InstallRequest, progress: ProgressCallback) -> int:
        try:
            return self._run(request, progress)
        finally:
            try:
                device, self._released_device = self._released_device, None
                if device:
                    for line in unmount.restore_disk(device):
                        progress(None, line)
            finally:
                if self._workdir:
                    shutil.rmtree(self._workdir, ignore_errors=True)
                    self._workdir = None

    def _run(self, request: InstallRequest, progress: ProgressCallback) -> int:
        problem = host_problem()
        if problem:
            raise BackendError(problem)
        missing = missing_requirements()
        if missing:
            raise BackendError(
                translate("image_writer", "Missing: {names}").format(
                    names=", ".join(r.name for r in missing)
                )
            )
        progress(0, translate("image_writer", "Opening the image {path}…").format(
            path=request.iso_path
        ))
        opened = open_image(request.iso_path)
        try:
            return self._write(request, opened, progress)
        finally:
            opened.close()

    def _write(
        self, request: InstallRequest, opened: OpenedImage, progress: ProgressCallback
    ) -> int:
        try:
            head = _read_full(opened.stream, _HEAD)
        except READ_ERRORS as exc:
            raise BackendError(
                translate("image_writer", "Reading the image failed: {error}").format(error=exc)
            ) from exc
        if not head:
            raise BackendError(translate("image_writer", "The image is empty."))
        chromeos = looks_like_chromeos(head)
        if chromeos:
            progress(None, translate(
                "image_writer",
                "Recognised a ChromeOS disk image (ChromeOS Flex, FydeOS or similar).",
            ))
        disks.ensure_unchanged(request.disk_device, request.expected_disk)
        if platform.system() == "Windows":
            return self._write_windows(request, opened, head, chromeos, progress)
        self._released_device = request.disk_device
        for line in unmount.release_disk(request.disk_device):
            progress(None, line)
        if self._cancelled:
            return 0
        process = self._start(request, progress)
        try:
            sent, sha = self._send(process, opened, head, progress)
        except BaseException:
            # Whatever went wrong, the root script must not be left behind
            # holding the drive: tell it to stop, close its input, wait.
            self._stop(process)
            raise
        if not self._cancelled:
            progress(85, translate(
                "image_writer",
                "Image sent. Waiting for the drive to finish writing, then reading it "
                "back to check it (this can take several minutes)…",
            ))
        try:
            # communicate() flushes and closes stdin (ignoring a broken pipe):
            # the end of the image is what tells dd to finish.
            out, err = process.communicate(timeout=_READ_BACK_TIMEOUT_S)
        except subprocess.TimeoutExpired as exc:
            raise BackendError(translate(
                "image_writer",
                "The drive has not finished after {hours} hours. It may still be in "
                "use: do not unplug it until its light stops, then write it again.",
            ).format(hours=_READ_BACK_TIMEOUT_S // 3600)) from exc
        done = subprocess.CompletedProcess(process.args, process.returncode, out, err)
        return self._finish(request, progress, done, _Sent(sent, sha, chromeos))

    def _stop(self, process: subprocess.Popen) -> None:
        """Make the script end without reading back, and wait until it has."""
        self.cancel()
        # communicate() flushes and closes stdin itself, ignoring a broken
        # pipe; on Python 3.11 and 3.12 it fails on a stdin already closed.
        if process.stdin is not None and process.stdin.closed:
            process.stdin = None
        with suppress(subprocess.TimeoutExpired, OSError, ValueError):
            process.communicate(timeout=_READ_BACK_TIMEOUT_S)

    def _start(self, request: InstallRequest, progress: ProgressCallback) -> subprocess.Popen:
        self._workdir = tempfile.mkdtemp(prefix="install-os-in-usb-image-")
        os.chmod(self._workdir, 0o755)  # readable by the root script
        command = privileges.elevate_command(
            [
                "sh", "-c", write_script(), "sh",
                *drivecheck.identity_args(request.disk_device, request.expected_disk),
                f"cancel:{os.path.join(self._workdir, 'cancel')}",
            ]
        )
        progress(5, translate(
            "image_writer",
            "Writing the image to {device} (the system may ask for your password)…",
        ).format(device=request.disk_device))
        return subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=proc.no_window_flags(),
        )

    def _send(
        self,
        process: subprocess.Popen,
        opened: OpenedImage,
        head: bytes,
        progress: ProgressCallback,
    ) -> tuple[int, str]:
        """Feed the image to the script; return the bytes sent and their SHA-256."""
        assert process.stdin is not None
        digest = hashlib.sha256()
        sent = 0
        last = -1
        try:
            chunk = head
            while chunk and not self._cancelled:
                process.stdin.write(chunk)
                digest.update(chunk)
                sent += len(chunk)
                percent = self._percent(opened, sent)
                if percent != last:
                    progress(percent, "")
                    last = percent
                chunk = opened.stream.read(CHUNK)
        except BrokenPipeError:
            pass  # the script stopped reading: its output says why
        except READ_ERRORS as exc:
            # The caller stops the script before it reads back a half-written drive.
            raise BackendError(
                translate("image_writer", "Reading the image failed: {error}").format(error=exc)
            ) from exc
        if self._cancelled:
            self.cancel()  # make sure the file exists for the script
        return sent, digest.hexdigest()

    def _finish(
        self,
        request: InstallRequest,
        progress: ProgressCallback,
        done: subprocess.CompletedProcess,
        image: _Sent,
    ) -> int:
        lines = [line for line in done.stdout.decode(errors="replace").splitlines() if line.strip()]
        result = next(
            (line for line in lines if line.startswith(("WRITTEN", "WRITE-FAILED", "CANCELLED"))),
            "",
        )
        for line in lines:
            if line is not result:
                progress(None, line)
        # The script's own word first: a write it finished and verified stays
        # verified even if Cancel was pressed after the last byte was sent.
        if result == "CANCELLED" or (self._cancelled and not result.startswith("WRITTEN")):
            return self._report_cancelled(progress)
        if result.startswith("WRITTEN"):
            _, written, on_drive = result.split()
            return self._check(request, progress, image, (int(written), on_drive))
        if not result and lines:
            # The drive check said why it did nothing.
            raise BackendError(lines[-1])
        detail = result.removeprefix("WRITE-FAILED").strip() or done.stderr.decode(
            errors="replace"
        ).strip()
        raise BackendError(
            translate("image_writer", "Writing the image failed (code {code}): {detail}").format(
                code=done.returncode, detail=detail
            )
        )

    @staticmethod
    def _report_cancelled(progress: ProgressCallback) -> int:
        progress(100, translate(
            "image_writer",
            "Cancelled. The drive holds part of the image and will not start: write "
            "it again or format it.",
        ))
        return 0

    @staticmethod
    def _check(
        request: InstallRequest,
        progress: ProgressCallback,
        image: _Sent,
        read_back: tuple[int, str],
        notes: tuple[str, ...] = (),
    ) -> int:
        """Compare what was read back (bytes, SHA-256) with what was sent."""
        written, on_drive = read_back
        if written != image.size or on_drive != image.sha256:
            raise BackendError(translate(
                "image_writer",
                "The drive does not hold the image: {written} bytes written of the "
                "{sent} sent, or the bytes read back differ. The drive may be faulty "
                "or fake: try another one.",
            ).format(written=written, sent=image.size))
        verified = translate(
            "image_writer",
            "Checked: the {count} bytes read back from the drive are the image's "
            "(SHA-256 {sha}).",
        ).format(count=image.size, sha=on_drive)
        summary = translate(
            "image_writer",
            "The data read back from the drive matches the image. See the activity log for "
            "the SHA-256 checksum.",
        )
        progress(None, ResultDetail(verified, summary=summary))
        progress(None, ResultDetail(first_boot_note(image.chromeos, request.iso_path)))
        for note in notes:
            progress(None, ResultDetail(note))
        progress(100, translate("image_writer", "Image written."))
        return 0

    # ------------------------------------------------------------------
    # Windows: the program writes the drive itself (core.windisk)
    # ------------------------------------------------------------------
    def _write_windows(
        self,
        request: InstallRequest,
        opened: OpenedImage,
        head: bytes,
        chromeos: bool,
        progress: ProgressCallback,
    ) -> int:
        number = unmount.windows_disk_number(request.disk_device)
        if number is None:
            raise BackendError(
                translate("image_writer", "Unrecognised drive name: {device}").format(
                    device=request.disk_device
                )
            )
        expected = request.expected_disk.size_bytes if request.expected_disk else 0
        progress(5, translate("image_writer", "Writing the image to {device}…").format(
            device=request.disk_device
        ))
        try:
            with windisk.claim(
                number,
                expected,
                lambda line: progress(None, line),
                CHUNK,
                stop=lambda: self._cancelled,
            ) as drive:
                self._refuse_unfit(drive, opened)
                if self._cancelled:
                    return 0  # nothing written yet
                try:
                    self._clear_layout(drive)
                    image = self._send_to_drive(drive, opened, head, chromeos, progress)
                except OSError as exc:
                    raise BackendError(
                        translate(
                            "image_writer", "Writing the image failed (code {code}): {detail}"
                        ).format(code=_win_code(exc), detail=exc.strerror or exc)
                    ) from exc
                if image is None:
                    return self._report_cancelled(progress)
                # From here the drive holds the whole image and its partition
                # table: ChromeOS keeps its data on partitions Windows cannot
                # read, and Explorer offers to format them once they appear.
                progress(85, translate(
                    "image_writer",
                    "Image written to the drive. Reading it back to check it (this can "
                    "take several minutes)…",
                ))
                try:
                    read_back = self._read_back(drive, image.size, progress)
                except OSError as exc:
                    progress(None, ResultDetail(_windows_format_note()))
                    raise BackendError(
                        translate(
                            "image_writer",
                            "The image was written, but reading it back to check it failed "
                            "(code {code}): {detail}. Write it again to be sure.",
                        ).format(
                            code=_win_code(exc),
                            detail=windisk.without_full_stop(exc.strerror or exc),
                        )
                    ) from exc
        except windisk.Cancelled:
            return 0  # cancelled while waiting for a volume: nothing written
        if read_back is None:
            progress(None, ResultDetail(_windows_format_note()))
            progress(100, translate(
                "image_writer",
                "Check cancelled: the image was written, but not read back to check it.",
            ))
            return 0
        return self._check(request, progress, image, read_back, (_windows_format_note(),))

    @staticmethod
    def _refuse_unfit(drive: windisk.RawFile, opened: OpenedImage) -> None:
        """Refuse, before anything is written, a drive the image cannot work on."""
        if drive.sector_size != _SECTOR:
            # The partition table of an image says where things are in
            # 512-byte sectors; on a drive with larger ones it points to the
            # wrong places and the drive does not start.
            raise BackendError(
                translate(
                    "image_writer",
                    "The drive {device} has sectors of {sector} bytes: disk images are made "
                    "for drives with sectors of 512 bytes, and would not start from this "
                    "one. Nothing was written: use another drive.",
                ).format(device=drive.path, sector=drive.sector_size)
            )
        size = getattr(drive, "size", 0)
        if opened.size and size and opened.size > size:
            raise _too_small(drive.path, opened.size, size)

    @classmethod
    def _clear_layout(cls, drive: windisk.RawFile) -> None:
        """Empty the drive's partition table before the image is written.

        Zeros over the first and the last megabyte (the backup GPT is at the
        end), then Windows reads the empty table: the old partitions are gone
        for good, so nothing can mount one of them again in the middle of
        the writing, and a run that stops halfway leaves an empty drive
        rather than an old table over half-written data.
        """
        size = getattr(drive, "size", 0)
        cls._put(drive, 0, bytes(min(_HEAD, size) if size else _HEAD))
        tail = max(_HEAD, size - _HEAD)
        if size > tail:
            cls._put(drive, tail, bytes(size - tail))
        drive.flush()
        drive.update_properties()

    def _send_to_drive(
        self,
        drive: windisk.RawFile,
        opened: OpenedImage,
        head: bytes,
        chromeos: bool,
        progress: ProgressCallback,
    ) -> _Sent | None:
        """Write the image in whole sectors, its first megabyte last; None if cancelled.

        The first megabyte holds the partition table: written last, it shows
        Windows the new partitions only once everything else is in place.
        """
        sector = drive.sector_size
        digest = hashlib.sha256(head)
        sent = len(head)
        offset = len(head)
        pending = bytearray()
        last = -1
        # A head shorter than _HEAD is the whole image.
        while len(head) == _HEAD:
            if self._cancelled:
                return None
            chunk = self._next_chunk(opened)
            if not chunk:
                break
            digest.update(chunk)
            sent += len(chunk)
            pending += chunk
            whole = len(pending) - len(pending) % sector
            if whole:
                self._put(drive, offset, bytes(pending[:whole]))
                offset += whole
                del pending[:whole]
            percent = self._percent(opened, sent)
            if percent != last:
                progress(percent, "")
                last = percent
        if self._cancelled:
            return None
        if pending:
            self._put(drive, offset, _padded(bytes(pending), sector))
        self._put(drive, 0, _padded(head, sector))
        drive.flush()
        return _Sent(sent, digest.hexdigest(), chromeos)

    @staticmethod
    def _next_chunk(opened: OpenedImage) -> bytes:
        try:
            return opened.stream.read(CHUNK)
        except READ_ERRORS as exc:
            raise BackendError(
                translate("image_writer", "Reading the image failed: {error}").format(error=exc)
            ) from exc

    @staticmethod
    def _put(drive: windisk.RawFile, offset: int, data: bytes) -> None:
        """Write whole sectors at ``offset``, in pieces the drive's buffer takes."""
        size = getattr(drive, "size", 0)
        if size and offset + len(data) > size:
            # Only an image whose size was not known in advance gets here.
            raise BackendError(
                translate(
                    "image_writer",
                    "The drive {device} is too small for this image: the image is larger "
                    "than the drive ({size} GB).",
                ).format(device=drive.path, size=disks.format_gb(size))
            )
        for start in range(0, len(data), drive.buffer_size):
            drive.write_at(offset + start, data[start : start + drive.buffer_size])

    def _read_back(
        self, drive: windisk.RawFile, size: int, progress: ProgressCallback
    ) -> tuple[int, str] | None:
        """How many of ``size`` bytes the drive gave back, and their SHA-256.

        None when the user cancels.  85-99 % of the bar.
        """
        digest = hashlib.sha256()
        offset = 0
        last = -1
        while offset < size:
            if self._cancelled:
                return None
            count = min(drive.buffer_size, size - offset)
            data = drive.read_at(offset, count + (-count % drive.sector_size))[:count]
            digest.update(data)
            offset += len(data)
            if len(data) < count:
                break  # the drive ended early: the comparison says so
            percent = 85 + int(14 * offset / size)
            if percent != last:
                progress(percent, "")
                last = percent
        return offset, digest.hexdigest()

    @staticmethod
    def _percent(opened: OpenedImage, sent: int) -> int:
        """5-85 % for sending the image, by bytes or by position in the file."""
        if opened.size:
            share = sent / opened.size
        else:
            try:
                share = opened.position() / max(opened.file_size, 1)
            except (OSError, ValueError):
                share = 0.0
        return 5 + int(80 * min(max(share, 0.0), 1.0))
