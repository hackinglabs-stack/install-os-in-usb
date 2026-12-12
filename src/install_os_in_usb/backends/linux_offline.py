"""Offline Linux backend: copy a Debian/Ubuntu live system onto the drive.

Instead of running the distribution installer inside QEMU, this backend takes
the squashfs that the live ISO already contains, extracts it onto a freshly
partitioned drive, configures it through a chroot and installs a removable
UEFI bootloader.  It is the v0.2 engine described in the issue tracker.

The code is deliberately split in two halves:

* **Pure helpers** (ISO9660 parsing, squashfs path detection, partition plan,
  ``fstab`` text, chroot command lists, progress parsing) contain all the
  decisions and are tested without a disk, root or network.
* **Thin wrappers** (:meth:`LinuxOfflineBackend._run_command`,
  ``_mount``/``_unmount``, ``_write_file``, ``blkid_uuid``) are the only places
  that really touch the machine.  Tests replace them, exactly like
  ``tests/test_unmount.py`` replaces the commands of ``core/unmount.py``.

``cancel()`` is safe to call from another thread: it flags the run, terminates
the current child process and lets the ``finally`` block unmount everything.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from install_os_in_usb.backends.base import (
    BackendError,
    InstallRequest,
    ProgressCallback,
    Requirement,
    UserSettings,
)
from install_os_in_usb.core import privileges, unmount

# The ISO9660 logical sector size.  Every extent address is in these units.
SECTOR_SIZE = 2048

ESP_SIZE_MIB = 512
ESP_MOUNT = "/boot/efi"

# Ubuntu keeps the live filesystem under casper/, Debian under live/.
SQUASHFS_CANDIDATES: tuple[str, ...] = (
    "casper/filesystem.squashfs",
    "live/filesystem.squashfs",
)

REQUIRED_TOOLS: tuple[str, ...] = (
    "parted",
    "mkfs.vfat",
    "mkfs.ext4",
    "unsquashfs",
    "blkid",
    "mount",
    "umount",
    "chroot",
)

_USERNAME_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,62}$")
_TIMEZONE_RE = re.compile(r"^[A-Za-z0-9_+/-]+$")

_READ_CHUNK = 1024 * 1024

# The fixed part of an ISO9660 directory record: length byte, extent, size,
# flags and the name-length byte.
_DIRECTORY_RECORD_MIN = 34


# ----------------------------------------------------------------------
# ISO9660: find and extract a file without mounting the ISO
# ----------------------------------------------------------------------
def _directory_record(data: bytes, offset: int) -> tuple[bytes, int, int, int] | None:
    """Decode one ISO9660 directory record as ``(name, extent, size, flags)``."""
    length = data[offset]
    if length < _DIRECTORY_RECORD_MIN:
        return None
    extent = int.from_bytes(data[offset + 2 : offset + 6], "little")
    size = int.from_bytes(data[offset + 10 : offset + 14], "little")
    flags = data[offset + 25]
    name_length = data[offset + 32]
    name = data[offset + 33 : offset + 33 + name_length]
    return name, extent, size, flags


def _walk_iso_directory(
    handle, extent: int, size: int, prefix: str, files: dict[str, tuple[int, int]]
) -> None:
    """Collect every file below one directory extent into ``files``."""
    handle.seek(extent * SECTOR_SIZE)
    data = handle.read(size)
    offset = 0
    while offset < len(data):
        if data[offset] == 0:
            # Zero padding runs to the end of the sector.
            offset = (offset // SECTOR_SIZE + 1) * SECTOR_SIZE
            continue
        record = _directory_record(data, offset)
        offset += data[offset] if data[offset] else 1
        if record is None:
            continue
        raw_name, child_extent, child_size, flags = record
        if raw_name in (b"\x00", b"\x01"):
            continue
        name = raw_name.decode("latin-1").split(";", 1)[0].lower()
        path = f"{prefix}/{name}" if prefix else name
        if flags & 0x02:
            _walk_iso_directory(handle, child_extent, child_size, path, files)
        else:
            files[path] = (child_extent, child_size)


def iso_index(iso_path: str | Path) -> dict[str, tuple[int, int]]:
    """Return ``{path: (extent, size)}`` for every file in an ISO9660 image."""
    try:
        with open(iso_path, "rb") as handle:
            handle.seek(16 * SECTOR_SIZE)
            descriptor = handle.read(SECTOR_SIZE)
            if descriptor[1:6] != b"CD001":
                raise BackendError(f"Non è un'immagine ISO9660 valida: {iso_path}")
            root = _directory_record(descriptor, 156)
            if root is None:
                raise BackendError(f"ISO senza directory principale: {iso_path}")
            _, extent, size, _ = root
            files: dict[str, tuple[int, int]] = {}
            _walk_iso_directory(handle, extent, size, "", files)
    except OSError as exc:
        raise BackendError(f"Impossibile aprire la ISO: {exc}") from exc
    return files


def iso_entries(iso_path: str | Path) -> list[str]:
    """Return the lower-case paths of every file in the ISO."""
    return sorted(iso_index(iso_path))


def find_squashfs(entries: Iterable[str]) -> str | None:
    """Return the live filesystem path of a Debian/Ubuntu ISO, if present."""
    present = {entry.strip("/").lower() for entry in entries}
    for candidate in SQUASHFS_CANDIDATES:
        if candidate in present:
            return candidate
    return None


def extract_iso_file(
    iso_path: str | Path,
    entry: str,
    destination: str | Path,
    on_chunk: Callable[[int, int], None] | None = None,
) -> None:
    """Stream one file out of the ISO into ``destination``.

    The squashfs is several gigabytes, so it is copied in chunks instead of
    being read into memory.  ``on_chunk(copied, total)`` lets the caller show
    progress.
    """
    record = iso_index(iso_path).get(entry.strip("/").lower())
    if record is None:
        raise BackendError(f"File non trovato nella ISO: {entry}")
    extent, size = record
    copied = 0
    try:
        with open(iso_path, "rb") as source, open(destination, "wb") as target:
            source.seek(extent * SECTOR_SIZE)
            while copied < size:
                chunk = source.read(min(_READ_CHUNK, size - copied))
                if not chunk:
                    raise BackendError(f"ISO troncata durante l'estrazione di {entry}")
                target.write(chunk)
                copied += len(chunk)
                if on_chunk is not None:
                    on_chunk(copied, size)
    except OSError as exc:
        raise BackendError(f"Impossibile estrarre {entry}: {exc}") from exc


# ----------------------------------------------------------------------
# Partition plan and filesystem texts
# ----------------------------------------------------------------------
def partition_devices(device: str) -> tuple[str, str]:
    """Return the ``(ESP, root)`` partition nodes for a disk device.

    ``/dev/sdb`` becomes ``/dev/sdb1``/``/dev/sdb2``, while a name that already
    ends in a digit (``/dev/nvme0n1``, ``/dev/loop0``) needs a ``p`` separator.
    """
    base = device.rstrip("/")
    separator = "p" if base[-1:].isdigit() else ""
    return f"{base}{separator}1", f"{base}{separator}2"


def partition_commands(device: str, esp_size_mib: int = ESP_SIZE_MIB) -> list[list[str]]:
    """Build the GPT partition plan: a FAT32 ESP and an ext4 root partition."""
    esp_start = 1
    esp_end = esp_start + esp_size_mib
    return [
        ["parted", "--script", device, "mklabel", "gpt"],
        [
            "parted", "--script", device,
            "mkpart", "ESP", "fat32", f"{esp_start}MiB", f"{esp_end}MiB",
        ],
        ["parted", "--script", device, "set", "1", "esp", "on"],
        [
            "parted", "--script", device,
            "mkpart", "root", "ext4", f"{esp_end}MiB", "100%",
        ],
    ]


def mkfs_commands(esp_device: str, root_device: str) -> list[list[str]]:
    """Format the two partitions: FAT32 for the ESP, ext4 for the root."""
    return [
        ["mkfs.vfat", "-F", "32", "-n", "ESP", esp_device],
        ["mkfs.ext4", "-F", "-L", "root", root_device],
    ]


def fstab_content(root_uuid: str, esp_uuid: str) -> str:
    """Return an ``/etc/fstab`` that names filesystems by UUID, never by device.

    ``/dev/sdb`` on this machine is ``/dev/sdd`` on somebody else's, so device
    names would make the drive unbootable as soon as it is plugged elsewhere.
    """
    return (
        "# /etc/fstab: static file system information.\n"
        "# Generated by Install OS in USB.\n"
        f"UUID={root_uuid}  /          ext4  errors=remount-ro  0  1\n"
        f"UUID={esp_uuid}  {ESP_MOUNT}  vfat  umask=0077         0  1\n"
    )


# ----------------------------------------------------------------------
# Configuration written into the extracted system
# ----------------------------------------------------------------------
def hostname_of(settings: UserSettings) -> str:
    """Return the hostname to write, falling back to the user name."""
    return settings.hostname or settings.username or "install-os-in-usb"


def hostname_content(settings: UserSettings) -> str:
    return hostname_of(settings) + "\n"


def locale_content(settings: UserSettings) -> str:
    return f'LANG="{settings.locale}"\n'


def timezone_content(settings: UserSettings) -> str:
    return settings.timezone + "\n"


def localtime_target(settings: UserSettings) -> str:
    return f"/usr/share/zoneinfo/{settings.timezone}"


@dataclass(frozen=True)
class ChrootCommand:
    """One command to run inside the target system, with optional stdin."""

    argv: tuple[str, ...]
    stdin: str | None = None


def chroot_command(
    root: str, argv: Sequence[str], stdin: str | None = None
) -> ChrootCommand:
    return ChrootCommand(("chroot", root, *argv), stdin)


def user_commands(root: str, settings: UserSettings) -> list[ChrootCommand]:
    """Commands that create the account described by ``UserSettings``."""
    if not settings.username:
        return []
    commands = [
        chroot_command(
            root,
            [
                "useradd", "-m", "-s", "/bin/bash", "-c",
                settings.full_name or settings.username, settings.username,
            ],
        ),
        chroot_command(root, ["usermod", "-aG", "sudo", settings.username]),
    ]
    if settings.password:
        # The password travels on stdin, never in the process list.
        commands.append(
            chroot_command(root, ["chpasswd"], stdin=f"{settings.username}:{settings.password}\n")
        )
    return commands


def bootloader_commands(root: str) -> list[ChrootCommand]:
    """Install a UEFI GRUB that boots on machines the drive has never seen.

    ``--removable`` writes ``EFI/BOOT/BOOTX64.EFI`` instead of relying on an
    NVRAM entry, which is the only thing that works when the drive is moved to
    another computer.
    """
    return [
        chroot_command(
            root,
            [
                "grub-install",
                "--target=x86_64-efi",
                f"--efi-directory={ESP_MOUNT}",
                "--boot-directory=/boot",
                "--removable",
            ],
        ),
        chroot_command(root, ["grub-mkconfig", "-o", "/boot/grub/grub.cfg"]),
    ]


def chroot_commands(root: str, settings: UserSettings) -> list[ChrootCommand]:
    """Every command run inside the chroot, user first, bootloader last."""
    return [*user_commands(root, settings), *bootloader_commands(root)]


def chroot_mounts(root: str) -> list[tuple[str, str, str | None, str | None]]:
    """Pseudo filesystems the chroot needs, as ``(source, target, type, options)``."""
    return [
        ("/dev", os.path.join(root, "dev"), None, "bind"),
        ("/dev/pts", os.path.join(root, "dev/pts"), None, "bind"),
        ("proc", os.path.join(root, "proc"), "proc", None),
        ("sysfs", os.path.join(root, "sys"), "sysfs", None),
    ]


# ----------------------------------------------------------------------
# unsquashfs progress
# ----------------------------------------------------------------------
_TOTAL_RE = re.compile(r"(\d+) inodes \((\d+) blocks\) to write")


def unsquashfs_total(line: str) -> int | None:
    """Extract the expected inode count from unsquashfs' summary line."""
    match = _TOTAL_RE.search(line)
    return int(match.group(1)) if match else None


