# Experiment: one Debian installation, started natively and in a window (#78)

**Status: experiment.** Nothing here is used by the program, and nothing here is an
approved design. It follows [`experiments/portable-selector`](../portable-selector),
which showed that a GRUB selector on the drive's ESP finds the active image on an
exFAT volume. That experiment did not show that Debian can boot this way. This one
tests that next step on image files in QEMU. It is not a test on real hardware.

## The question

Can **one** Debian installation, kept as a RAW image file `images/system.vtoy` on
an exFAT volume (readable from Windows and Linux), start in both of these ways?

- **native**: the drive's ESP holds a GRUB selector. It opens the image with
  `loopback` and loads the kernel and initrd from inside it. The selector puts a
  marker on the kernel command line:
  `install_os_in_usb.volume=<exFAT serial> install_os_in_usb.image=/images/system.vtoy`.
  A small initramfs script (`guest/local-top`, with `guest/hook`) mounts that exFAT
  volume and attaches the image with its partitions. The ordinary
  `root=UUID=...` of the installed system is then found inside the file. This is
  what a physical UEFI boot from the drive would do.
- **window**: QEMU uses the image file itself as its virtual disk. The image's own
  ESP (`boot-window.cfg`) starts the same system with no marker, and the initramfs
  script does nothing. This is what the launcher would do.

The same `root=UUID` works both ways: the root file system is the same partition,
seen as `/dev/loop0p2` natively and `/dev/vda2` in the window. Natively, the script
does not let the UUID pick any disk: it hands the initramfs the partition **of the
loop device it attached** whose UUID matches. Another disk with the same file
system UUID can therefore not become the root.

## The cases

`run.sh` builds the drive as an image file and boots it 10 times with OVMF. A bench
agent in the guest (`guest/bench-agent`) reads its action from a small FAT disk
labelled `BENCHCTL`. It writes marker files in `/root`, reports with `BENCH:`
lines on the serial console and powers off. After each boot, `fsck.exfat -n`
checks the volume. A case passes only if the volume needs no repair.

| Case | Boot | Action | Expected |
|---|---|---|---|
| `native-write-a` | native | write A | root `/dev/loop0p2`, volume `/dev/vda2` exFAT, marker present, files: A |
| `window-sees-a` | window, `snapshot=on` | write B | root `/dev/vda2`, no marker, files: A B |
| `native-discarded` | native | `update-initramfs -u` | files: A (B was discarded); the rebuilt initrd still holds the script |
| `native-new-initrd` | native, with the rebuilt initrd | write C | files: A C |
| `window-sees-c` | window, `snapshot=on` | none | files: A C |
| `wrong-volume` | native, marker names a volume that is not there | write X | the initramfs stops (`volume 0000-0000 not found`); the agent never runs |
| `bad-image-path` | native, image path with `..` | write X | the initramfs stops (`refused image path`); the agent never runs |
| `still-a-c` | native, selector as shipped | none | files: A C (no X) |
| `decoy-root` | native, another disk with the root's UUID attached first | write D | root `/dev/loop0p2` (not the decoy), volume `/dev/vdb2`, files: A C D |
| `wrong-root` | native, `root=UUID` not inside the image | write X | the initramfs stops (`not inside /images/system.vtoy`) |

`snapshot=on` is only a stand-in for **Discard** in this bench. It is **not** the
session engine of #80 (encrypted QCOW2 overlay per session, Save/Discard,
integrity checks), and it does not satisfy the criteria agreed in #78.

## Results

**10/10 PASS on 2026-12-30** (Ubuntu 24.04 container, no KVM, TCG; QEMU 8.2.2,
OVMF 2024.02, GRUB 2.12, exfat-fuse 1.4.0; guest: Debian 13 "trixie" minbase,
kernel 6.12.117+deb13-amd64). The first 8 cases had passed three times on
2026-12-29. That was before the root was tied to the loop device and before the
clean-volume rule. One full run takes about 7 minutes. Most boots
reach power-off in about 25 seconds of guest time. Rebuilding the initrd under TCG
takes about 2 minutes.

What this shows, on image files in QEMU only:

- The Debian kernel and initramfs find their root file system inside a file on
  exFAT with a short initramfs-tools script of our own (about 75 lines). Native
  boots did not need Ventoy or `vtoyboot`.
- Writes made in a native boot are in the image file afterwards, and the window
  sees them (A). With a temporary overlay, writes made in the window do not reach
  the image (B).
- `update-initramfs -u` inside the system keeps the script in the new initrd.
  The next native boot works with it. Installing a new kernel package runs the
  same step. That was **not** tested here: the guest has no network.
- A marker that cannot be honoured stops the boot (wrong volume, bad image path,
  root not inside the image). Nothing starts from another disk. With a decoy file
  system that has the same UUID, the root still comes from the selected image.
  This bench does not show whether the earlier version, without that tie, would
  have picked the decoy.
- The kernel marker is the one proposed in #78 for the launcher's
  "this PC runs from the same image" check (#102): a launcher started on a PC that
  booted natively from the drive finds `install_os_in_usb.volume=` in
  `/proc/cmdline`.

## What it does not show

- **Real hardware**, real USB sticks, Secure Boot (the GRUB image is unsigned,
  and the kernel is loaded with GRUB's `linux` command), other firmware.
- **The session engine** (#80) and the Save/Discard dialog: see above.
- **Clean unmount of the volume.** At power-off, systemd cannot unmount the exFAT
  volume, because the loop device on it holds the root file system. It logs
  `Failed unmounting /run/install-os-in-usb/volume` and powers off after its
  final sync. `fsck.exfat -n` found the volume clean after every boot here. An
  abrupt power loss or unplugging the stick was not tested.
- **Two drives with the same exFAT serial** (for example a stick cloned with
  `dd`). The initramfs looks the volume up by serial in `/dev/disk/by-uuid`. GRUB
  picks the boot disk's own volume, but the initramfs could find the other one
  first. A later version should also check the partition's GPT identity. (The
  root itself is tied to the loop device, see `decoy-root`.)
- A kernel package upgrade, `systemd-boot`, other distributions, Windows as the
  installed system.
- Performance: a loop device on exFAT through the kernel driver, on a USB stick.

## Running it

On Debian or Ubuntu, with `debootstrap debian-archive-keyring qemu-system-x86
ovmf grub-efi-amd64-bin mtools exfatprogs exfat-fuse fdisk e2fsprogs` installed:

```
sudo ./run.sh
```

Root is needed for `debootstrap` and `chroot`, for loop devices and for exFAT FUSE
mounts of image **files** in a temporary folder. The script never opens a
physical disk. The first run downloads a minimal Debian from `deb.debian.org` and
keeps it in `CACHE` (default `/var/tmp/portable-debian-cache`).
Set `LOGS=<folder>` to keep the serial console of each boot.
