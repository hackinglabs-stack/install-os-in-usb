"""VM backend: run the native installer inside QEMU, writing to the real drive.

This is the generic engine: any ISO that boots on a normal PC also boots here,
so Windows and every Linux distribution are supported without per-distribution
code.  The USB drive is handed to QEMU as a raw physical disk, which means the
installation the user performs inside the window lands on the real hardware and
the drive boots on other machines afterwards.

Design choices, kept here so they survive refactoring:

* **UEFI only.**  The drive must boot on modern machines, so the virtual
  machine uses OVMF.  A per-run writable copy of the ``VARS`` file keeps the
  boot entries the installer creates without touching the system-wide file.
* **SATA, not virtio.**  The Windows installer ships no virtio drivers, so the
  drive is exposed through an AHCI controller as ``ide-hd``.  It is slower than
  virtio but works with every ISO.
* **``-boot once=d``.**  The machine boots from the ISO the first time only, so
  the reboot in the middle of the Windows setup continues from the drive
  instead of restarting the installer.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

from install_os_in_usb.backends.base import (
    BackendError,
    InstallRequest,
    ProgressCallback,
    Requirement,
)
from install_os_in_usb.core import privileges, unmount

# Firmware images, in the order they should be tried, as (code, vars) PAIRS.
# The two files must come from the same set: a 4 MiB code image needs a 4 MiB
# variable store, and pairing images from different packages gives a virtual
# machine that either refuses to start or loses its boot entries.
# Debian/Ubuntu, Fedora/RHEL, Arch, openSUSE, then the images QEMU ships itself
# (relative paths are resolved next to the QEMU binary, which is how the
# Windows build is laid out).
FIRMWARE_PAIRS: tuple[tuple[str, str], ...] = (
    ("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd"),
    ("/usr/share/OVMF/OVMF_CODE.fd", "/usr/share/OVMF/OVMF_VARS.fd"),
    ("/usr/share/edk2/ovmf/OVMF_CODE.fd", "/usr/share/edk2/ovmf/OVMF_VARS.fd"),
    ("/usr/share/edk2/x64/OVMF_CODE.4m.fd", "/usr/share/edk2/x64/OVMF_VARS.4m.fd"),
    ("/usr/share/edk2-ovmf/x64/OVMF_CODE.fd", "/usr/share/edk2-ovmf/x64/OVMF_VARS.fd"),
    ("/usr/share/qemu/ovmf-x86_64-code.bin", "/usr/share/qemu/ovmf-x86_64-vars.bin"),
    ("share/edk2-x86_64-code.fd", "share/edk2-i386-vars.fd"),
)

# A full operating system installation needs room to breathe.
MIN_MEMORY_MB = 2048
MAX_MEMORY_MB = 65536
MIN_CPUS = 1
MAX_CPUS = 64


def qemu_binary() -> str | None:
    """Return the path to ``qemu-system-x86_64``, if it is installed.

    The Windows installer of QEMU does not add itself to ``PATH``, so the usual
    installation directory is searched as well.
    """
    found = shutil.which("qemu-system-x86_64") or shutil.which("qemu-system-x86_64.exe")
    if found:
        return found
    if platform.system() == "Windows":
        # Windows upper-cases environment variable names in os.environ.
        bases = {os.environ.get("PROGRAMFILES", r"C:\Program Files"), r"C:\Program Files"}
        for base in bases:
            candidate = Path(base) / "qemu" / "qemu-system-x86_64.exe"
            if candidate.is_file():
                return str(candidate)
    return None


def find_ovmf(
    pairs: tuple[tuple[str, str], ...] = FIRMWARE_PAIRS,
    qemu: str | None = None,
    exists: Callable[[str], bool] = os.path.isfile,
) -> tuple[str | None, str | None]:
    """Return the first ``(code, vars)`` firmware pair whose files both exist.

    A pair is accepted only when **both** files are present: half a pair is
    worse than none, because the mismatch only shows up as a machine that will
    not boot.  Relative candidates are resolved against the QEMU installation.
    """
    qemu_dir = Path(qemu).resolve().parent if qemu else None
    for code, variables in pairs:
        if os.path.isabs(code):
            if exists(code) and exists(variables):
                return code, variables
            continue
        if qemu_dir is None:
            continue
        # QEMU keeps share/ either next to the binary (Windows) or one level
        # up (Linux: bin/ and share/ side by side).
        for root in (qemu_dir, qemu_dir.parent):
            resolved_code, resolved_vars = str(root / code), str(root / variables)
            if exists(resolved_code) and exists(resolved_vars):
                return resolved_code, resolved_vars
    return None, None


def accelerator() -> str:
    """Return the QEMU accelerator list for this host, fastest first."""
    if platform.system() == "Windows":
        return "whpx,tcg"
    if os.path.exists("/dev/kvm"):
        return "kvm,tcg"
    return "tcg"


def prepare_vars_copy(vars_path: str, directory: str | None = None) -> str:
    """Copy the OVMF ``VARS`` template into a writable per-run file.

    The system-wide file is read-only and shared, so the virtual machine must
    never write to it directly.
    """
    target_dir = directory or tempfile.mkdtemp(prefix="install-os-in-usb-")
    target = os.path.join(target_dir, "OVMF_VARS.fd")
    shutil.copyfile(vars_path, target)
    os.chmod(target, 0o600)
    return target


def check_requirements() -> list[Requirement]:
    """Report which external dependencies of this backend are available."""
    qemu = qemu_binary()
    code, vars_file = find_ovmf(qemu=qemu)
    accel = accelerator()
    return [
        Requirement(
            name="QEMU",
            found=qemu is not None,
            detail=qemu or "qemu-system-x86_64 non trovato nel PATH",
        ),
        Requirement(
            name="Firmware UEFI (OVMF)",
            found=code is not None,
            detail=code or "nessuna coppia di immagini OVMF (codice + variabili) trovata",
        ),
        Requirement(
            name="Variabili UEFI (OVMF VARS)",
            found=vars_file is not None,
            detail=vars_file or "nessuna immagine OVMF_VARS abbinata al codice",
        ),
        Requirement(
            name="Accelerazione hardware",
            found=accel != "tcg",
            detail=accel,
        ),
    ]


def missing_requirements() -> list[Requirement]:
    """Return only the requirements that are not satisfied."""
    return [r for r in check_requirements() if not r.found]


def validate_request(request: InstallRequest) -> None:
    """Raise :class:`BackendError` when the request cannot be carried out."""
    if not request.iso_path:
        raise BackendError("Nessun file ISO selezionato.")
    if not Path(request.iso_path).is_file():
        raise BackendError(f"File ISO non trovato: {request.iso_path}")
    if not request.disk_device:
        raise BackendError("Nessun disco USB selezionato.")
    if not (MIN_MEMORY_MB <= request.memory_mb <= MAX_MEMORY_MB):
        raise BackendError(
            f"Memoria non valida: {request.memory_mb} MB "
            f"(ammessi da {MIN_MEMORY_MB} a {MAX_MEMORY_MB})."
        )
    if not (MIN_CPUS <= request.cpus <= MAX_CPUS):
        raise BackendError(
            f"Numero di CPU non valido: {request.cpus} "
            f"(ammessi da {MIN_CPUS} a {MAX_CPUS})."
        )


def build_command(
    request: InstallRequest,
    ovmf_code: str | None = None,
    ovmf_vars: str | None = None,
) -> list[str]:
    """Build the QEMU command line for ``request``.

    ``ovmf_vars`` must already be a writable per-run copy; see
    :func:`prepare_vars_copy`.
    """
    qemu = qemu_binary() or "qemu-system-x86_64"
    command = [
        qemu,
        "-name", "Install OS in USB",
        "-machine", f"q35,accel={accelerator()}",
        "-cpu", "max",
        "-m", str(request.memory_mb),
        "-smp", str(request.cpus),
    ]
    if ovmf_code:
        command += [
            "-drive",
            f"if=pflash,format=raw,readonly=on,file={ovmf_code}",
        ]
        if ovmf_vars:
            command += ["-drive", f"if=pflash,format=raw,file={ovmf_vars}"]
    # The target drive: AHCI/SATA, because the Windows installer has no
    # virtio drivers.  Caching is disabled so nothing is lost on shutdown.
    command += [
        "-device", "ich9-ahci,id=ahci",
        "-drive",
        f"file={request.disk_device},format=raw,if=none,id=usbtarget,cache=none",
        "-device", "ide-hd,drive=usbtarget,bus=ahci.0,bootindex=1",
        # The ISO, booted once: later reboots continue from the drive.
        "-drive", f"file={request.iso_path},format=raw,if=none,id=installiso,media=cdrom",
        "-device", "ide-cd,drive=installiso,bus=ahci.1,bootindex=0",
        "-boot", "once=d,menu=on",
        # User-mode networking needs no privileges and lets the installer
        # download updates and language packs.
        "-netdev", "user,id=net0",
        "-device", "virtio-net-pci,netdev=net0",
        "-device", "usb-tablet",
        "-usb",
    ]
    return command


class VmBackend:
    """Run an installation inside QEMU and report progress to the caller."""

    def __init__(self) -> None:
        self._process: subprocess.Popen[str] | None = None
        self._cancelled = False
        self._workdir: str | None = None

    # ------------------------------------------------------------------
    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def cancel(self) -> None:
        """Ask the running virtual machine to stop.

        Safe to call from another thread and before the process exists.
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
        """Carry out the installation.  Returns the QEMU exit code."""
        try:
            return self._run(request, progress)
        finally:
            self._cleanup()

    def _run(self, request: InstallRequest, progress: ProgressCallback) -> int:
        progress(0, "Controllo dei requisiti…")
        validate_request(request)

        if qemu_binary() is None:
            raise BackendError(
                "QEMU non è installato. Su Debian/Ubuntu: "
                "sudo apt install qemu-system-x86 ovmf"
            )

        ovmf_code, ovmf_vars_template = find_ovmf(qemu=qemu_binary())
        if ovmf_code is None:
            raise BackendError(
                "Firmware UEFI (OVMF) non trovato. Su Debian/Ubuntu: "
                "sudo apt install ovmf"
            )
        if accelerator() == "tcg":
            progress(None, "Attenzione: accelerazione hardware non disponibile, "
                           "l'installazione sarà molto lenta.")

        progress(10, f"Preparazione del disco {request.disk_device}…")
        for line in unmount.release_disk(request.disk_device):
            progress(None, line)
        if self._cancelled:
            return 0

        self._workdir = tempfile.mkdtemp(prefix="install-os-in-usb-")
        ovmf_vars = (
            prepare_vars_copy(ovmf_vars_template, self._workdir)
            if ovmf_vars_template
            else None
        )

        command = build_command(request, ovmf_code, ovmf_vars)
        elevated = privileges.elevate_command(command)
        progress(20, "Avvio della macchina virtuale…")
        progress(None, "Comando: " + " ".join(elevated))
        progress(None, "Completa l'installazione nella finestra della macchina virtuale.")

        try:
            self._process = subprocess.Popen(
                elevated,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
        except OSError as exc:
            raise BackendError(f"Impossibile avviare QEMU: {exc}") from exc

        progress(30, "Installazione in corso nella macchina virtuale…")
        try:
            assert self._process.stdout is not None
            for raw_line in self._process.stdout:
                line = raw_line.rstrip()
                if line:
                    progress(None, f"QEMU: {line}")
            code = self._process.wait()
        finally:
            # A Windows disk was taken offline to hand it to QEMU; leaving it
            # that way would make the drive invisible in Explorer afterwards.
            for line in unmount.restore_disk(request.disk_device):
                progress(None, line)

        if self._cancelled:
            progress(100, "Installazione annullata.")
            return code
        if code != 0:
            raise BackendError(
                f"QEMU è terminato con codice {code}. "
                "Controlla il registro qui sopra per i dettagli."
            )
        progress(100, "Macchina virtuale chiusa. Il disco è pronto per l'avvio.")
        return code

    # ------------------------------------------------------------------
    def _cleanup(self) -> None:
        self._process = None
        if self._workdir and os.path.isdir(self._workdir):
            shutil.rmtree(self._workdir, ignore_errors=True)
        self._workdir = None
