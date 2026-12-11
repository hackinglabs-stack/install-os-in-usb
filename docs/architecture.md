# Architecture

🇮🇹 [Versione italiana](architettura.md)

## Main flow (VM mode)

1. The user picks an ISO and a USB drive in the GUI.
2. The application asks for privileges (polkit on Linux, UAC on Windows).
3. The drive is unmounted / taken offline.
4. QEMU is started with the drive as `format=raw` and the ISO as a CD-ROM, UEFI firmware (OVMF).
5. The user completes the native installer inside the QEMU window.
6. When the virtual machine is closed, the drive is bootable on real hardware.

## Offline modes (later stages)

- **Debian/Ubuntu**: GPT partitioning (ESP + root), `unsquashfs` of the live filesystem,
  chroot for user/locale/timezone, `grub-install --target=x86_64-efi --removable`.
- **Windows**: GPT partitioning (ESP + NTFS), `wimapply install.wim`,
  copy of the EFI boot files from the ISO plus BCD creation, `unattend.xml` for user and settings.