def unsquashfs_percent(created: int, total: int, low: int = 20, high: int = 70) -> int | None:
    """Map ``created/total`` onto ``[low, high]``; ``None`` when unknown.

    Extraction takes minutes, so the bar keeps moving instead of jumping from
    20% to 70% when it is over.
    """
    if total <= 0:
        return None
    fraction = min(max(created / total, 0.0), 1.0)
    return low + int(fraction * (high - low))


# ----------------------------------------------------------------------
# Request validation and dependency reporting
# ----------------------------------------------------------------------
def validate_request(request: InstallRequest) -> None:
    """Raise :class:`BackendError` when the request cannot be carried out."""
    if not request.iso_path:
        raise BackendError("Nessun file ISO selezionato.")
    if not Path(request.iso_path).is_file():
        raise BackendError(f"File ISO non trovato: {request.iso_path}")
    if not request.disk_device:
        raise BackendError("Nessun disco USB selezionato.")
    user = request.user
    if not user.username:
        raise BackendError("Nome utente mancante: la modalità offline crea un account.")
    if not _USERNAME_RE.match(user.username):
        raise BackendError(f"Nome utente non valido: {user.username}")
    if not _HOSTNAME_RE.match(hostname_of(user)):
        raise BackendError(f"Nome del computer non valido: {hostname_of(user)}")
    if not _TIMEZONE_RE.match(user.timezone) or ".." in user.timezone:
        raise BackendError(f"Fuso orario non valido: {user.timezone}")
    if "\n" in user.password or "\r" in user.password:
        raise BackendError("La password non può contenere ritorni a capo.")


