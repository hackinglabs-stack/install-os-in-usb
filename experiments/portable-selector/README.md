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

`run.sh` builds four drives as image files and boots each one in QEMU with OVMF:

| Case | On the volume | Expected |
|---|---|---|
| `present` | active, previous, partial | the active image, by default |
| `absent` | previous, partial | no default: the previous version only if chosen |
| `restored` | the previous renamed to active (the rollback), partial | the restored image |
| `none` | only partial | nothing starts |

Each image holds a small FAT partition with a marker file. The selector opens the
image with GRUB's `loopback` and prints the marker on the serial console.

## What it does not show

- **That Debian boots this way.** GRUB reading a file inside the image is not the
  kernel and initramfs finding their root file system in a file on exFAT. That
  needs either Ventoy with `vtoyboot` or initramfs support of our own, and is the
  next question for #78.
- The interactive choice of the previous version (the `absent` case only checks
  that nothing starts by itself).
- Secure Boot: the selector is an unsigned `grub-mkstandalone` image.
- Interrupted writes, the lock, Windows: see criteria 2–4 in #78.

## Running it

On Debian or Ubuntu, with `qemu-system-x86 ovmf grub-efi-amd64-bin mtools
exfatprogs exfat-fuse fdisk` installed:

```
sudo ./run.sh
```

Root is needed only for a loop device and an exFAT FUSE mount of an image file in
a temporary folder. The script never opens a physical disk. Without KVM it takes
about three minutes (the `absent` case waits until `WAIT` seconds, default 150).

Result on 2026-12-25 (Ubuntu 24.04 container, QEMU 8.2, OVMF 2024.02, GRUB 2.12,
TCG, no KVM): all four cases PASS.
