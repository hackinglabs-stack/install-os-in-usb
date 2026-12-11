"""Rilevazione dei dischi USB/rimovibili, su Linux e Windows."""

from __future__ import annotations

import json
import platform
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class Disk:
    device: str  # es. /dev/sdb oppure \\.\PhysicalDrive2
    model: str
    size_gb: float
    removable: bool


def list_removable_disks() -> list[Disk]:
    system = platform.system()
    if system == "Linux":
        return _linux_disks()
    if system == "Windows":
        return _windows_disks()
    return []


def _linux_disks() -> list[Disk]:
    try:
        out = subprocess.run(
            ["lsblk", "-J", "-b", "-d", "-o", "NAME,MODEL,SIZE,RM,TRAN,TYPE"],
            capture_output=True, text=True, check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return []
    disks: list[Disk] = []
    for dev in json.loads(out).get("blockdevices", []):
        if dev.get("type") != "disk":
            continue
        is_usb = dev.get("tran") == "usb" or bool(dev.get("rm"))
        if not is_usb:
            continue
        disks.append(Disk(
            device=f"/dev/{dev['name']}",
            model=(dev.get("model") or "Sconosciuto").strip(),
            size_gb=int(dev.get("size") or 0) / 1e9,
            removable=True,
        ))
    return disks


def _windows_disks() -> list[Disk]:
    cmd = (
        "Get-Disk | Where-Object { $_.BusType -eq 'USB' } | "
        "Select-Object Number, FriendlyName, Size | ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return []
    if not out:
        return []
    data = json.loads(out)
    if isinstance(data, dict):
        data = [data]
    return [
        Disk(
            device=f"\\\\.\\PhysicalDrive{d['Number']}",
            model=d.get("FriendlyName") or "Sconosciuto",
            size_gb=int(d.get("Size") or 0) / 1e9,
            removable=True,
        )
        for d in data
    ]