def check_requirements() -> list[Requirement]:
    """Report which external dependencies of this backend are available."""
    requirements = [
        Requirement(
            name="Linux",
            found=platform.system() == "Linux",
            detail=platform.system(),
        )
    ]
    for tool in REQUIRED_TOOLS:
        path = shutil.which(tool)
        requirements.append(
            Requirement(name=tool, found=path is not None, detail=path or f"{tool} non trovato")
        )
    requirements.append(
        Requirement(
            name="Privilegi di amministratore",
            found=privileges.is_elevated(),
            detail="root" if privileges.is_elevated() else "servono i privilegi di root",
        )
    )
    return requirements


def missing_requirements() -> list[Requirement]:
    """Return only the requirements that are not satisfied."""
    return [r for r in check_requirements() if not r.found]


def require_tools() -> None:
    """Raise a user-facing error when a command line tool is missing."""
    missing = [r.name for r in check_requirements() if not r.found and r.name in REQUIRED_TOOLS]
    if missing:
        raise BackendError(
            "Strumenti mancanti: "
            + ", ".join(missing)
            + ". Su Debian/Ubuntu: sudo apt install parted dosfstools e2fsprogs "
            "squashfs-tools util-linux"
        )


# ----------------------------------------------------------------------
# Helpers that really touch the machine (replaced in tests)
# ----------------------------------------------------------------------
def blkid_uuid(device: str) -> str:
    """Return the filesystem UUID of ``device``."""
    result = subprocess.run(
        ["blkid", "-s", "UUID", "-o", "value", device],
        capture_output=True,
        text=True,
        check=False,
    )
    uuid = result.stdout.strip()
    if result.returncode != 0 or not uuid:
        raise BackendError(f"Impossibile leggere l'UUID di {device}: {result.stderr.strip()}")
    return uuid


