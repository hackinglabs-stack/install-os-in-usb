# Install OS in USB

[![CI](https://github.com/hackinglabs-stack/install-os-in-usb/actions/workflows/ci.yml/badge.svg)](https://github.com/hackinglabs-stack/install-os-in-usb/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/hackinglabs-stack/install-os-in-usb?include_prereleases)](https://github.com/hackinglabs-stack/install-os-in-usb/releases)
[![License: GPL v3](https://img.shields.io/badge/license-GPLv3-blue.svg)](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/LICENSE)
[![Good first issues](https://img.shields.io/github/issues/hackinglabs-stack/install-os-in-usb/good%20first%20issue?color=7057ff&label=good%20first%20issues)](https://github.com/hackinglabs-stack/install-os-in-usb/labels/good%20first%20issue)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/CONTRIBUTING.md)

🇮🇹 [Versione italiana](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/README.it.md)

Install a complete operating system (Windows or Linux) on an external USB drive
starting from an ISO file, from Windows 11 or Ubuntu/Debian, with a graphical interface.

> ## ⚠ BETA — v0.7.0, under development and testing
>
> **This program erases the drive you point it at.** Use it only with drives and
> data you can afford to lose, and keep a backup.
>
> On 2026-12-15 virtual machine mode finished its **first installation on real
> hardware** (Ubuntu 24.04), and that drive then **booted on another PC**, a Lenovo
> notebook — with no network there, because the system was set up inside a virtual
> machine ([#55](https://github.com/hackinglabs-stack/install-os-in-usb/issues/55)). The offline modes have never run outside this
> repository. Every run is a test; if something goes wrong, please
> [tell us about it](https://github.com/hackinglabs-stack/install-os-in-usb/issues/1) — that is exactly what this stage is for.
>
> What works today: **VM mode** (any ISO, with optional emulated TPM 2.0 and Secure
> Boot for Windows 11), **offline Debian/Ubuntu mode** from a Linux host and
> **offline Windows mode** from a Windows host, both without a virtual machine.

## 🙌 We are looking for testers and contributors!

Help us improve Install OS in USB. We are looking for Windows and Linux users
willing to test the software, report bugs, suggest improvements and contribute to
this open-source project.

Testing on real hardware is the single most useful thing you can do right now, and
it needs no code: a [hardware report](https://github.com/hackinglabs-stack/install-os-in-usb/issues/new?template=hardware_report.yml) saying whether a drive booted on
your machine is as valuable as a patch. If you do want to write code, the
[contributing guide](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/CONTRIBUTING.md) and the
[`good first issue`](https://github.com/hackinglabs-stack/install-os-in-usb/labels/good%20first%20issue) label are the place to start.

## Download

Every release carries ready-made packages, so neither Python nor pip is needed.

### [⬇ Download version 0.7.0](https://github.com/hackinglabs-stack/install-os-in-usb/releases/tag/v0.7.0)

Click the file for your system to download it; the link above is the release page,
with the notes. All releases so far are betas published as pre-releases, which
GitHub's "latest release" link skips, so the files are linked here directly.
`<ver>` in the commands below is the release version, here `0.7.0`:

| Package | For | File |
|---|---|---|
| Windows installer | Windows 10/11, 64-bit | [`install-os-in-usb-0.7.0-setup.exe`](https://github.com/hackinglabs-stack/install-os-in-usb/releases/download/v0.7.0/install-os-in-usb-0.7.0-setup.exe) |
| Windows portable | Windows 10/11, 64-bit, nothing to install | [`install-os-in-usb-0.7.0-windows-x64.zip`](https://github.com/hackinglabs-stack/install-os-in-usb/releases/download/v0.7.0/install-os-in-usb-0.7.0-windows-x64.zip) |
| AppImage | 64-bit (x86_64) Linux with glibc 2.34+: Ubuntu 22.04, Debian 12, Fedora 35 or newer | [`install-os-in-usb-0.7.0-x86_64.AppImage`](https://github.com/hackinglabs-stack/install-os-in-usb/releases/download/v0.7.0/install-os-in-usb-0.7.0-x86_64.AppImage) |
| Debian package | Debian 12, Ubuntu 24.04 LTS or newer, 64-bit (PySide6 included) | [`install-os-in-usb_0.7.0_amd64.deb`](https://github.com/hackinglabs-stack/install-os-in-usb/releases/download/v0.7.0/install-os-in-usb_0.7.0_amd64.deb) |
| Fedora package | Fedora (current releases) | [`install-os-in-usb-0.7.0-1.noarch.rpm`](https://github.com/hackinglabs-stack/install-os-in-usb/releases/download/v0.7.0/install-os-in-usb-0.7.0-1.noarch.rpm) |
| Arch Linux package | Arch Linux and derivatives | [`install-os-in-usb-0.7.0-1-any.pkg.tar.zst`](https://github.com/hackinglabs-stack/install-os-in-usb/releases/download/v0.7.0/install-os-in-usb-0.7.0-1-any.pkg.tar.zst) |

The packages contain the program, not the system tools it drives: QEMU, the UEFI
firmware and the partitioning tools come from your system, as listed under
[Requirements](https://github.com/hackinglabs-stack/install-os-in-usb#requirements).

**Windows** (`-setup.exe` or `-windows-x64.zip`)

- The installer adds a Start-menu entry; the zip is the same program, to unpack
  anywhere. Either way it always starts as administrator, so Windows asks for
  confirmation (UAC) every time: writing a whole drive needs those rights.
- Unpack the zip only where other users of the PC cannot write (your own profile,
  not a shared folder): the program always runs as administrator, so whoever can
  replace a file in its folder can run code as administrator. The installer puts it
  in Program Files, which is protected.
- Close the program before installing a newer version or uninstalling it: Setup asks
  you to, and waits.
- VM mode needs [QEMU for Windows](https://www.qemu.org/download/#windows), which is
  not included; the installer links to it. Install it in its default folder
  (`C:\Program Files\qemu`) or put it on the `PATH`. Offline Windows mode needs
  nothing else: `diskpart`, DISM and `bcdboot` come with Windows.
- The executable is not code-signed yet, so the first start may show "Windows
  protected your PC" (SmartScreen): click **More info**, then **Run anyway**.

**AppImage** (`-x86_64.AppImage`)

```bash
chmod +x install-os-in-usb-<ver>-x86_64.AppImage
./install-os-in-usb-<ver>-x86_64.AppImage
```

- The AppImage mounts itself through FUSE. If it stops with a FUSE error, start it
  with `--appimage-extract-and-run` or install FUSE as the
  [AppImage documentation](https://docs.appimage.org/user-guide/troubleshooting/fuse.html)
  explains.
- Install the host tools from your distribution: on Debian/Ubuntu
  `sudo apt install qemu-system-x86 ovmf` (plus `swtpm` for Windows 11) for VM mode,
  `sudo apt install parted dosfstools e2fsprogs squashfs-tools util-linux udev` for
  offline Debian/Ubuntu mode.
- On an X11 session the window also needs `libxcb-cursor0`, which a stock
  Ubuntu 22.04 lacks: `sudo apt install libxcb-cursor0`.
- Offline Debian/Ubuntu mode needs root:
  `sudo -E ./install-os-in-usb-<ver>-x86_64.AppImage`. Started without root, the
  program shows that command with the file's actual path.
- `sudo -E` runs the file as root. Keep it in a folder only you can write to, and
  start it that way only if you downloaded it from the releases page: everything in
  that file runs with root's rights.

**Debian package** (`_amd64.deb`, Debian 12, Ubuntu 24.04 LTS or newer)

```bash
sudo apt install ./install-os-in-usb_<ver>_amd64.deb
```

- The `./` matters: it tells apt to install the file rather than look the name up
  in the archive. apt downloads and installs every dependency along with it: QEMU,
  the UEFI firmware, the partitioning tools and the system libraries.
- PySide6 (Qt) is inside the package, in `/usr/lib/install-os-in-usb`, so it does
  not matter whether your release has PySide6 packages of its own.
- Installed with `dpkg -i` instead, nothing is downloaded: finish with
  `sudo apt -f install`.
- The program appears in the applications menu as **Install OS in USB** and as the
  `install-os-in-usb` command. Offline Debian/Ubuntu mode needs root:
  `sudo -E install-os-in-usb`.

**Fedora package** (`.noarch.rpm`)

```bash
sudo dnf install ./install-os-in-usb-<ver>-1.noarch.rpm
```

dnf downloads every dependency from Fedora's repositories, PySide6 (`python3-pyside6`)
and QEMU included.

**Arch Linux package** (`.pkg.tar.zst`)

```bash
sudo pacman -U ./install-os-in-usb-<ver>-1-any.pkg.tar.zst
```

pacman downloads every dependency from the Arch repositories, PySide6 (`pyside6`)
and QEMU included. The packages are not signed, so pacman may ask you to confirm.

**For bug reports**, `install-os-in-usb --version` prints the version and
`install-os-in-usb --self-test` checks that the build works: it loads every module,
checks each mode's requirements and builds the window without showing it, ending in
`OK`. With the AppImage, run the file itself with those options. The Windows
executable has no console window, so it prints only when its output goes to a file:
from an administrator terminal, run
`& "C:\Program Files\Install OS in USB\install-os-in-usb.exe" --self-test > self-test.txt`
and open `self-test.txt`. On every system the
**Salva registro…** button saves the log with the version, the system and the
selected mode's requirements at the top.

The pip route under [Installation (development)](https://github.com/hackinglabs-stack/install-os-in-usb#installation-development) stays,
for developers and for systems without a package.

## What it is for

Install OS in USB prepares a **bootable drive with a complete, installed operating
system**, Windows or Linux, from the system's ISO file or its disk image. It is not a
"live" stick: the system is really installed, with your account, your programs and
your files, and every change stays.

The target can be a USB stick, an **external USB hard disk or SSD** (recommended: an
SSD on USB 3.0 or faster), or an **internal SATA or M.2 SSD**. An internal SSD is
connected through a USB adapter **only while the program prepares it**: then it is
fitted in the PC and works like any internal disk.

### How the prepared drive is used

1. **Boot from USB.** Plug the drive into a PC, restart it and choose the USB drive
   in the firmware's boot menu: the PC starts the system installed on the drive and
   runs it on its own hardware.
2. **Internal disk.** Take the SATA or M.2 SSD out of the adapter, fit it in the PC's
   SATA or M.2 slot and switch the PC on: the UEFI firmware boots it like any
   internal disk, with no USB stick or adapter involved. The PC finds the operating
   system already installed; all that is left is adding that machine's drivers and
   the software you need. If the PC has other disks, choose this one in the boot
   menu or put it first in the firmware's boot order.

### Being studied and developed: portable run in a window

A third way of using the drive is being studied and developed: starting the
operating system installed on the USB device inside a virtual machine, directly from
a PC that is already running, without restarting it. Plug in the USB drive, the
program opens a window (QEMU) and the system installed on the drive starts there:
not a live version, but that very system, in which you work and save files as on
any computer. When you close it, you will be able to **save** your data and changes
or **discard** them: then the drive will stay as it was before the session, and the
program will also delete the temporary files and logs it left on the host computer.

One limit to know now: the program can remove its own traces, but it cannot promise
that the host keeps no others (system logs, paging files, data an SSD keeps
internally after a deletion). This feature is not available yet; the study and the
work are tracked in [#78](https://github.com/hackinglabs-stack/install-os-in-usb/issues/78).

### Examples

- **Your computer in your pocket:** an external drive with your own operating system,
  files and programs, ready to start anywhere.
- **Repair centres and IT technicians:** prepare an SSD with the system already
  installed and fit it in a customer's PC, or boot a known-good system from USB to
  **test the hardware** and tell a faulty component from a broken installation.
- **Diagnosing and repairing** operating systems, **data recovery** and **network
  analysis**, with the tools installed on the portable drive and nothing to install
  on the PC under examination.
- **Forensic analysis:** a working environment outside the PC being examined. Its
  internal disk stays untouched only if it is never mounted read-write; Windows
  installed by the program keeps the internal disks of the PC it starts on offline.
  Analysis with legal value still needs its own procedures and write blockers.
- **Privacy and security:** a system of your own, separate from the one on the
  computer you are using.
- **Trying a system** (a new Windows version, a Linux distribution, ChromeOS Flex)
  without touching the PC's internal disk, or **giving an old PC a new life**.

### In short

1. Open the program.
2. Pick the ISO file (Windows 10/11, Ubuntu, Debian, other distributions) or the
   disk image (ChromeOS Flex, FydeOS).
3. Pick the target drive.
4. Follow the installation in a window: language, user, password, and so on.
5. When it finishes, the drive boots on any (UEFI) PC.

## Preview

> Screenshots of the real window, rendered with simulated drives and a sample ISO
> name: no drive was written.

| Ready: image, drive and summary | Installation in progress (VM mode) |
|---|---|
| ![Ready](https://raw.githubusercontent.com/hackinglabs-stack/install-os-in-usb/main/docs/img/preview-1-start.png) | ![Installing](https://raw.githubusercontent.com/hackinglabs-stack/install-os-in-usb/main/docs/img/preview-2-installing.png) |

| After the installation | Offline Debian/Ubuntu mode: the account to create |
|---|---|
| ![Finished](https://raw.githubusercontent.com/hackinglabs-stack/install-os-in-usb/main/docs/img/preview-3-finished.png) | ![Offline mode](https://raw.githubusercontent.com/hackinglabs-stack/install-os-in-usb/main/docs/img/preview-4-offline.png) |

| The confirmation before erasing | Dark theme |
|---|---|
| ![Confirmation](https://raw.githubusercontent.com/hackinglabs-stack/install-os-in-usb/main/docs/img/preview-5-confirm.png) | ![Dark theme](https://raw.githubusercontent.com/hackinglabs-stack/install-os-in-usb/main/docs/img/preview-6-dark-theme.png) |

With a high-contrast theme turned on in the system, the window keeps the system's
colours and drops its own theme and illustration.

## How it works

Four modes: one that works for every system, two offline ones that write the drive
directly, and one that writes a ready-made disk image:

| Mode | Supported systems | How |
|---|---|---|
| **VM** (generic engine) | Any ISO | Runs the native installer inside QEMU, with the USB drive passed through as a raw physical disk. The installation happens inside the program's window. |
| **Offline Debian/Ubuntu** (fast) | Debian/Ubuntu live ISOs, from a Linux host | Extracts the system from the ISO straight onto the drive and configures user, language and bootloader without a virtual machine. Pick the mode, fill in the account form, and the drive is written directly. |
| **Offline Windows** (fast) | Windows 10/11 ISOs, from a Windows host | Applies one edition of the image with DISM, writes the boot files with `bcdboot` and an answer file with your account, so the first boot goes straight to your desktop. No Setup, so no TPM or Secure Boot bypass is needed. |
| **Disk image** | ChromeOS Flex, FydeOS and other `.bin`/`.img` images, from Linux or Windows | Writes the image to the drive as it is, also from a `.zip`, `.xz` or `.gz`, then reads the drive back and checks the bytes match. |

### Which mode should I use?

| You want to… | Mode |
|---|---|
| Install Windows 10/11 and you are on Windows | **Offline Windows**: the fastest, the first boot goes straight to the desktop |
| Install Windows from Linux | **Virtual machine** |
| Install Debian or Ubuntu on a drive used on several PCs | **Offline Debian/Ubuntu** (from Linux) |
| Install another Linux distribution, or any other system | **Virtual machine** |
| Prepare a drive with ChromeOS Flex or FydeOS | **Disk image** (from Linux or Windows) |

## Requirements

- **Linux host** (Ubuntu 22.04+ / Debian 12+): `qemu-system-x86`, `ovmf`, `squashfs-tools`, `parted`, `polkit`, `udisks2`. Optional: `swtpm` for Windows 11. Python 3.11+ only when running from source.
- **Windows 11 host**: run as administrator. VM mode needs QEMU for Windows; offline Windows mode only uses tools Windows already has (`diskpart`, `DISM`, `bcdboot`). Python 3.11+ only when running from source.

## Installation

```bash
pip install install-os-in-usb
install-os-in-usb                # or: python -m install_os_in_usb
```

[![PyPI](https://img.shields.io/pypi/v/install-os-in-usb)](https://pypi.org/project/install-os-in-usb/)

This installs the program, **not** the system tools it drives. QEMU, the UEFI
firmware and the rest of the list above still have to be installed separately;
the **Check before writing** button tells you what is missing. Self-contained
packages — an AppImage, a `.deb` and a Windows installer — arrive with v0.4.

## Installation (from source, for development)

```bash
git clone https://github.com/hackinglabs-stack/install-os-in-usb.git
cd install-os-in-usb
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
install-os-in-usb                # or: python -m install_os_in_usb
```

## Project layout

```
src/install_os_in_usb/
├── __main__.py        # entry point
├── gui/               # PySide6 (Qt) interface
├── core/              # disk detection and safety checks, privileges, ESP check, log report
└── backends/          # installation engines: vm (QEMU), linux_offline, windows_offline
docs/                  # technical documentation and roadmap
tests/                 # automated tests
```

## Roadmap

- [x] **v0.1** – GUI, USB drive detection, ISO selection, installation via QEMU (any OS), optional TPM 2.0 and Secure Boot — [polish in progress](https://github.com/hackinglabs-stack/install-os-in-usb/milestone/5)
- [x] **v0.2** – Offline mode for Debian/Ubuntu with user creation, reachable from the interface
- [x] **[v0.3](https://github.com/hackinglabs-stack/install-os-in-usb/milestone/2)** – Offline mode for Windows 10/11 from a Windows host (DISM + bcdboot + unattend.xml), portable installs and boot check in VM mode, drive safety checks
- [x] **[v0.4](https://github.com/hackinglabs-stack/install-os-in-usb/milestone/3)** – Packages: AppImage and `.deb` for Linux, installer and portable zip for Windows
- [x] **[v0.5](https://github.com/hackinglabs-stack/install-os-in-usb/milestone/4)** – Interface internationalisation: the program speaks the computer's language (English or Italian, English for any other). Translations into more languages are welcome — see [CONTRIBUTING](CONTRIBUTING.md#adding-a-language) · *the visual redesign planned with it has not started and moves to the road to v1.0*
- [x] **[v0.6](https://github.com/hackinglabs-stack/install-os-in-usb/milestone/8)** – ChromeOS Flex and FydeOS disk images, from Linux ([#77](https://github.com/hackinglabs-stack/install-os-in-usb/pull/77)) and Windows ([#79](https://github.com/hackinglabs-stack/install-os-in-usb/pull/79)) and a wired network on other PCs for Linux drives made in VM mode ([#75](https://github.com/hackinglabs-stack/install-os-in-usb/pull/75))
- [x] **v0.7** – The result of an installation stays on screen ([#92](https://github.com/hackinglabs-stack/install-os-in-usb/pull/92)), an identical USB stick plugged in instead is refused on Linux ([#93](https://github.com/hackinglabs-stack/install-os-in-usb/pull/93)), the window follows the system's high-contrast theme ([#96](https://github.com/hackinglabs-stack/install-os-in-usb/pull/96)), and on Windows QEMU ends with the program ([#94](https://github.com/hackinglabs-stack/install-os-in-usb/pull/94))
- [ ] **[v0.8](https://github.com/hackinglabs-stack/install-os-in-usb/milestone/9)** – Portable run: the system installed on the drive starts in a window on any PC, with a choice between saving and discarding the changes ([#78](https://github.com/hackinglabs-stack/install-os-in-usb/issues/78)) · *planned for v0.7, moved here: only its first pieces are in v0.7*
- [ ] **v1.0** – First stable release

## Using VM mode

1. Install the requirements listed above.
2. Start the program, pick the ISO and the target drive and press **Check before
   writing**: it checks that QEMU and the UEFI firmware were found, that the image
   reads as expected, that the method runs on this computer and that the system
   fits on the drive. It writes nothing.
3. Pick the ISO and the target drive, then choose **Review and confirm**, type
   the confirmation word and click **Erase and install**. All data on the drive will be erased.
4. The installer of the chosen operating system opens in a QEMU window. Complete
   it as you would on a normal PC.
5. Close the virtual machine when the installation has finished. The drive now
   boots on other (UEFI) machines.

**The installed system is set up for the virtual machine's hardware**, because the
installer only ever sees the virtual machine: a virtio network card and a SATA disk.
On the real PC some devices, the network especially, may need drivers or firmware
installed afterwards ([#55](https://github.com/hackinglabs-stack/install-os-in-usb/issues/55)). For Debian and Ubuntu, the offline mode is the
one built for a drive that moves between PCs. The window reminds you of this in its
log when you choose a Linux live ISO in VM mode, before anything is erased.

**From a Linux computer, the wired network is fixed when the virtual machine
closes.** Some installers (Ubuntu Server, Debian without a desktop) configure the
virtual machine's network card by its name, so on another PC no card was
configured at all. After the virtual machine closes, the program looks for the
installed system on the drive — it may ask for your password again — and, only if
NetworkManager is not in charge, adds one file that gives any wired card an address
by DHCP. It changes nothing else; Wi-Fi is not covered.

**Windows 11 ISOs** need a TPM 2.0 **and Secure Boot**. When `swtpm` is installed
(Debian/Ubuntu: `sudo apt install swtpm`) the virtual machine provides an emulated
TPM automatically. For Secure Boot, tick **Secure Boot** in the advanced options:
the virtual machine then uses a Secure-Boot-capable UEFI firmware (Debian/Ubuntu:
`sudo apt install ovmf`). With both in place, Windows 11 installs without the
`Shift+F10` registry bypass; without them, the bypass still works.

**Windows ISOs also get a small answer file**, on a tiny virtual USB stick the
installer reads by itself. It answers none of the installer's questions; it only
makes the result portable: no automatic BitLocker encryption (which would tie the
drive to the *emulated* TPM and ask for the recovery key on the first real PC), no
hibernation, and the internal disks of the PCs it boots on stay offline.

**When the virtual machine closes**, the program checks the drive's EFI partition
for `EFI\BOOT\BOOTX64.EFI`, the file every PC starts from a drive it has never
seen. Boot entries the installer created lived in the virtual machine's own
firmware and are gone, so if that file is missing the installed bootloader is
copied there, and the log says so.

**On Windows, a USB stick is not taken offline.** Windows takes other drives
offline for the virtual machine, but refuses for removable media, which most USB
sticks are. The program then locks and dismounts every volume of the stick instead
and keeps them locked until the virtual machine closes
([#82](https://github.com/hackinglabs-stack/install-os-in-usb/issues/82)). So close
any window showing the stick's files before you start: if a program keeps one of its
volumes in use, the installation stops before anything is written. When the virtual
machine closes, Windows may offer to format partitions of the drive it cannot read;
choose **Cancel**. If the program itself closes while the virtual machine is
running, the virtual machine closes with it, because the stick would no longer be
locked ([#86](https://github.com/hackinglabs-stack/install-os-in-usb/issues/86)).
Locking a stick for the virtual machine has been tested only with stand-ins so far,
not with a real stick.

## Using offline Debian/Ubuntu mode

Faster than VM mode, because nothing is emulated: the live system inside the ISO
is written straight onto the drive. **Linux host only**, and it needs root: started
without it, the program tells you the exact command for the build you use
(`sudo -E` followed by the AppImage's path, or `sudo -E install-os-in-usb`).

1. Install the tools: `sudo apt install parted dosfstools e2fsprogs squashfs-tools util-linux udev`
2. Start the program and pick **Offline Debian/Ubuntu (senza macchina virtuale)**
   in the mode box. The account form replaces the virtual machine options.
3. Fill in the name, user name, password, computer name, system language and time
   zone. These are what the installed system will have — nothing asks again later,
   because there is no installer to ask. A password is required: without one the
   account is created locked and nobody can log in.
4. Pick the ISO (a Debian or Ubuntu **live** image, the kind that contains
   `casper/filesystem.squashfs` or `live/filesystem.squashfs`) and the drive, then
   choose **Review and confirm**, type the confirmation word and click **Erase and install**.
5. The drive is partitioned (GPT: an ESP plus an ext4 root), the system is
   extracted, the live layer is removed and a removable UEFI GRUB is installed, so
   the drive boots on machines it has never seen.

Pressing **Check before writing** reports this mode's own tools, not QEMU's: the
check follows whichever mode is selected.

The bootloader is GRUB at the removable media path `EFI/BOOT/BOOTX64.EFI`, behind
the signed shim when the image carries one (so the drive also starts with Secure
Boot on), and no boot entry is written into any PC's firmware. The initramfs is
built generic, with the USB drivers other PCs need.

## Using offline Windows mode

Faster than VM mode and with no questions during the installation: Windows is
applied straight onto the drive. **Windows host only** (Windows 10 or 11), and the
program has to be started as administrator, which the Windows package always is.
From Linux, install Windows with VM mode.

1. Start the program as administrator and pick **Offline Windows** in the mode box.
2. Fill in the account form: name, user name (up to 20 characters), password,
   computer name (up to 15 letters, digits or hyphens), language and time zone. In
   **Edizione di Windows** you can name the edition to install (Pro, Home,
   Education…); left empty, Pro is used when the ISO has it.
3. Pick a Windows ISO downloaded from Microsoft (it contains `sources\install.wim`
   or `sources\install.esd`) and the drive, then choose **Review and confirm**, type
   the confirmation word and click **Erase and install**. Windows requires at
   least 32 GB. A USB SSD is much faster. Windows can struggle to boot from USB
   sticks that report themselves as removable.
4. The drive is partitioned (GPT: EFI, MSR, Windows), the edition is applied, then
   the answer file, the SAN policy and the boot files are written.
5. On the first boot Windows prepares the devices and creates your account by
   itself, which takes a few minutes and a reboot or two; only the privacy
   questions are left for you.

Like VM mode, the drive gets no automatic BitLocker encryption, no hibernation,
and the internal disks of the PCs it boots on stay offline.

## Writing a disk image (ChromeOS Flex, FydeOS)

ChromeOS Flex and FydeOS are not distributed as ISOs but as images of a whole disk
(`.bin`, `.img`), usually zipped. Their makers have them written to a USB drive
unchanged; the drive then starts the system, to try it or to install it on the PC's
internal disk. The **Disk image as it is** mode does exactly that, from Linux or
Windows:

1. Choose the mode, then the image. `.bin`, `.img` and `.raw` are accepted, also
   packed as `.zip`, `.xz` or `.gz`: there is no need to unpack them first.
2. Choose the drive (16 GB or more for ChromeOS Flex) and type the confirmation
   word. On Linux the system asks for your password; on Windows the program must
   already run as administrator, as the installed program always does.
3. The image is written, then read back from the drive and compared with what was
   sent (SHA-256): the run ends with "Image written." only if they match.

What you get is the same drive the makers' own tools make. Google meant ChromeOS
Flex run from the drive for trying it, with little room for files; installing it
*onto* a USB drive as its target is not something Google offers. FydeOS asks for
Secure Boot to be turned off.

On Windows, close any window showing the drive's files first: the program has to
lock the drive's volumes, and stops before writing anything if a program keeps one
in use. Once the image is written, Windows may offer to format partitions of the
drive it cannot read; choose **Cancel**, or the system on the drive will not
start. Writing from Windows has been tested only with a stand-in for the drive so
far, not with a real one ([#76](https://github.com/hackinglabs-stack/install-os-in-usb/issues/76)).

## Warnings

- **The program completely erases the target USB drive.** Always double-check which drive you selected.
- What the program does to keep you away from the wrong drive: only USB drives are
  listed, and never the one the computer itself is running from (on Linux, a disk
  holding `/`, `/boot`, swap or a live session's medium; on Windows, the boot and
  system disks). It refuses the drive the ISO is stored on and a drive too small for
  the ISO, before asking for confirmation. Right before erasing, it reads the drive
  again and stops if its serial number, size or model changed in the meantime, or,
  on Linux, if it was unplugged and plugged in again (even an identical stick).
- The Windows ISO must be obtained legally from Microsoft; this project does not distribute any operating system.
- Running Windows from a USB drive (formerly "Windows To Go") is no longer officially supported by Microsoft: it can work, but without guarantees.

## Contributing

Contributions are welcome, from a one-line fix to a whole backend.

- Read the **[contributing guide](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/CONTRIBUTING.md)** for the development setup, how to test
  safely against a loopback file instead of a real disk, and how to open a pull request.
- Good entry points are issues labelled
  [`good first issue`](https://github.com/hackinglabs-stack/install-os-in-usb/labels/good%20first%20issue)
  and [`help wanted`](https://github.com/hackinglabs-stack/install-os-in-usb/labels/help%20wanted).
- **Reports from real hardware are just as valuable as code**: use the
  [hardware report template](https://github.com/hackinglabs-stack/install-os-in-usb/issues/new?template=hardware_report.yml)
  to tell us whether a drive booted on your machine. The **Salva registro…** button
  saves the log with the version and requirements at the top: attach that file.

### Where help is needed right now

| You know… | Good place to start |
|---|---|
| Nothing in particular yet | [Record a demo GIF](https://github.com/hackinglabs-stack/install-os-in-usb/issues/13) · [Test on real hardware](https://github.com/hackinglabs-stack/install-os-in-usb/issues/1) — every mode, especially offline Windows |
| Another language | The program speaks your computer's language once it has a catalog, and translating needs no code: [German](https://github.com/hackinglabs-stack/install-os-in-usb/issues/72) · [French](https://github.com/hackinglabs-stack/install-os-in-usb/issues/73) · [Spanish](https://github.com/hackinglabs-stack/install-os-in-usb/issues/74) · any other — see [Adding a language](CONTRIBUTING.md#adding-a-language) |
| Windows internals | Offline Windows mode from a Linux host: applying the image with wimlib is easy, writing the BCD store without `bcdboot` is the open question |
| Debian / Ubuntu internals | [VM mode tailors the system to the virtual machine](https://github.com/hackinglabs-stack/install-os-in-usb/issues/55) — why the network did not work on a real PC, and what to do about it |

Every pull request gets a first answer within two days, and every merged
contribution is credited — see [How pull requests are handled](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/CONTRIBUTING.md#how-pull-requests-are-handled).

Everyone taking part is expected to follow our [Code of Conduct](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/CODE_OF_CONDUCT.md).

## Contributors

Thank you to everyone who helps build this project. Code, documentation,
translations and hardware reports all count.

| Contributor | Contributions |
|---|---|
| [@flaviomartil](https://github.com/flaviomartil) | Emulated TPM 2.0 for Windows 11 ([#6](https://github.com/hackinglabs-stack/install-os-in-usb/pull/6)) · **the whole offline Debian/Ubuntu backend** ([#7](https://github.com/hackinglabs-stack/install-os-in-usb/pull/7)), the engine behind v0.2 |
| [@Pietro00x](https://github.com/Pietro00x) | **The whole offline Windows backend** ([#22](https://github.com/hackinglabs-stack/install-os-in-usb/pull/22)), the engine behind v0.3 · portable installs and drive-safety checks in VM mode ([#22](https://github.com/hackinglabs-stack/install-os-in-usb/pull/22)) · **every package of v0.4**: AppImage ([#23](https://github.com/hackinglabs-stack/install-os-in-usb/pull/23)), Windows installer and portable zip ([#25](https://github.com/hackinglabs-stack/install-os-in-usb/pull/25)), Debian package ([#26](https://github.com/hackinglabs-stack/install-os-in-usb/pull/26)) · messages that name the build you run ([#24](https://github.com/hackinglabs-stack/install-os-in-usb/pull/24)) · no console windows on Windows ([#27](https://github.com/hackinglabs-stack/install-os-in-usb/pull/27)) · **seventeen review follow-ups** — the whole Secure Boot chain checked, safe boot-file writes, cleanups that cannot be cut short, 598 time zones, the x64 guard ([#45](https://github.com/hackinglabs-stack/install-os-in-usb/pull/45)) · **the licences of every bundled component in the packages**, one release workflow and pinned build tools ([#54](https://github.com/hackinglabs-stack/install-os-in-usb/pull/54)) · why a drive installed in VM mode can lose its network on another PC, in the architecture docs ([#61](https://github.com/hackinglabs-stack/install-os-in-usb/pull/61)) and in both READMEs ([#66](https://github.com/hackinglabs-stack/install-os-in-usb/pull/66)) · the PyPI wheel built with the pinned setuptools ([#62](https://github.com/hackinglabs-stack/install-os-in-usb/pull/62)) · the form selects the language this computer spells another way ([#65](https://github.com/hackinglabs-stack/install-os-in-usb/pull/65)) · the saved log's header in English, ready for v0.5 ([#70](https://github.com/hackinglabs-stack/install-os-in-usb/pull/70)) · **disk image mode from Windows**, writing the drive itself with every volume locked and the new partition table written last ([#79](https://github.com/hackinglabs-stack/install-os-in-usb/pull/79)) · **USB sticks locked for VM mode on Windows**, which refuses to take them offline ([#83](https://github.com/hackinglabs-stack/install-os-in-usb/pull/83)) · **QEMU tied to the program on Windows**, so it cannot go on writing a stick whose locks were lost in a crash ([#94](https://github.com/hackinglabs-stack/install-os-in-usb/pull/94)) |
| [@Singh-Gurparas](https://github.com/Singh-Gurparas) | `core/proc.py` in the architecture tables, and the stray blank line that split each of them in two ([#53](https://github.com/hackinglabs-stack/install-os-in-usb/pull/53)) — the first contribution to arrive here through a `good first issue` |
| [@h55n](https://github.com/h55n) | The self-test's messages in English, ready for v0.5 ([#69](https://github.com/hackinglabs-stack/install-os-in-usb/pull/69)) |

Maintained by [Hacking Labs APS](https://github.com/hackinglabs-stack).

## License

This project is released under the **GNU General Public License v3.0**.
See the [LICENSE](https://github.com/hackinglabs-stack/install-os-in-usb/blob/main/LICENSE) file.

Copyright © 2026 Hacking Labs APS
