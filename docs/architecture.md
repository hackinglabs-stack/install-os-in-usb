# Architecture

🇮🇹 [Versione italiana](architettura.md)

## Main flow (VM mode)

1. The user picks an ISO and a USB drive in the GUI.
2. The application asks for privileges (polkit on Linux, UAC on Windows).
3. The drive is unmounted / taken offline (on Windows a removable stick has its volumes locked instead).
4. QEMU is started with the drive as `format=raw` and the ISO as a CD-ROM, UEFI firmware (OVMF).
5. The user completes the native installer inside the QEMU window.
6. When the virtual machine is closed, the drive is given back and its EFI partition
   is checked for `EFI\BOOT\BOOTX64.EFI` (see *Booting on other PCs* below).

## Modules

| Module | Responsibility |
|---|---|
| `__main__.py` | Entry point. Imports Qt lazily so `--help`-style use stays fast; handles `--version` and `--self-test` (see *Packaging*). |
| `selftest.py` | `--self-test`: proves a build of the program can start. |
| `resources/` | The application icon and the translations (`translations/<lang>.ts`), shipped inside the package. |
| `gui/app.py` | The single window: form, log, progress bar, confirmations. |
| `gui/desktop.py` | The window's look: its own light and dark themes, held to WCAG 2.2 AA contrast by tests, and, when the system asks for high contrast, sizes and spacing only, in the system's colours (Qt 6.10+ on every platform; on Windows the flag is also read directly). |
| `gui/launcher.py` | **Start my system**, the separate window for the portable session (#78, experimental, not wired to the engine yet): the states of the session engine, *Save to the USB drive* and *Discard* with confirmation, closing never decides. |
| `gui/worker.py` | `QThread` that runs a backend and reports back through signals. |
| `core/drivecheck.py` | The drive check every elevated shell script repeats after the password prompt: same size, same serial, same `diskseq` (not plugged in again), partitions on that drive. |
| `core/disks.py` | Removable drive detection (`lsblk` on Linux, `Get-Disk` on Windows) and the checks that keep the program away from the wrong drive (see *Disk safety*). |
| `core/privileges.py` | Elevation: `pkexec`/`sudo` on Linux, UAC on Windows; how this build was started, to say how to restart it as administrator. |
| `core/unmount.py` | Releases the target drive before it is written to: unmounts it on Linux; on Windows takes it offline, or locks its volumes when Windows refuses (removable media). |
| `core/windisk.py` | Writes a whole Windows disk directly, for disk image mode: locks and dismounts every volume on it (`FSCTL_LOCK_VOLUME`, `FSCTL_DISMOUNT_VOLUME`) and keeps them locked, then unbuffered, sector-aligned reads and writes of `\\.\PhysicalDriveN` through `kernel32` (`ctypes`). VM mode uses the same locks for a removable stick, and asks it, with no access right, whether it is removable media (`IOCTL_STORAGE_QUERY_PROPERTY`) and offline (`IOCTL_DISK_GET_DISK_ATTRIBUTES`). |
| `core/winjob.py` | Ties QEMU to the program on Windows while a stick's volumes are locked: a job object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, through `kernel32` (`ctypes`), so QEMU ends when the program does. |
| `core/esp.py` | Checks, and repairs, `EFI\BOOT\BOOTX64.EFI` on a drive's EFI partition, for every mode: the loader names, the shim chain and the one rule for shim's `fbx64.efi` live here. |
| `core/fatimage.py` | Builds the 1.44 MB FAT12 image that carries VM mode's answer file. |
| `core/hostsettings.py` | This machine's own time zone and language, which the form starts from instead of a fixed default. Answers nothing when it cannot tell. |
| `core/i18n.py` | The interface language: `translate()` for every message, the window's and the backends' alike, and the Qt Linguist catalogs it reads (see *Interface language*). |
| `core/report.py` | The header of the log saved with **Salva registro…**. |
| `core/self_use.py` | Before the portable launcher opens the image on Linux: refuses when this PC is already running from it, through a loop device backed by the image or a device-mapper/md device on the volume that holds it (Ventoy's `vtoyboot`). Reads only `/sys` and `/proc/self/mountinfo`, needs no privileges and fails closed when it cannot tell (#78). |
| `core/proc.py` | Starts child processes without opening a console window on Windows. |
| `backends/base.py` | Types shared by every backend: request, settings, errors. |
| `backends/registry.py` | Which engine serves which mode, and that mode's requirements. The GUI asks here instead of importing backends one by one. |
| `backends/vm.py` | The QEMU engine (v0.1). |
| `backends/linux_offline.py` | Offline Debian/Ubuntu engine (v0.2): GPT, unsquashfs, chroot, removable UEFI GRUB. |
| `backends/portable_network.py` | After VM mode, on a Linux host: adds a wired-network configuration for any card to an installed Linux system whose installer configured the virtual card by name (#55). |
| `backends/windows_offline.py` | Offline Windows engine (v0.3, Windows hosts): diskpart, DISM, unattend.xml, SAN policy, bcdboot. |
| `backends/image_writer.py` | Disk image mode: writes a ready-made disk image (ChromeOS Flex, FydeOS; `.bin`/`.img`/`.raw`, also in `.zip`/`.xz`/`.gz`) to the drive, then reads the bytes back and compares their SHA-256; recognises a ChromeOS image by its GPT partition names. On Linux through one elevated `dd ... conv=fsync`; on Windows itself, through `core/windisk.py`: the old partition table is emptied first (first and last megabyte), the image's first megabyte (the new partition table) is written last, and drives whose sectors are not 512 bytes are refused. |
| `backends/unattend.py` | Windows answer files, as pure functions: the one VM mode hands to Setup and the one written into an applied image. |
| `backends/windows_zones.py` | The IANA time zone names and the Windows time zone each belongs to. Generated by `packaging/update_windows_zones.py` from Unicode CLDR and the IANA tz database, both pinned by release and checksum; the script refuses to write a table that does not cover that tz release. Not edited by hand. |

Backends never touch Qt and the GUI never runs a subprocess: everything crosses
through `InstallRequest` and the progress callback, so a command-line front end
could reuse the same engines later.

## QEMU choices

These are deliberate; please do not "optimise" them away without a hardware test.

| Choice | Why |
|---|---|
| UEFI (OVMF) firmware | The drive has to boot on modern machines. A per-run writable copy of `OVMF_VARS` keeps the boot entries the installer creates without touching the shared system file. The code image and the variable store are always taken as a **matched pair**, from `FIRMWARE_PAIRS` or from `SECURE_BOOT_FIRMWARE_PAIRS`: mixing a 4 MiB code image with a 2 MiB variable store produces a machine that will not boot, and the symptom looks nothing like the cause. |
| AHCI/SATA (`ide-hd`), not virtio | The Windows installer ships no virtio drivers, so a virtio drive is simply invisible to it. SATA is slower but works with every ISO. |
| The installed system fits the virtual machine, not the PC | Not a choice but the price of the mode, and the other half of the row above. The distribution's own installer runs inside QEMU, so the only hardware it ever sees is this machine's: `virtio-net-pci` and the AHCI disk. An installer that picks drivers and firmware by what it detects (Debian installs `non-free-firmware` packages only for the cards it finds) leaves out what a real Intel or Realtek card needs, and the drive boots elsewhere without that device. That is what the first drive tested on another PC did: it started and logged in, with no ethernet and no wifi ([#55](https://github.com/hackinglabs-stack/install-os-in-usb/issues/55)). Whether every distribution is affected is not known yet; one that installs `linux-firmware` whole, as Ubuntu does, may not be. There is also a cause that is not firmware at all: some installers write the network configuration for the card they saw *by its name*. Ubuntu Server's writes `ethernets: enp0s2: dhcp4: true` in `/etc/netplan/50-cloud-init.yaml`, Debian's without a desktop writes `allow-hotplug enp0s2` in `/etc/network/interfaces`; on a PC whose card is `enp3s0` nothing configures it, even with the right driver. So after the virtual machine closes, on a Linux host, `portable_network.make_network_portable()` lists the drive's partitions (ext2/3/4, XFS, btrfs with its `@`/`root` subvolumes, and LVM volumes looked at only through the drive's own partition, never a group named like one of the host's), mounts them in a private directory through one elevated shell script, and where it finds a system whose network is not managed by NetworkManager *adds* one file: `/etc/netplan/90-install-os-in-usb.yaml` (`match: name: "en*"` and `"eth*"`, DHCP, `optional: true`) or `/etc/network/interfaces.d/install-os-in-usb` (`auto /en*=…`, the interface patterns of interfaces(5): ifupdown expands them for `ifup -a` only, so `allow-hotplug` would bring up nothing, and the price of `auto` is that a PC without a cable waits for DHCP at boot). The script treats the drive as untrusted although it runs as root: it checks again, after the password prompt, that the device is still the confirmed drive and every partition is on it, mounts with `nosuid,nodev,noexec`, never follows a link out of the installed system, never overwrites a file (its own is created with `O_EXCL` under a temporary name and moved into place), and unmounts and deactivates what it used even when interrupted. Nothing is changed or removed; the installer's entry for the virtual card still wins inside a virtual machine, because netplan's file for it sorts first. Wi-Fi and firmware are not touched, and Windows hosts cannot mount the system, so the rest of this row still applies. The program does not otherwise touch the installed system, so it cannot make its initramfs generic the way offline Debian/Ubuntu mode does (see *Booting on other PCs*): for a Debian or Ubuntu drive that moves between PCs, the offline mode is the one built for it. What it can do is say so in time: `vm.linux_portability_note()` recognises a Debian/Ubuntu live ISO (by its squashfs, as offline mode does) or another Linux live ISO (Fedora's `LiveOS`, Arch's `airootfs`) from its file names, and the window writes the note in the log as soon as such an ISO is chosen in VM mode — before the erase confirmation, while another mode can still be picked — and the run log repeats it in place of the BitLocker paragraph meant for unrecognised Windows images. |
| `-boot once=d` | Windows setup reboots halfway through. Booting the ISO only the first time lets the second boot continue from the drive instead of restarting the installer. |
| `cache=none` | Nothing stays in a host cache that a sudden shutdown could lose. |
| `-cpu max` | Exposes the richest CPU model the accelerator can offer, including the instructions Windows 11 checks for. |
| User-mode networking | Lets the installer fetch updates and language packs without needing privileges for a bridge. |
| Optional TPM 2.0 | Windows 11 checks for TPM 2.0 and Secure Boot. When `swtpm` is installed the backend starts an emulated TPM in the per-run temporary directory and passes its socket to QEMU through `-tpmdev emulator` and `-device tpm-tis`. Without `swtpm` the command is unchanged and the registry bypass still works. |
| Optional Secure Boot | The other half of the Windows 11 check. When the user asks for it, the firmware pair comes from `SECURE_BOOT_FIRMWARE_PAIRS` instead and the machine gains `smm=on`, `-global driver=cfi.pflash01,property=secure,value=on` and `-global ICH9-LPC.disable_s3=1`: the firmware keeps the key store in SMRAM, so it is only tamper-proof while the code image stays read-only, and edk2 asks for S3 to be off with an SMM build. Asking for Secure Boot without the firmware installed is an **error, not a fallback** — the ordinary firmware would start, run for half an hour and then fail the very check the user asked to pass. A run with Secure Boot off keeps exactly the command line it had before. |
| Answer-file stick for Windows ISOs | Setup reads `autounattend.xml` from removable drives, so a read-only 1.44 MB FAT12 image built in Python is attached as `usb-storage`. It answers no question; it stops device encryption sealing BitLocker to the emulated TPM, turns hibernation off and sets SAN policy 4. A Windows ISO is recognised by its volume label (`CCCOMA_X64FRE_…`, `ESD-ISO`) or by `sources/` and `bootmgr` in its tree; when it is not recognised, the log says that no answer file was attached and what that means. `PortableOperatingSystem` is deliberately not set (KB 2778881). |
| Boot files checked afterwards | Boot entries the installer registers live in this run's copy of `OVMF_VARS`, which is thrown away. When QEMU exits cleanly the drive's ESP is mounted (udisks on Linux, an access path on Windows) and, if `EFI\BOOT\BOOTX64.EFI` is missing, the installed loader is copied there. Best effort: it reports, it never fails the run. QEMU exits the same way after a finished installation and after a window closed halfway, so the last line of the run is written from what was found on the drive, and a drive with nothing to boot is reported as an installation that was not completed. |

## Booting on other PCs

A PC that has no boot entry for a drive - every PC except the one that created the
entry - starts `EFI\BOOT\BOOTX64.EFI` from its EFI partition. Every mode relies on
that path and none writes a boot entry into the firmware of the machine running it:

- **Offline Debian/Ubuntu**: `grub-install --removable`, with `--uefi-secure-boot`
  when the image carries a signed shim and GRUB and its `grub-install` has that
  option (it is a Debian and Ubuntu addition, so `grub-install --help` is asked
  first); debconf answers (`force_efi_extra_removable`, `update_nvram=false`) keep
  the installed system's own upgrades the same; the initramfs is generic
  (`MODULES=most`, dracut `hostonly="no"`). Then the EFI partition is checked:
  `BOOTX64.EFI` has to be there and, when it is shim, `grubx64.efi` next to it,
  because that is where shim looks for it.
- **Offline Windows**: `bcdboot … /s S: /f UEFI`; with `/s` no entry is created.
- **VM mode**: whatever the installer did, then the check above. A missing
  `BOOTX64.EFI` is copied from the loader the installer registered: shim with its
  GRUB (also under openSUSE's names, `shim.efi` and `grub.efi`), a bare GRUB,
  systemd-boot or the Windows boot manager. What it loads is written first and
  `BOOTX64.EFI` last, each file complete before it gets its name, and nothing
  already in `EFI\BOOT` is overwritten.

shim's `fbx64.efi` follows one rule in every mode (`core/esp.py`). Started as
`BOOTX64.EFI` with `fbx64.efi` beside it, shim runs that instead of GRUB, and it
registers a boot entry in the firmware of whatever PC the drive is plugged into. So
it is removed when the drive starts without it (`grubx64.efi` is next to
`BOOTX64.EFI`, or `BOOTX64.EFI` is not shim), and kept when it is what starts the
drive: a stock Ubuntu or Fedora installation has shim as `BOOTX64.EFI` and GRUB only
in `EFI\<vendor>\`, where nothing but `fbx64.efi` knows to look.

## Disk safety

- Only USB drives are listed, and never one the running system uses: on Linux a disk
  holding `/`, `/boot`, swap or a live session's medium (through LVM and LUKS too),
  on Windows the boot and system disks.
- Before the confirmation dialog: the drive holding the ISO is refused, and so is a
  drive smaller than three times the ISO (never less than 16 GB, 32 GB for offline
  Windows).
- Right before a backend releases and erases the drive, `disks.ensure_unchanged()`
  reads it again and stops if the device now names a different drive (serial, size
  or model changed) or is gone. On Linux it also compares the kernel's `diskseq`,
  which is new each time a drive is plugged in, so an identical stick without a
  serial number plugged in instead is refused too (#89). Windows has no such number
  in the check yet.

## Privilege handling

Only the command that touches the disk is elevated, not the whole application.
`pkexec` is preferred on Linux because it prompts graphically, but it clears the
environment — which would leave QEMU without a display — so `DISPLAY`,
`XAUTHORITY`, `WAYLAND_DISPLAY` and `XDG_RUNTIME_DIR` are re-injected through
`env` on the far side. `sudo -E` is the fallback.

On Windows the command is wrapped in a PowerShell `Start-Process -Verb RunAs
-Wait`, which raises the UAC prompt. `-Wait` is not optional: the caller treats
the returned command as the installation itself, so it has to block until the
real process exits.

The offline modes cannot elevate one command at a time: they mount, format and
write the drive's partitions over many commands, so the whole program has to run
as root or administrator, and `host_problem()` refuses the mode before the
confirmation dialog otherwise. Disk image mode on Windows is in the same case: it
writes the drive from inside the program, not through a command. The message says
how to restart *this* build,
which `privileges.launch_method()` works out:

| Started from | Detected by | Advice |
|---|---|---|
| AppImage | `APPIMAGE` is set (by the AppImage runtime, to the file's real path) and the interpreter runs from inside `APPDIR` | `sudo -E` followed by that path, shell-quoted |
| Windows executable | `sys.frozen` on Windows | **Esegui come amministratore**, or the Start-menu entry when installed; its manifest already asks for elevation at every start, so this only shows if that was bypassed |
| Installed command (`.deb`, pip) | `sys.argv[0]` is the `install-os-in-usb` command | Linux: `sudo -E install-os-in-usb`, or `pkexec env` with the display variables above; Windows: the command's full path in an administrator PowerShell |
| Anything else (source checkout) | — | the generic "as root" / "as administrator" text |

Both AppImage variables reach every child of an AppImage, so a shell opened in
an AppImage terminal has them too; the interpreter's location is what proves the
AppImage is this program. Likewise a command that merely exists on the `PATH`
does not count: from a source checkout it is another, possibly older, copy.
`sudo` and `pkexec` both reset `PATH`, so the bare command name is only shown
when it lives in `/usr/bin` or `/bin`; a virtual environment's command is shown
with its full path. `pkexec` also resets `HOME`, so it is only offered for the
AppImage and a command in `/usr/bin` or `/bin`, which do not depend on the
user's home. The same advice, on one line, is the detail of the
**Privilegi di amministratore** requirement.

## Giving the drive back

Releasing the drive is undone where the platform needs it. On Windows the disk
was taken offline, and a disk left offline stays invisible in Explorer — which
looks exactly like a drive the program destroyed, so `restore_disk()` brings it
back online in a `finally` block, whether the installation succeeded, failed or
was cancelled.

Windows refuses to take removable media offline, and most USB sticks report
themselves as removable ([#82](https://github.com/hackinglabs-stack/install-os-in-usb/issues/82)).
`release_disk()` asks the drive first, through `core/windisk.py`; for a stick it
does not call `Set-Disk` at all, and locks and dismounts every volume of the disk
instead, as disk image mode does. The locks stay with the program while QEMU, a
separate process, writes the drive: Windows refuses a raw-disk write into a mounted
volume unless that volume is locked or dismounted (KB 942448), and it checks the
volume's state, not which process holds the lock. The locks would go with the
program if it crashed or were killed, while QEMU went on writing, so QEMU then runs
in a Windows job object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` (`core/winjob.py`,
[#86](https://github.com/hackinglabs-stack/install-os-in-usb/issues/86)): the
program holds its only handle, and Windows closes that handle, ending QEMU, however
the program ends. Python's `subprocess` cannot start a process inside a job, so
QEMU is added right after it starts; it starts no processes of its own. A QEMU started through the UAC
wrapper is out of the program's reach, and a job Windows will not make is reported;
either way the run goes on as before. For any other disk the program
runs `Set-Disk` with `-ErrorAction Stop` on each call, so a refusal exits non-zero
(before, `powershell -Command` reported only its last statement, and a refused
offline was logged as done), and counts the disk as offline only when Windows then
lists it so, or cannot be asked; if Windows lists it online, the volumes are locked
as for a stick. A disk whose volumes are locked must not keep Windows's read-only
attribute, which QEMU could not write through: it is cleared, and the run stops
before anything is written if it stays. Giving the drive back, always after QEMU
has exited (QEMU is stopped first if reading its output failed), first closes the
job, which ends anything of the run still in it, then unlocks the volumes
after asking Windows to read the new partition table, while the old volumes are
still locked, and brings the disk online only if it is offline, or if Windows
cannot be asked and the volumes were not locked. New volumes found on the disk at that point mean Windows read the
table while the virtual machine was writing it (a USB reset of removable media
does that), and the log warns about it. On Linux there is nothing to undo: unmounted partitions are the
expected end state. `restore_disk()` reports problems rather than raising them,
because a failure to tidy up must never mask the result of the installation.

## Offline modes

- **Debian/Ubuntu** (Linux hosts): GPT partitioning (ESP + root), `unsquashfs` of the
  live filesystem, chroot for user/locale/timezone, live layer removed, generic
  initramfs, removable UEFI GRUB. A live squashfs has little more than `C.UTF-8`
  compiled, so the chosen language is enabled in `/etc/locale.gen` and generated
  with `locale-gen`; if that fails the log says so and the installation goes on,
  because a drive that starts in English is still a working drive.
- **Windows** (Windows hosts): `diskpart` (GPT: ESP, MSR, NTFS), `Mount-DiskImage` and
  `DISM /Apply-Image` of one edition of `install.wim`/`install.esd`,
  `Windows\Panther\unattend.xml` for the account and settings, `DISM /Apply-Unattend`
  for the SAN policy, `bcdboot` for the boot files. On Linux hosts the image could be
  applied with wimlib, but writing the BCD store without `bcdboot` is still open.

## Packaging

From v0.4 the program ships as packages, so users need neither Python nor pip:

| Package | File |
|---|---|
| Windows installer | `install-os-in-usb-<ver>-setup.exe` |
| Windows portable | `install-os-in-usb-<ver>-windows-x64.zip` |
| AppImage | `install-os-in-usb-<ver>-x86_64.AppImage` |
| Debian package | `install-os-in-usb_<ver>_amd64.deb` |
| Fedora package | `install-os-in-usb-<ver>-1.noarch.rpm` |
| Arch Linux package | `install-os-in-usb-<ver>-1-any.pkg.tar.zst` |

`<ver>` is `[project].version` in `pyproject.toml`, the same as `__version__`; the
`.deb` and the `.rpm` spell a pre-release with a tilde (`0.5.0~rc1`), which both
dpkg and rpm sort before the final version.

**Which package carries Qt.** The Debian package bundles PySide6 (the AppImage's
pinned wheels, pruned to what the program loads) in `/usr/lib/install-os-in-usb`,
because Debian 12 and Ubuntu 24.04 LTS have no PySide6 and Debian 13 has it only
for its own Python; its `Depends` are the system libraries that Qt links to, so apt
fetches them. Fedora and Arch Linux package PySide6 themselves, so their packages
depend on it and are architecture-independent; their modules live in
`/usr/share/install-os-in-usb`, outside the version-numbered site-packages, so a
new Python in the distribution does not strand them.
`packaging/linux/native/build_native.py` builds both, reusing the shared steps of
`packaging/linux/deb/build_deb.py`.

**Resources.** `install_os_in_usb/resources/` is a Python package that holds the
icon: `icon.svg` is the source, and `icon-256.png` and the multi-size `icon.ico`
are rendered from it by `packaging/render_icons.py` and committed, so no build
needs Qt's SVG support. The files are declared as package data in
`pyproject.toml` and always read through `importlib.resources`
(`resources.read_bytes()`), never through `__file__`, so they load the same way
from a checkout, a wheel, a frozen Windows build or an AppImage. A freezing tool
has to be told to include the package's data files.

**Desktop integration.** `packaging/linux/` holds the desktop entry and the
AppStream metainfo. Both, and the installed icon, are named after the
reverse-DNS id `io.github.hackinglabs_stack.InstallOsInUsb` (`resources.APP_ID`;
AppStream ids allow no dashes). The entry runs `install-os-in-usb`, the console
script every installed copy provides.

**The `--version` / `--self-test` contract.** Every package is checked through
these two options, so they are a stable interface:

- `--version` prints exactly `install-os-in-usb <version>` and exits 0, without
  importing Qt.
- `--self-test` imports every module in `selftest.MODULES` (listed by name, so a
  freezing tool that follows imports sees each one and a module missing from a
  build is reported by name), runs each mode's read-only requirement check,
  builds the main window on Qt's `offscreen` platform (set when
  `QT_QPA_PLATFORM` is unset) and checks the window icon loaded. It prints a few
  lines ending in `OK` and exits 0; on any failure it prints the traceback and
  `self-test FALLITO` and exits 1. Nothing touches a disk.

A windowed Windows build has no console. Started straight from a terminal,
`sys.stdout` is `None` and both options print nothing; with the output redirected
to a file or a pipe they print as usual, which is how the Windows workflow reads
`--version`. Either way the exit code tells the result.

**Package workflows.** Each package has its own GitHub Actions workflow, with the
same shape:

- On a pull request that touches what goes into that package (`src/`,
  `pyproject.toml`, the package's own folder under `packaging/`, the files the three
  share, and for the AppImage and the Windows package the licence texts they ship)
  or the workflow itself, and on demand, it builds the package and smoke-tests the
  finished file rather than the source tree: `--version` must print the version in
  `pyproject.toml`, `--self-test` must exit 0 with `QT_QPA_PLATFORM=offscreen`, and
  the licence texts must be inside. The file is kept as a workflow artifact.
- When a release is published, `release-packages.yml` calls the three workflows.
  Each first checks that the tag matches the package version, through
  `.github/actions/package-version`, which the PyPI workflow uses too; one job then
  attaches the files of those that succeeded with `gh release upload --clobber`.
  That job, in that one file, is the only one with `contents: write`; everything
  else runs with `contents: read`.
- The PyPI workflow, `publish.yml`, runs by hand only. It builds the sdist and the
  wheel the way the packages build theirs: with the setuptools pinned in
  `packaging/build-requirements.txt` and `build` from
  `packaging/publish-requirements.txt`, both hash-checked, and `--no-isolation`.
  Before anything is uploaded it checks that the wheel names that setuptools as the
  backend that built it.

`packaging/project_metadata.py` is the only place the packages read
`pyproject.toml`: the version, the publisher and the home page come from there. A
pre-release such as `0.5.0rc1` is packaged as `0.5.0~rc1` in the `.deb`, which dpkg
sorts before `0.5.0`.

**Bundled and not bundled.** The Windows builds and the AppImage carry their own
Python and PySide6 (only QtCore, QtGui and QtWidgets are used at run time). The
`.deb` is architecture-independent and relies on the distribution's Python 3 and
PySide6, which apt installs with it. No package bundles the programs the modes
drive; they are looked up on the `PATH` at run time, as from a source checkout:

- VM mode: `qemu-system-x86_64`, the OVMF firmware under `/usr/share` on Linux,
  optionally `swtpm`. On Windows QEMU is also looked for in
  `C:\Program Files\qemu`.
- Offline Debian/Ubuntu: `wipefs`, `parted`, `udevadm`, `mkfs.vfat`, `mkfs.ext4`,
  `unsquashfs`, `blkid`, `mount`, `umount`, `chroot`, and root.
- Offline Windows: `diskpart`, `dism`, `bcdboot` and `powershell`, which come
  with Windows, and administrator rights. The Windows executable asks for them at
  every start (`requireAdministrator` in its manifest).

They stay out on purpose: QEMU and the firmware are large, follow their own
releases and security fixes, and the firmware paths are specific to each
distribution; the Linux tools are part of any system that can run the mode.

## Interface language

Since v0.5 every message is written in English, with an Italian translation
([#18](https://github.com/hackinglabs-stack/install-os-in-usb/issues/18)), and the
program speaks the language of the computer it runs on.

- **One function for every message**, `core.i18n.translate(context, text)`, in the
  window and in the backends alike. The backends must not import Qt and their
  messages reach the window as plain strings, so Qt's `self.tr()` would cover only
  half of them; a plain-Python lookup covers both. The context is the class or
  module the message belongs to. Placeholders are named and filled in *after* the
  lookup (`translate(...).format(error=exc)`), so a translation can move them.
- **Catalogs are Qt Linguist files**, `resources/translations/<lang>.ts`. `pyside6-lupdate`
  finds the `translate()` calls and adds them to the file; translators edit it with
  Qt Linguist or a text editor. The program reads the `.ts` itself with the standard
  XML parser, so there is no `.qm` to compile, commit or forget in a package. Only
  finished translations are used; anything else shows the English source.
- **Which language.** `INSTALL_OS_IN_USB_LANGUAGE=en` (or `it`) chooses one.
  Without it the machine's interface language decides (`core.i18n.system_languages`):
  on Linux the way gettext reads it (`LANGUAGE`, then `LC_ALL`, `LC_MESSAGES`,
  `LANG`), on Windows the *display* language, not the regional format, so English
  Windows with Italian dates still gets English. The first language with a catalog
  wins; the others get English.
- **Qt's own texts.** The standard buttons of dialogs (Yes, No, Cancel) are Qt's;
  the window loads Qt's `qtbase` catalog for the same language. Without it (a
  distribution package without Qt's translations) only those buttons stay English.
- **Numbers.** `format_decimal()` takes the decimal separator from the catalog
  (context `numbers`), so sizes read `15,9 GB` in Italian and `15.9 GB` in English.
- **Not translated on purpose:** what is written into the installed system (answer
  files, `/etc` files, shell scripts and their messages), tool names compared by the
  code, and the `QEMU: ` prefix the window filters QEMU's output by.
- **Guarded by tests.** Every `translate()` call must spell its text out literally,
  have a finished Italian translation with the same placeholders, and `it.ts` must
  hold nothing the code no longer says. `--self-test` checks that every build
  carries the Italian catalog.

## Testing

Tests must never need a real disk, root privileges or the network. External
commands are replaced with fakes, and the GUI tests run on Qt's `offscreen`
platform. What this cannot cover is whether a drive produced by the VM backend
actually boots on real hardware: that is what the hardware report template in
the issue tracker is for.

## We are looking for testers and contributors!

Help us improve Install OS in USB. We are looking for Windows and Linux users willing
to test the software, report bugs, suggest improvements and contribute to this
open-source project. Start from the [contributing guide](../CONTRIBUTING.md), or send a
[hardware report](https://github.com/hackinglabs-stack/install-os-in-usb/issues/new?template=hardware_report.yml) — no code needed.