class _Cancelled(Exception):
    """Internal signal: the user asked to stop the installation."""


class LinuxOfflineBackend:
    """Extract a Debian/Ubuntu ISO onto a USB drive without a virtual machine."""

    def __init__(self) -> None:
        self._process: subprocess.Popen[str] | None = None
        self._cancelled = False
        self._workdir: str | None = None
        self._mounts: list[str] = []

    # ------------------------------------------------------------------
    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def cancel(self) -> None:
        """Stop the run, including during the chroot, and leave no process.

        Safe to call from another thread and before anything has started.
        """
        self._cancelled = True
        process = self._process
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()

    # ------------------------------------------------------------------
    def run(self, request: InstallRequest, progress: ProgressCallback) -> int:
        """Carry out the installation.  Returns 0, also when cancelled."""
        try:
            return self._run(request, progress)
        finally:
            self._cleanup(progress, request.disk_device)

    def _run(self, request: InstallRequest, progress: ProgressCallback) -> int:
        try:
            return self._install(request, progress)
        except _Cancelled:
            progress(100, "Installazione annullata.")
            return 0

    def _install(self, request: InstallRequest, progress: ProgressCallback) -> int:
        progress(0, "Controllo dei requisiti…")
        validate_request(request)
        if platform.system() != "Linux":
            raise BackendError("La modalità offline Debian/Ubuntu richiede un sistema Linux.")
        require_tools()

        squashfs = find_squashfs(iso_entries(request.iso_path))
        if squashfs is None:
            raise BackendError(
                "Questa ISO non contiene un sistema live Debian/Ubuntu "
                "(casper/filesystem.squashfs o live/filesystem.squashfs). "
                "Usa la modalità macchina virtuale per altri sistemi."
            )
        if not privileges.is_elevated():
            progress(
                None,
                "Attenzione: servono i privilegi di amministratore per scrivere il disco.",
            )

        progress(5, f"Preparazione del disco {request.disk_device}…")
        for line in unmount.release_disk(request.disk_device):
            progress(None, line)
        self._check_cancelled()

        self._workdir = tempfile.mkdtemp(prefix="install-os-in-usb-")
        root = os.path.join(self._workdir, "root")
        os.makedirs(root)
        esp_device, root_device = partition_devices(request.disk_device)

        progress(8, "Creazione delle partizioni (GPT: ESP + root)…")
        for command in partition_commands(request.disk_device):
            self._run_command(command)

        progress(12, "Formattazione delle partizioni…")
        for command in mkfs_commands(esp_device, root_device):
            self._run_command(command)

        progress(15, "Montaggio delle partizioni…")
        self._mount(root_device, root, "ext4")
        os.makedirs(os.path.join(root, ESP_MOUNT.lstrip("/")), exist_ok=True)
        self._mount(esp_device, os.path.join(root, ESP_MOUNT.lstrip("/")), "vfat")

        progress(18, f"Estrazione di {squashfs} dalla ISO…")
        squashfs_file = os.path.join(self._workdir, "filesystem.squashfs")
        extract_iso_file(
            request.iso_path,
            squashfs,
            squashfs_file,
            on_chunk=lambda copied, total: self._copy_progress(copied, total, progress),
        )
        self._check_cancelled()

        progress(20, "Estrazione del sistema sulla chiavetta…")
        self._expand_squashfs(squashfs_file, root, progress)

        progress(72, "Configurazione del sistema…")
        self._configure(root, root_device, esp_device, request.user, progress)

        progress(95, "Smontaggio e pulizia…")
        progress(100, "Installazione completata. La chiavetta è pronta per l'avvio.")
        return 0

    def _copy_progress(self, copied: int, total: int, progress: ProgressCallback) -> None:
        """Report the squashfs copy and stop promptly when cancelled."""
        self._check_cancelled()
        progress(18 + int(copied / total * 2) if total else 18, "")

    # ------------------------------------------------------------------
    # Thin wrappers: the only code that touches the machine
    # ------------------------------------------------------------------
    def _run_command(self, argv: Sequence[str], stdin: str | None = None) -> None:
        """Run one command and raise :class:`BackendError` if it fails."""
        self._check_cancelled()
        try:
            process = subprocess.Popen(
                list(argv),
                stdin=subprocess.PIPE if stdin is not None else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
        except OSError as exc:
            raise BackendError(f"Impossibile eseguire {argv[0]}: {exc}") from exc
        self._process = process
        output, _ = process.communicate(stdin)
        self._process = None
        if self._cancelled:
            raise _Cancelled
        if process.returncode != 0:
            detail = (output or "").strip()
            raise BackendError(
                f"Il comando {' '.join(argv)} è fallito (codice {process.returncode})."
                + (f"\n{detail}" if detail else "")
            )

    def _expand_squashfs(self, squashfs: str, root: str, progress: ProgressCallback) -> None:
        """Run unsquashfs and turn its output into a moving progress bar."""
        argv = ["unsquashfs", "-f", "-d", root, squashfs]
        try:
            process = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
        except OSError as exc:
            raise BackendError(f"Impossibile eseguire unsquashfs: {exc}") from exc
        self._process = process
        total = 0
        created = 0
        last_percent: int | None = None
        assert process.stdout is not None
        for raw_line in process.stdout:
            if self._cancelled:
                break
            line = raw_line.strip()
            expected = unsquashfs_total(line)
            if expected is not None:
                total = expected
            elif line:
                created += 1
            percent = unsquashfs_percent(created, total)
            if percent is not None and percent != last_percent:
                progress(percent, "")
                last_percent = percent
        code = process.wait()
        self._process = None
        if self._cancelled:
            raise _Cancelled
        if code != 0:
            raise BackendError(f"unsquashfs è terminato con codice {code}.")

    def _mount(
        self,
        source: str,
        target: str,
        fstype: str | None = None,
        options: str | None = None,
    ) -> None:
        command = ["mount"]
        if fstype:
            command += ["-t", fstype]
        if options:
            command += ["-o", options]
        command += [source, target]
        self._run_command(command)
        self._mounts.append(target)

    def _unmount(self, target: str) -> bool:
        """Unmount ``target``, falling back to a lazy unmount when busy."""
        for command in (["umount", target], ["umount", "-l", target]):
            try:
                result = subprocess.run(command, capture_output=True, text=True, check=False)
            except OSError:
                continue
            if result.returncode == 0:
                return True
        return False

    def _write_file(self, path: str, content: str) -> None:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
        except OSError as exc:
            raise BackendError(f"Impossibile scrivere {path}: {exc}") from exc

    def _symlink(self, target: str, link: str) -> None:
        try:
            if os.path.islink(link) or os.path.exists(link):
                os.unlink(link)
            os.symlink(target, link)
        except OSError as exc:
            raise BackendError(f"Impossibile creare {link}: {exc}") from exc

    # ------------------------------------------------------------------
    # Orchestration
    # ------------------------------------------------------------------
    def _configure(
        self,
        root: str,
        root_device: str,
        esp_device: str,
        settings: UserSettings,
        progress: ProgressCallback,
    ) -> None:
        self._write_file(os.path.join(root, "etc/hostname"), hostname_content(settings))
        self._write_file(os.path.join(root, "etc/default/locale"), locale_content(settings))
        self._write_file(os.path.join(root, "etc/timezone"), timezone_content(settings))
        self._symlink(localtime_target(settings), os.path.join(root, "etc/localtime"))
        self._write_file(
            os.path.join(root, "etc/fstab"),
            fstab_content(blkid_uuid(root_device), blkid_uuid(esp_device)),
        )

        for source, target, fstype, options in chroot_mounts(root):
            self._mount(source, target, fstype, options)

        for command in user_commands(root, settings):
            self._run_command(command.argv, command.stdin)

        progress(85, "Installazione del bootloader UEFI (--removable)…")
        for command in bootloader_commands(root):
            self._run_command(command.argv, command.stdin)

    # ------------------------------------------------------------------
    def _check_cancelled(self) -> None:
        if self._cancelled:
            raise _Cancelled

    def _cleanup(self, progress: ProgressCallback, disk_device: str) -> None:
        """Unmount everything, give the disk back and remove the work dir."""
        while self._mounts:
            target = self._mounts.pop()
            if not self._unmount(target):
                progress(None, f"Attenzione: impossibile smontare {target}.")
        for line in unmount.restore_disk(disk_device):
            progress(None, line)
        if self._workdir and os.path.isdir(self._workdir):
            shutil.rmtree(self._workdir, ignore_errors=True)
        self._workdir = None
        self._process = None
