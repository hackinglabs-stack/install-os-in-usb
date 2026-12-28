# Architettura

🇬🇧 [English version](architecture.md)

## Flusso principale (modalità macchina virtuale)

1. L'utente sceglie una ISO e un disco USB nell'interfaccia.
2. Il programma chiede i privilegi (polkit su Linux, UAC su Windows).
3. Il disco viene smontato / messo offline (su Windows una chiavetta rimovibile ha invece i volumi bloccati).
4. QEMU viene avviato con il disco come `format=raw` e la ISO come CD-ROM, con firmware UEFI (OVMF).
5. L'utente completa l'installazione nativa dentro la finestra di QEMU.
6. Alla chiusura della macchina virtuale il disco viene restituito e sulla sua
   partizione EFI si controlla `EFI\BOOT\BOOTX64.EFI` (vedi *Avvio sugli altri PC*).

## Moduli

| Modulo | Responsabilità |
|---|---|
| `__main__.py` | Punto di ingresso. Importa Qt in ritardo, così l'avvio resta rapido; gestisce `--version` e `--self-test` (vedi *Pacchetti*). |
| `selftest.py` | `--self-test`: dimostra che una build del programma riesce ad avviarsi. |
| `resources/` | L'icona del programma e le traduzioni (`translations/<lingua>.ts`), distribuite dentro il pacchetto. |
| `gui/app.py` | L'unica finestra: modulo, registro, barra di avanzamento, conferme. |
| `gui/desktop.py` | L'aspetto della finestra: i suoi temi chiaro e scuro, con il contrasto WCAG 2.2 AA verificato dai test, e, quando il sistema chiede l'alto contrasto, solo dimensioni e spaziature, con i colori del sistema (Qt 6.10+ su ogni piattaforma; su Windows l'impostazione viene letta anche direttamente). |
| `gui/launcher.py` | **Avvia il mio sistema**, la finestra separata della sessione portatile (#78, sperimentale, non ancora collegata al motore): gli stati del motore della sessione, *Salva sulla USB* e *Scarta* con conferma; la chiusura non decide mai. |
| `gui/worker.py` | `QThread` che esegue un backend e riporta i risultati con i segnali. |
| `core/drivecheck.py` | Il controllo del disco che ogni script shell con privilegi ripete dopo la richiesta della password: stessa dimensione, stesso numero di serie, stesso `diskseq` (non ricollegato), partizioni su quel disco. |
| `core/disks.py` | Rilevazione dei dischi rimovibili (`lsblk` su Linux, `Get-Disk` su Windows) e i controlli che tengono il programma lontano dal disco sbagliato (vedi *Sicurezza dei dischi*). |
| `core/privileges.py` | Elevazione dei privilegi: `pkexec`/`sudo` su Linux, UAC su Windows; come è stata avviata questa build, per dire come riavviarla da amministratore. |
| `core/unmount.py` | Libera il disco di destinazione prima della scrittura: lo smonta su Linux; su Windows lo mette offline, o ne blocca i volumi quando Windows rifiuta (supporti rimovibili). |
| `core/windisk.py` | Scrive direttamente un intero disco Windows, per la modalità immagine disco: blocca e smonta ogni volume del disco (`FSCTL_LOCK_VOLUME`, `FSCTL_DISMOUNT_VOLUME`) e li tiene bloccati, poi letture e scritture non bufferizzate, allineate ai settori, di `\\.\PhysicalDriveN` tramite `kernel32` (`ctypes`). La modalità VM usa gli stessi blocchi per una chiavetta rimovibile, e le chiede, senza alcun diritto di accesso, se è un supporto rimovibile (`IOCTL_STORAGE_QUERY_PROPERTY`) e se è offline (`IOCTL_DISK_GET_DISK_ATTRIBUTES`). |
| `core/winjob.py` | Lega QEMU al programma su Windows mentre i volumi di una chiavetta sono bloccati: un job object con `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, tramite `kernel32` (`ctypes`), così QEMU termina quando termina il programma. |
| `core/esp.py` | Controlla, e ripara, `EFI\BOOT\BOOTX64.EFI` sulla partizione EFI di un disco, per tutte le modalità: i nomi dei bootloader, la catena di shim e l'unica regola per `fbx64.efi` di shim stanno qui. |
| `core/fatimage.py` | Costruisce l'immagine FAT12 da 1,44 MB con il file di risposte della modalità VM. |
| `core/hostsettings.py` | Il fuso orario e la lingua di questo computer, da cui il modulo parte invece che da un valore fisso. Non risponde niente quando non riesce a saperlo. |
| `core/i18n.py` | La lingua dell'interfaccia: `translate()` per ogni messaggio, della finestra come dei backend, e i cataloghi di Qt Linguist che legge (vedi *Lingua dell'interfaccia*). |
| `core/report.py` | L'intestazione del registro salvato con **Salva registro…**. |
| `core/self_use.py` | Prima che l'avviatore portatile apra l'immagine su Linux: rifiuta se questo PC è già avviato da quell'immagine, tramite un dispositivo loop collegato al file o un dispositivo device-mapper/md sul volume che la contiene (`vtoyboot` di Ventoy). Legge solo `/sys` e `/proc/self/mountinfo`, non richiede privilegi e, se non può stabilirlo, rifiuta (#78). |
| `core/proc.py` | Avvia i processi figli senza aprire una finestra della console su Windows. |
| `backends/base.py` | Tipi comuni a tutti i backend: richiesta, impostazioni, errori. |
| `backends/registry.py` | Quale motore serve quale modalità, e i requisiti di quella modalità. L'interfaccia chiede qui invece di importare i backend uno per uno. |
| `backends/vm.py` | Il motore QEMU (v0.1). |
| `backends/linux_offline.py` | Motore offline Debian/Ubuntu (v0.2): GPT, unsquashfs, chroot, GRUB UEFI rimovibile. |
| `backends/portable_network.py` | Dopo la modalità VM, su un host Linux: aggiunge a un sistema Linux installato, il cui installatore ha configurato per nome la scheda virtuale, una configurazione della rete via cavo valida per qualunque scheda (#55). |
| `backends/windows_offline.py` | Motore offline Windows (v0.3, da Windows): diskpart, DISM, unattend.xml, SAN policy, bcdboot. |
| `backends/image_writer.py` | Modalità immagine disco: scrive sul disco un'immagine già pronta (ChromeOS Flex, FydeOS; `.bin`/`.img`/`.raw`, anche in `.zip`/`.xz`/`.gz`), poi rilegge i byte e ne confronta lo SHA-256; riconosce un'immagine ChromeOS dai nomi delle partizioni GPT. Su Linux con un unico `dd ... conv=fsync` con privilegi; su Windows da sé, tramite `core/windisk.py`: prima svuota la vecchia tabella delle partizioni (primo e ultimo megabyte), scrive per ultimo il primo megabyte dell'immagine (la nuova tabella) e rifiuta i dischi con settori diversi da 512 byte. |
| `backends/unattend.py` | I file di risposte di Windows, come funzioni pure: quello che la modalità VM passa all'installazione e quello scritto in un'immagine applicata. |
| `backends/windows_zones.py` | I nomi IANA dei fusi orari e il fuso di Windows a cui ciascuno appartiene. Generato da `packaging/update_windows_zones.py` a partire da Unicode CLDR e dal database tz di IANA, entrambi fissati per versione e checksum; lo script si rifiuta di scrivere una tabella che non copre quella versione di tz. Non si modifica a mano. |

I backend non toccano mai Qt e l'interfaccia non lancia mai un sottoprocesso:
tutto passa attraverso `InstallRequest` e la funzione di avanzamento, così in
futuro anche un'interfaccia a riga di comando potrà riusare gli stessi motori.

## Scelte su QEMU

Sono scelte deliberate: non vanno «ottimizzate» senza una prova su hardware reale.

| Scelta | Motivo |
|---|---|
| Firmware UEFI (OVMF) | Il disco deve avviarsi sui computer moderni. Una copia scrivibile di `OVMF_VARS` per ogni esecuzione conserva le voci di avvio create dall'installatore senza toccare il file di sistema condiviso. L'immagine del codice e quella delle variabili si prendono sempre come **coppia abbinata**, da `FIRMWARE_PAIRS` o da `SECURE_BOOT_FIRMWARE_PAIRS`: unire un'immagine da 4 MiB a variabili da 2 MiB produce una macchina che non si avvia, e il sintomo non somiglia per niente alla causa. |
| AHCI/SATA (`ide-hd`), non virtio | L'installatore di Windows non contiene i driver virtio, quindi un disco virtio per lui semplicemente non esiste. SATA è più lento ma funziona con qualsiasi ISO. |
| Il sistema installato è adatto alla macchina virtuale, non al PC | Non è una scelta ma il prezzo di questa modalità, e l'altra metà della riga qui sopra. L'installatore della distribuzione gira dentro QEMU, quindi l'unico hardware che vede è quello di questa macchina: `virtio-net-pci` e il disco AHCI. Un installatore che sceglie driver e firmware in base a ciò che rileva (Debian installa i pacchetti `non-free-firmware` solo per le schede che trova) lascia fuori ciò che serve a una vera scheda Intel o Realtek, e il disco si avvia altrove senza quel dispositivo. È quello che ha fatto il primo disco provato su un altro PC: si è avviato e ha fatto entrare l'utente, senza ethernet e senza wifi ([#55](https://github.com/hackinglabs-stack/install-os-in-usb/issues/55)). Non si sa ancora se riguardi ogni distribuzione; una che installa `linux-firmware` per intero, come fa Ubuntu, potrebbe non esserne toccata. C'è anche una causa che non è il firmware: alcuni installatori scrivono la configurazione di rete per la scheda che hanno visto, *con il suo nome*. Quello di Ubuntu Server scrive `ethernets: enp0s2: dhcp4: true` in `/etc/netplan/50-cloud-init.yaml`, quello di Debian senza desktop scrive `allow-hotplug enp0s2` in `/etc/network/interfaces`; su un PC la cui scheda si chiama `enp3s0` nessuno la configura, anche con il driver giusto. Perciò, chiusa la macchina virtuale, su un host Linux `portable_network.make_network_portable()` elenca le partizioni del disco (ext2/3/4, XFS, btrfs con i sottovolumi `@`/`root`, e volumi LVM guardati solo attraverso la partizione del disco, mai un gruppo con lo stesso nome di uno dell'host), le monta in una cartella privata con un unico script shell con privilegi e, dove trova un sistema la cui rete non è gestita da NetworkManager, *aggiunge* un file: `/etc/netplan/90-install-os-in-usb.yaml` (`match: name: "en*"` e `"eth*"`, DHCP, `optional: true`) oppure `/etc/network/interfaces.d/install-os-in-usb` (`auto /en*=…`, gli schemi di nomi di interfaces(5): ifupdown li espande solo per `ifup -a`, quindi `allow-hotplug` non attiverebbe nulla, e il prezzo di `auto` è che un PC senza cavo aspetta il DHCP all'avvio). Lo script tratta il disco come non fidato anche se gira come root: dopo la richiesta della password controlla di nuovo che il dispositivo sia ancora il disco confermato e che ogni partizione stia su di esso, monta con `nosuid,nodev,noexec`, non segue mai un collegamento fuori dal sistema installato, non sovrascrive mai un file (il suo viene creato con `O_EXCL` con un nome temporaneo e poi spostato al suo posto), e smonta e disattiva ciò che ha usato anche se viene interrotto. Nulla viene cambiato o tolto; dentro una macchina virtuale vale ancora la voce dell'installatore per la scheda virtuale, perché il suo file netplan viene prima in ordine. Wi-Fi e firmware non vengono toccati, e un host Windows non può montare il sistema, quindi il resto di questa riga resta valido. Per il resto il programma non tocca il sistema installato, quindi non può renderne generico l'initramfs come fa la modalità offline Debian/Ubuntu (vedi *Avvio sugli altri PC*): per un disco Debian o Ubuntu che passa da un PC all'altro, la modalità offline è quella pensata apposta. Quello che può fare è dirlo in tempo: `vm.linux_portability_note()` riconosce dai nomi dei file una ISO live Debian/Ubuntu (dal suo squashfs, come fa la modalità offline) o un'altra ISO live Linux (`LiveOS` di Fedora, `airootfs` di Arch), e la finestra scrive la nota nel registro appena si sceglie una ISO così in modalità VM — prima della conferma di cancellazione, quando si può ancora scegliere un'altra modalità — e il registro dell'installazione la ripete al posto del paragrafo su BitLocker pensato per le immagini Windows non riconosciute. |
| `-boot once=d` | L'installazione di Windows si riavvia a metà. Avviare la ISO solo la prima volta permette al secondo avvio di proseguire dal disco invece di ricominciare da capo. |
| `cache=none` | Nulla resta nella cache del sistema ospite, dove uno spegnimento improvviso lo perderebbe. |
| `-cpu max` | Espone il modello di CPU più ricco che l'acceleratore può offrire, comprese le istruzioni richieste da Windows 11. |
| Rete in modalità utente | Permette all'installatore di scaricare aggiornamenti e pacchetti lingua senza privilegi aggiuntivi per un bridge. |
| TPM 2.0 opzionale | Windows 11 richiede TPM 2.0 e Secure Boot. Se `swtpm` è installato il backend avvia un TPM emulato nella directory temporanea della singola esecuzione e passa il suo socket a QEMU tramite `-tpmdev emulator` e `-device tpm-tis`. Senza `swtpm` il comando resta invariato e vale ancora la modifica al registro. |
| Secure Boot opzionale | L'altra metà del controllo di Windows 11. Quando l'utente lo chiede, la coppia di firmware viene presa da `SECURE_BOOT_FIRMWARE_PAIRS` e la macchina riceve `smm=on`, `-global driver=cfi.pflash01,property=secure,value=on` e `-global ICH9-LPC.disable_s3=1`: il firmware tiene l'archivio delle chiavi in SMRAM, quindi è a prova di manomissione solo finché l'immagine del codice resta in sola lettura, ed edk2 chiede di disattivare S3 con una build SMM. Chiedere Secure Boot senza avere il firmware installato è un **errore, non un ripiego**: il firmware normale si avvierebbe, girerebbe per mezz'ora e poi fallirebbe proprio il controllo che l'utente voleva superare. Con Secure Boot disattivato la riga di comando resta identica a prima. |
| Chiavetta con il file di risposte per le ISO di Windows | L'installazione di Windows legge `autounattend.xml` dai dischi rimovibili, quindi viene collegata come `usb-storage` un'immagine FAT12 da 1,44 MB in sola lettura, costruita in Python. Non risponde a nessuna domanda: impedisce che la cifratura automatica leghi BitLocker al TPM emulato, spegne l'ibernazione e imposta la SAN policy 4. Una ISO di Windows si riconosce dall'etichetta del volume (`CCCOMA_X64FRE_…`, `ESD-ISO`) o da `sources/` e `bootmgr` nel suo albero; quando non viene riconosciuta, il registro dice che nessun file di risposte è stato aggiunto e che cosa comporta. `PortableOperatingSystem` volutamente non viene impostato (KB 2778881). |
| File di avvio controllati dopo | Le voci di avvio registrate dall'installatore stanno nella copia di `OVMF_VARS` di questa esecuzione, che viene buttata. Quando QEMU termina senza errori la ESP del disco viene montata (udisks su Linux, un percorso di accesso su Windows) e, se manca `EFI\BOOT\BOOTX64.EFI`, ci viene copiato il bootloader installato. È un tentativo: segnala, non fa mai fallire l'esecuzione. QEMU termina allo stesso modo dopo un'installazione finita e dopo una finestra chiusa a metà, quindi l'ultima riga dell'esecuzione viene scritta in base a ciò che si è trovato sul disco, e un disco senza niente da avviare viene segnalato come un'installazione non completata. |

## Avvio sugli altri PC

Un PC che non ha una voce di avvio per un disco - cioè ogni PC tranne quello che
l'ha creata - avvia `EFI\BOOT\BOOTX64.EFI` dalla sua partizione EFI. Tutte le modalità
contano su quel percorso e nessuna scrive voci di avvio nel firmware del computer su
cui gira:

- **Offline Debian/Ubuntu**: `grub-install --removable`, con `--uefi-secure-boot`
  quando l'immagine contiene shim e GRUB firmati e il suo `grub-install` ha
  quell'opzione (è un'aggiunta di Debian e Ubuntu, quindi prima si chiede a
  `grub-install --help`); le risposte debconf (`force_efi_extra_removable`,
  `update_nvram=false`) fanno lo stesso negli aggiornamenti del sistema installato;
  l'initramfs è generico (`MODULES=most`, dracut `hostonly="no"`). Poi si controlla
  la partizione EFI: `BOOTX64.EFI` deve esserci e, quando è shim, accanto deve
  esserci `grubx64.efi`, perché è lì che shim lo cerca.
- **Offline Windows**: `bcdboot … /s S: /f UEFI`; con `/s` nessuna voce viene creata.
- **Modalità VM**: quello che ha fatto l'installatore, poi il controllo descritto
  sopra. Un `BOOTX64.EFI` mancante viene copiato dal bootloader registrato
  dall'installatore: shim con il suo GRUB (anche con i nomi di openSUSE, `shim.efi` e
  `grub.efi`), un GRUB da solo, systemd-boot o il boot manager di Windows. Prima si
  scrive ciò che carica e `BOOTX64.EFI` per ultimo, ogni file completo prima di
  prendere il suo nome, e niente di ciò che è già in `EFI\BOOT` viene sovrascritto.

`fbx64.efi` di shim segue un'unica regola in tutte le modalità (`core/esp.py`).
Avviato come `BOOTX64.EFI` con `fbx64.efi` accanto, shim esegue quello invece di
GRUB, e quello registra una voce di avvio nel firmware di qualunque PC a cui il disco
viene collegato. Quindi viene rimosso quando il disco si avvia anche senza
(`grubx64.efi` è accanto a `BOOTX64.EFI`, oppure `BOOTX64.EFI` non è shim), e resta
quando è ciò che fa partire il disco: un'installazione normale di Ubuntu o Fedora ha
shim come `BOOTX64.EFI` e GRUB solo in `EFI\<vendor>\`, dove soltanto `fbx64.efi`
sa di doverlo cercare.

## Sicurezza dei dischi

- Vengono elencati solo i dischi USB, e mai uno usato dal sistema in funzione: su
  Linux un disco con `/`, `/boot`, lo swap o il supporto di una sessione live (anche
  attraverso LVM e LUKS), su Windows i dischi di avvio e di sistema.
- Prima della conferma: viene rifiutato il disco che contiene la ISO, e un disco più
  piccolo di tre volte la ISO (mai meno di 16 GB, 32 GB per Windows offline).
- Subito prima che un backend liberi e cancelli il disco, `disks.ensure_unchanged()`
  lo rilegge e si ferma se il dispositivo ora indica un disco diverso (numero di
  serie, dimensione o modello cambiati) o se è sparito. Su Linux confronta anche il
  `diskseq` del kernel, che cambia ogni volta che un disco viene collegato: così
  viene rifiutata anche una chiavetta identica senza numero di serie collegata al
  suo posto (#89). Su Windows questo numero non è ancora nel controllo.

## Gestione dei privilegi

Viene elevato solo il comando che tocca il disco, non tutto il programma.
Su Linux si preferisce `pkexec` perché mostra una richiesta grafica, ma azzera
l'ambiente — lasciando QEMU senza schermo — quindi `DISPLAY`, `XAUTHORITY`,
`WAYLAND_DISPLAY` e `XDG_RUNTIME_DIR` vengono reinseriti tramite `env` dall'altra
parte. L'alternativa è `sudo -E`.

Su Windows il comando viene avvolto in un `Start-Process -Verb RunAs -Wait` di
PowerShell, che fa comparire la richiesta UAC. Il `-Wait` non è facoltativo: chi
chiama considera il comando restituito come l'installazione stessa, quindi deve
restare in attesa finché il processo reale non termina.

Le modalità offline non possono elevare un comando alla volta: montano,
formattano e scrivono le partizioni del disco con molti comandi, quindi tutto il
programma deve girare come root o amministratore, e altrimenti `host_problem()`
rifiuta la modalità prima della finestra di conferma. Lo stesso vale per la
modalità immagine disco su Windows: scrive il disco dall'interno del programma, non
con un comando. Il messaggio dice come
riavviare *questa* build, che `privileges.launch_method()` ricava così:

| Avviato da | Come si riconosce | Consiglio |
|---|---|---|
| AppImage | `APPIMAGE` è impostata (dal runtime dell'AppImage, al percorso reale del file) e l'interprete gira da dentro `APPDIR` | `sudo -E` seguito da quel percorso, quotato per la shell |
| Eseguibile per Windows | `sys.frozen` su Windows | **Esegui come amministratore**, o la voce nel menu Start se è installato; il suo manifest chiede già l'elevazione a ogni avvio, quindi compare solo se è stata aggirata |
| Comando installato (`.deb`, pip) | `sys.argv[0]` è il comando `install-os-in-usb` | Linux: `sudo -E install-os-in-usb`, oppure `pkexec env` con le variabili dello schermo viste sopra; Windows: il percorso completo del comando in un PowerShell da amministratore |
| Altro (sorgenti) | — | il testo generico «come root» / «come amministratore» |

Entrambe le variabili dell'AppImage arrivano a tutti i processi figli di
un'AppImage, quindi anche a una shell aperta in un terminale distribuito come
AppImage: è la posizione dell'interprete a provare che l'AppImage è questo
programma. Allo stesso modo non conta un comando che si trova soltanto nel
`PATH`: partendo dai sorgenti sarebbe un'altra copia, magari più vecchia.
Sia `sudo` sia `pkexec` azzerano il `PATH`, quindi il nome del comando da solo
compare solo se si trova in `/usr/bin` o `/bin`; il comando di un ambiente
virtuale compare con il percorso completo. `pkexec` azzera anche `HOME`, quindi
viene proposto solo per l'AppImage e per un comando in `/usr/bin` o `/bin`, che
non dipendono dalla cartella dell'utente. Lo stesso consiglio, su una riga, è il
dettaglio del requisito **Privilegi di amministratore**.

## Restituzione del disco

Il rilascio del disco viene annullato dove la piattaforma lo richiede. Su Windows
il disco era stato messo offline, e un disco lasciato offline resta invisibile in
Esplora file — cosa che somiglia in tutto a un disco distrutto dal programma:
`restore_disk()` lo rimette online in un blocco `finally`, sia che l'installazione
sia riuscita, fallita o stata annullata.

Windows si rifiuta di mettere offline i supporti rimovibili, e la maggior parte delle
chiavette USB si presenta come tale ([#82](https://github.com/hackinglabs-stack/install-os-in-usb/issues/82)).
`release_disk()` prima lo chiede al disco, tramite `core/windisk.py`; per una
chiavetta non chiama affatto `Set-Disk`, e blocca e smonta invece ogni volume del
disco, come fa la modalità immagine disco. I blocchi restano al programma mentre
QEMU, un processo diverso, scrive il disco: Windows rifiuta una scrittura diretta
sul disco dentro un volume montato a meno che quel volume non sia bloccato o
smontato (KB 942448), e guarda lo stato del volume, non quale processo tiene il
blocco. I blocchi se ne andrebbero con il programma se si bloccasse o venisse
terminato, mentre QEMU continuerebbe a scrivere, quindi QEMU gira allora in un job
object di Windows con `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` (`core/winjob.py`,
[#86](https://github.com/hackinglabs-stack/install-os-in-usb/issues/86)): l'unico
handle è del programma, e Windows lo chiude, terminando QEMU, comunque il programma
finisca. Il `subprocess` di Python non sa avviare un processo dentro un job,
quindi QEMU vi viene aggiunto appena avviato; non avvia processi propri. Un QEMU avviato tramite il
wrapper UAC è fuori dalla portata del programma, e un job che Windows non crea viene
segnalato; in entrambi i casi l'esecuzione prosegue come prima. Per ogni altro disco il programma esegue `Set-Disk` con `-ErrorAction Stop`
su ogni chiamata, così un rifiuto esce con un codice diverso da zero (prima
`powershell -Command` riportava solo l'ultima istruzione, e un offline rifiutato
finiva nel registro come riuscito), e considera il disco offline solo se Windows
poi lo elenca così, o se non si riesce a chiederlo a Windows; se Windows lo elenca
online, i volumi vengono bloccati come per una chiavetta. Un disco con i volumi
bloccati non deve conservare l'attributo di sola lettura di Windows, attraverso il
quale QEMU non potrebbe scrivere: viene tolto, e se resta l'esecuzione si ferma
prima di scrivere qualsiasi cosa. La restituzione, sempre dopo l'uscita di QEMU
(che viene fermato prima se la lettura del suo output non è riuscita), chiude prima
il job, che termina quanto dell'esecuzione vi fosse ancora dentro, poi sblocca i
volumi dopo aver chiesto a Windows di rileggere la nuova tabella delle partizioni,
mentre i vecchi volumi sono ancora bloccati, e rimette online il disco solo se è
offline, o se non si riesce a chiederlo a Windows e i volumi non erano bloccati. Nuovi volumi trovati sul disco a quel punto
vogliono dire che Windows ha riletto la tabella mentre la macchina virtuale la
scriveva (lo fa un reset USB di un supporto rimovibile), e il registro lo segnala. Su Linux non c'è nulla da annullare: le
partizioni smontate sono lo stato previsto. `restore_disk()` segnala gli errori
invece di sollevarli, perché un problema nel riordino non deve mai nascondere
l'esito dell'installazione.

## Modalità offline

- **Debian/Ubuntu** (da Linux): partizionamento GPT (ESP + root), `unsquashfs` del
  filesystem live, chroot per utente/lingua/fuso orario, rimozione del livello live,
  initramfs generico, GRUB UEFI rimovibile. Una squashfs live ha compilato poco più
  di `C.UTF-8`, quindi la lingua scelta viene abilitata in `/etc/locale.gen` e
  generata con `locale-gen`; se non riesce il registro lo dice e l'installazione
  prosegue, perché un disco che parte in inglese è comunque un disco funzionante.
- **Windows** (da Windows): `diskpart` (GPT: ESP, MSR, NTFS), `Mount-DiskImage` e
  `DISM /Apply-Image` di un'edizione di `install.wim`/`install.esd`,
  `Windows\Panther\unattend.xml` per account e impostazioni, `DISM /Apply-Unattend`
  per la SAN policy, `bcdboot` per i file di avvio. Da Linux l'immagine si potrebbe
  applicare con wimlib, ma scrivere l'archivio BCD senza `bcdboot` è ancora da
  risolvere.

## Pacchetti

Dalla v0.4 il programma viene distribuito in pacchetti, così chi lo usa non ha
bisogno né di Python né di pip:

| Pacchetto | File |
|---|---|
| Installer per Windows | `install-os-in-usb-<ver>-setup.exe` |
| Windows portabile | `install-os-in-usb-<ver>-windows-x64.zip` |
| AppImage | `install-os-in-usb-<ver>-x86_64.AppImage` |
| Pacchetto Debian | `install-os-in-usb_<ver>_amd64.deb` |
| Pacchetto Fedora | `install-os-in-usb-<ver>-1.noarch.rpm` |
| Pacchetto Arch Linux | `install-os-in-usb-<ver>-1-any.pkg.tar.zst` |

`<ver>` è `[project].version` in `pyproject.toml`, uguale a `__version__`; il `.deb` e
il `.rpm` scrivono una pre-release con la tilde (`0.5.0~rc1`), che sia dpkg sia rpm
mettono prima della versione finale.

**Quale pacchetto contiene Qt.** Il pacchetto Debian include PySide6 (le stesse
wheel fissate dell'AppImage, ridotte a ciò che il programma carica) in
`/usr/lib/install-os-in-usb`, perché Debian 12 e Ubuntu 24.04 LTS non hanno PySide6
e Debian 13 lo ha solo per il proprio Python; i suoi `Depends` sono le librerie di
sistema a cui Qt si collega, quindi apt le scarica. Fedora e Arch Linux hanno
PySide6 nei loro repository, quindi i loro pacchetti dipendono da quello e non
dipendono dall'architettura; i moduli stanno in `/usr/share/install-os-in-usb`,
fuori dalla site-packages numerata per versione, così un nuovo Python della
distribuzione non li lascia orfani. `packaging/linux/native/build_native.py`
costruisce entrambi, riusando i passaggi comuni di
`packaging/linux/deb/build_deb.py`.

**Risorse.** `install_os_in_usb/resources/` è un pacchetto Python che contiene
l'icona: `icon.svg` è il sorgente, mentre `icon-256.png` e `icon.ico` (con più
dimensioni) ne vengono ricavati da `packaging/render_icons.py` e sono nel
repository, così nessuna build ha bisogno del supporto SVG di Qt. I file sono
dichiarati come dati del pacchetto in `pyproject.toml` e si leggono sempre con
`importlib.resources` (`resources.read_bytes()`), mai tramite `__file__`, così si
caricano allo stesso modo da un checkout, da una wheel, da una build congelata per
Windows o da un'AppImage. A uno strumento di congelamento va detto di includere i
file di dati del pacchetto.

**Integrazione con il desktop.** `packaging/linux/` contiene la voce desktop e i
metadati AppStream. Entrambi, e l'icona installata, prendono il nome
dall'identificativo in DNS inverso `io.github.hackinglabs_stack.InstallOsInUsb`
(`resources.APP_ID`; gli id AppStream non ammettono trattini). La voce avvia
`install-os-in-usb`, il comando che ogni copia installata fornisce.

**Il contratto di `--version` / `--self-test`.** Ogni pacchetto viene verificato
con queste due opzioni, che quindi sono un'interfaccia stabile:

- `--version` stampa esattamente `install-os-in-usb <versione>` ed esce con 0,
  senza importare Qt.
- `--self-test` importa ogni modulo elencato in `selftest.MODULES` (per nome, così
  uno strumento di congelamento che segue gli import li vede tutti e un modulo
  mancante in una build viene segnalato per nome), esegue il controllo dei
  requisiti di ogni modalità, che legge soltanto, costruisce la finestra
  principale sulla piattaforma `offscreen` di Qt (impostata se `QT_QPA_PLATFORM`
  non lo è) e controlla che l'icona della finestra sia stata caricata. Stampa
  qualche riga che finisce con `OK` ed esce con 0; a qualsiasi errore stampa il
  traceback e `self-test FALLITO` ed esce con 1. Non tocca nessun disco.

Una build per Windows non ha console. Avviata direttamente da un terminale ha
`sys.stdout` a `None` e le due opzioni non stampano niente; con l'uscita rediretta
in un file o in una pipe stampano normalmente, ed è così che il workflow per
Windows legge `--version`. In ogni caso il risultato è nel codice di uscita.

**I workflow dei pacchetti.** Ogni pacchetto ha il suo workflow di GitHub Actions,
con la stessa forma:

- In una pull request che tocca ciò che finisce in quel pacchetto (`src/`,
  `pyproject.toml`, la cartella del pacchetto sotto `packaging/`, i file che i tre
  hanno in comune e, per l'AppImage e il pacchetto Windows, i testi delle licenze
  che contengono) o il workflow stesso, e su richiesta, costruisce il pacchetto e
  prova il file finito invece dei sorgenti: `--version` deve stampare la versione
  di `pyproject.toml`, `--self-test` deve uscire con 0 con
  `QT_QPA_PLATFORM=offscreen` e i testi delle licenze devono essere nel pacchetto.
  Il file resta disponibile come artifact del workflow.
- Quando viene pubblicata una release, `release-packages.yml` richiama i tre
  workflow. Ognuno controlla prima che il tag corrisponda alla versione del
  pacchetto, tramite `.github/actions/package-version`, che usa anche il workflow
  di PyPI; poi un solo job allega i file di quelli riusciti con
  `gh release upload --clobber`. Quel job, in quell'unico file, è il solo ad avere
  `contents: write`; tutto il resto gira con `contents: read`.
- Il workflow di PyPI, `publish.yml`, parte solo a mano. Costruisce sdist e wheel
  come i pacchetti costruiscono la loro: con il setuptools fissato in
  `packaging/build-requirements.txt` e `build` da
  `packaging/publish-requirements.txt`, entrambi con verifica degli hash, e
  `--no-isolation`. Prima di caricare qualunque cosa controlla che la wheel indichi
  quel setuptools come il backend che l'ha costruita.

`packaging/project_metadata.py` è l'unico punto in cui i pacchetti leggono
`pyproject.toml`: la versione, l'editore e l'indirizzo del progetto vengono da lì.
Una versione preliminare come `0.5.0rc1` diventa `0.5.0~rc1` nel `.deb`, che dpkg
ordina prima di `0.5.0`.

**Cosa è incluso e cosa no.** Le build per Windows e l'AppImage contengono un loro
Python e PySide6 (a run time si usano solo QtCore, QtGui e QtWidgets). Il `.deb` è
indipendente dall'architettura e usa Python 3 e PySide6 della distribuzione, che
apt installa insieme. Nessun pacchetto include i programmi che le modalità usano:
vengono cercati nel `PATH` al momento dell'uso, come quando si parte dai sorgenti:

- Modalità macchina virtuale: `qemu-system-x86_64`, il firmware OVMF sotto
  `/usr/share` su Linux, facoltativamente `swtpm`. Su Windows QEMU viene cercato
  anche in `C:\Program Files\qemu`.
- Offline Debian/Ubuntu: `wipefs`, `parted`, `udevadm`, `mkfs.vfat`, `mkfs.ext4`,
  `unsquashfs`, `blkid`, `mount`, `umount`, `chroot`, e i privilegi di root.
- Offline Windows: `diskpart`, `dism`, `bcdboot` e `powershell`, già presenti in
  Windows, e i privilegi di amministratore. L'eseguibile per Windows li chiede a
  ogni avvio (`requireAdministrator` nel suo manifest).

Restano fuori di proposito: QEMU e il firmware sono grandi, seguono rilasci e
correzioni di sicurezza propri, e i percorsi del firmware cambiano da una
distribuzione all'altra; gli strumenti Linux fanno parte di qualsiasi sistema in
grado di usare la modalità.

## Lingua dell'interfaccia

Dalla v0.5 ogni messaggio è scritto in inglese, con la sua traduzione italiana
([#18](https://github.com/hackinglabs-stack/install-os-in-usb/issues/18)), e il
programma parla la lingua del computer su cui gira.

- **Una sola funzione per ogni messaggio**, `core.i18n.translate(contesto, testo)`,
  nella finestra come nei backend. I backend non devono importare Qt e i loro
  messaggi arrivano alla finestra come semplici stringhe, quindi `self.tr()` di Qt
  ne coprirebbe solo metà; una ricerca in puro Python li copre tutti. Il contesto è
  la classe o il modulo a cui appartiene il messaggio. I segnaposto hanno un nome e
  si riempiono *dopo* la ricerca (`translate(...).format(error=exc)`), così una
  traduzione può spostarli.
- **I cataloghi sono file di Qt Linguist**, `resources/translations/<lingua>.ts`.
  `pyside6-lupdate` trova le chiamate a `translate()` e le aggiunge al file; chi
  traduce lo modifica con Qt Linguist o con un editor di testo. Il programma legge
  il `.ts` da sé con il parser XML standard, quindi non c'è un `.qm` da compilare,
  da versionare o da dimenticare in un pacchetto. Si usano solo le traduzioni
  finite; per il resto compare il testo inglese.
- **Quale lingua.** `INSTALL_OS_IN_USB_LANGUAGE=en` (o `it`) ne sceglie una. Senza,
  decide la lingua dell'interfaccia del computer (`core.i18n.system_languages`): su
  Linux come la legge gettext (`LANGUAGE`, poi `LC_ALL`, `LC_MESSAGES`, `LANG`), su
  Windows la lingua di *visualizzazione*, non il formato regionale, così un Windows
  in inglese con le date all'italiana riceve l'inglese. Vince la prima lingua che ha
  un catalogo; le altre ricevono l'inglese.
- **I testi di Qt.** I pulsanti standard delle finestre di dialogo (Sì, No, Annulla)
  sono di Qt; la finestra carica il catalogo `qtbase` di Qt per la stessa lingua.
  Senza (un pacchetto di distribuzione privo delle traduzioni di Qt) restano in
  inglese solo quei pulsanti.
- **I numeri.** `format_decimal()` prende il separatore decimale dal catalogo
  (contesto `numbers`), così le dimensioni si leggono `15,9 GB` in italiano e
  `15.9 GB` in inglese.
- **Non tradotto apposta:** ciò che viene scritto nel sistema installato (file di
  risposte, file in `/etc`, script di shell e i loro messaggi), i nomi degli
  strumenti che il codice confronta e il prefisso `QEMU: ` con cui la finestra
  filtra l'output di QEMU.
- **Protetto dai test.** Ogni chiamata a `translate()` deve scrivere il testo per
  esteso, avere una traduzione italiana finita con gli stessi segnaposto, e `it.ts`
  non deve contenere niente che il codice non dica più. `--self-test` controlla che
  ogni pacchetto contenga il catalogo italiano.

## Test

I test non devono mai richiedere un disco reale, i privilegi di root o la rete.
I comandi esterni vengono sostituiti da finti equivalenti e i test dell'interfaccia
girano sulla piattaforma `offscreen` di Qt. Quello che non si può verificare così
è se un disco preparato dalla modalità VM si avvii davvero su hardware reale:
per questo esiste il modello «report hardware» nelle issue.

## Cerchiamo tester e collaboratori!

Aiutaci a migliorare Install OS in USB. Cerchiamo utenti Windows e Linux disponibili a
testare il software, segnalare bug, suggerire miglioramenti e contribuire allo sviluppo
del progetto open source. Si parte dalla [guida per contribuire](../CONTRIBUTING.it.md), oppure da una
[segnalazione hardware](https://github.com/hackinglabs-stack/install-os-in-usb/issues/new?template=hardware_report.yml) — senza scrivere codice.
