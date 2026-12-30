# Experiment: an active-image selector on an exFAT volume (#78)

**Status: experiment.** Nothing here is used by the program, and nothing here is an
approved design. It tests one candidate from the discussion in
[#78](https://github.com/hackinglabs-stack/install-os-in-usb/issues/78): the file
name is the only pointer to the active image.

## What it checks

A USB drive with two partitions: an EFI system partition holding a GRUB selector,
and an exFAT volume, readable from Windows and Linux, holding the images:

```
images/system.vtoy           the active image (the one that starts)
images/system-previous.vtoy  the previous version (starts only when chosen)
images/system-new.partial    a candidate being written (never starts)
```

`run.sh` builds the drives as image files and boots each one in QEMU with OVMF.
`serial_drive.py` holds the serial console: it logs it, presses Enter when a case
asks for an explicit choice, and says how QEMU ended (`halted`: the selector
powered off; `timeout`: still waiting; `error N`: anything else). Each case
checks that outcome as well as the console:

| Case | On the drive | Expected | QEMU must end |
|---|---|---|---|
| `present` | active, previous, partial | the active image, by default | halted |
| `absent` | previous, partial | no default; the menu offers the previous version and waits | timeout |
| `absent-chosen` | previous, partial | Enter on that menu starts the previous version | halted |
| `restored` | the previous renamed to active (the rollback), partial | the restored image | halted |
| `none` | only partial | nothing starts | halted |
| `decoy` | a second drive with a matching volume, attached first | the volume of the disk the selector started from | halted |

Each image holds a small FAT partition with a marker file. The selector opens the
image with GRUB's `loopback` and prints the marker on the serial console.

**Which volume.** The selector does not search every disk for the volume: the
first match could be another drive made by the program. GRUB reads `grub.cfg`
from the ESP it started from, so `$root` names that partition (`hd1,gpt1`), and
the volume is partition 2 of the same disk. The `decoy` case attaches another
drive with a matching volume first, as `hd0`.

## What it does not show

- **That Debian boots this way.** GRUB reading a file inside the image is not the
  kernel and initramfs finding their root file system in a file on exFAT. That
  needs either Ventoy with `vtoyboot` or initramfs support of our own. The
  second option is tested in [`experiments/portable-debian`](../portable-debian).
- That the partition number is right for every layout the program will make:
  the selector assumes the volume is partition 2.
- Secure Boot: the selector is an unsigned `grub-mkimage` image.
- Interrupted writes, the lock, Windows: see criteria 2–4 in #78.

## Running it

On Debian or Ubuntu, with `qemu-system-x86 ovmf grub-efi-amd64-bin mtools
exfatprogs exfat-fuse fdisk python3` installed:

```
sudo ./run.sh
```

Root is needed only for a loop device and an exFAT FUSE mount of an image file in
a temporary folder. The scripts never open a physical disk. Without KVM it takes
about three minutes (the `absent` case waits until `WAIT` seconds, default 150).

Results (Ubuntu 24.04 container, QEMU 8.2, OVMF 2024.02, GRUB 2.12, TCG, no KVM):
4/4 PASS on 2026-12-25 with the first four cases; 6/6 PASS on 2026-12-26 with the
exit outcomes, the explicit choice and the decoy drive.
