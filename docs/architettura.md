# Architettura

🇬🇧 [English version](architecture.md)

## Flusso principale (modalità VM)

1. L'utente sceglie ISO e disco USB nella GUI.
2. L'app chiede i privilegi (polkit su Linux, UAC su Windows).
3. Il disco viene smontato / messo offline.
4. Viene avviato QEMU con il disco come `format=raw` e la ISO come CD-ROM, firmware UEFI (OVMF).
5. L'utente completa l'installer nativo nella finestra QEMU.
6. Alla chiusura della VM il disco è avviabile su hardware reale.

## Modalità offline (fasi successive)

- **Debian/Ubuntu**: partizionamento GPT (ESP + root), `unsquashfs` del filesystem live,
  chroot per utente/locale/fuso, `grub-install --target=x86_64-efi --removable`.
- **Windows**: partizionamento GPT (ESP + NTFS), `wimapply install.wim`,
  copia dei file EFI dalla ISO + creazione BCD, `unattend.xml` per utente e impostazioni.
