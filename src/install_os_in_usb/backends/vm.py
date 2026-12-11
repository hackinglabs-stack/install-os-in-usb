"""Backend VM: installazione tramite QEMU con disco USB fisico."""

from __future__ import annotations

import shutil


def qemu_binary() -> str | None:
    """Restituisce il percorso di qemu-system-x86_64, se installato."""
    return shutil.which("qemu-system-x86_64")


def build_command(iso: str, disk_device: str, memory_mb: int = 4096, cpus: int = 2) -> list[str]:
    """Costruisce la riga di comando QEMU (UEFI, disco fisico raw, ISO come CD)."""
    qemu = qemu_binary() or "qemu-system-x86_64"
    return [
        qemu,
        "-machine", "q35,accel=kvm:whpx:tcg",
        "-cpu", "host",
        "-m", str(memory_mb),
        "-smp", str(cpus),
        "-drive", f"file={disk_device},format=raw,if=virtio,cache=none",
        "-cdrom", iso,
        "-boot", "order=d",
        "-usb", "-device", "usb-tablet",
        "-display", "sdl",
    ]
