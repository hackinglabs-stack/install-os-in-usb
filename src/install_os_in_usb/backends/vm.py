"""VM backend: installation through QEMU with the USB drive as a physical disk."""

from __future__ import annotations

import shutil


def qemu_binary() -> str | None:
    """Return the path to qemu-system-x86_64, if it is installed."""
    return shutil.which("qemu-system-x86_64")


def build_command(iso: str, disk_device: str, memory_mb: int = 4096, cpus: int = 2) -> list[str]:
    """Build the QEMU command line (UEFI, raw physical disk, ISO as CD-ROM)."""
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
