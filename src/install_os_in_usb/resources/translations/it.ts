<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE TS>
<TS version="2.1" language="it" sourcelanguage="en">
<context>
    <name>InstallWorker</name>
    <message>
        <source>Unexpected error: {error}</source>
        <translation>Errore imprevisto: {error}</translation>
    </message>
    <message>
        <source>Installation cancelled by the user.</source>
        <translation>Installazione annullata dall&apos;utente.</translation>
    </message>
    <message>
        <source>Installation complete. You can unplug the drive and try it on another PC.</source>
        <translation>Installazione completata. Puoi estrarre il disco e provarlo su un altro PC.</translation>
    </message>
</context>
<context>
    <name>disks</name>
    <message>
        <source>Unknown</source>
        <translation>Sconosciuto</translation>
    </message>
    <message>
        <source>The drive {device} is too small: it needs at least {needed} GB, the drive has {size}.</source>
        <translation>Il disco {device} è troppo piccolo: servono almeno {needed} GB, il disco ne ha {size}.</translation>
    </message>
    <message>
        <source>The ISO file is on the drive {device} itself, which would be erased. Copy the ISO to another drive and try again.</source>
        <translation>Il file ISO si trova proprio sul disco {device}, che verrebbe cancellato. Copia la ISO su un altro disco e riprova.</translation>
    </message>
    <message>
        <source>serial number {actual} instead of {expected}</source>
        <translation>numero di serie {actual} invece di {expected}</translation>
    </message>
    <message>
        <source>{actual} GB instead of {expected} GB</source>
        <translation>{actual} GB invece di {expected} GB</translation>
    </message>
    <message>
        <source>model &quot;{actual}&quot; instead of &quot;{expected}&quot;</source>
        <translation>modello «{actual}» invece di «{expected}»</translation>
    </message>
    <message>
        <source>The drive {device} is no longer connected, or no longer among the USB drives that can be erased. Plug it in again, press &quot;Refresh&quot; and try again.</source>
        <translation>Il disco {device} non è più collegato, o non è più tra i dischi USB che si possono cancellare. Ricollegalo, premi «Aggiorna» e riprova.</translation>
    </message>
    <message>
        <source>{device} is no longer the drive you chose ({differences}). Press &quot;Refresh&quot;, check the drive again and try again.</source>
        <translation>{device} non è più il disco che hai scelto ({differences}). Premi «Aggiorna», ricontrolla il disco e riprova.</translation>
    </message>
</context>
<context>
    <name>esp</name>
    <message>
        <source>Note: {path} was already there and has been left as it was.</source>
        <translation>Nota: {path} c&apos;era già ed è rimasto com&apos;era.</translation>
    </message>
    <message>
        <source>Note: the EFI partition holds a bootable kernel ({kernel}) but no boot manager: the drive only starts where the firmware has an entry pointing to that file.</source>
        <translation>Nota: sulla partizione EFI c&apos;è un kernel avviabile ({kernel}) ma nessun boot manager: il disco si avvia solo dove il firmware ha una voce che punta a quel file.</translation>
    </message>
    <message>
        <source>Removed fbx64.efi: no boot entry will be written into the PCs&apos; firmware.</source>
        <translation>Rimosso fbx64.efi: nessuna voce verrà scritta nel firmware dei PC.</translation>
    </message>
    <message>
        <source>Note: the drive holds shim&apos;s fbx64.efi: the first time the drive starts on a PC, a boot entry will be added to that PC&apos;s firmware. It has been left where it is because, without grubx64.efi next to BOOTX64.EFI, it is what starts the drive.</source>
        <translation>Nota: sul disco c&apos;è fbx64.efi di shim: al primo avvio su ogni PC verrà aggiunta una voce di avvio nel firmware di quel PC. È rimasto dov&apos;è perché, senza grubx64.efi accanto a BOOTX64.EFI, è ciò che fa partire il disco.</translation>
    </message>
    <message>
        <source>EFI/BOOT/BOOTX64.EFI is missing from the EFI partition: the drive would not start on other PCs.</source>
        <translation>Sulla partizione EFI manca EFI/BOOT/BOOTX64.EFI: il disco non si avvierebbe sugli altri PC.</translation>
    </message>
    <message>
        <source>EFI/BOOT/BOOTX64.EFI is shim, but there is no grubx64.efi next to it: the drive would stop while starting with &quot;Failed to open {path}&quot;.</source>
        <translation>EFI/BOOT/BOOTX64.EFI è shim, ma accanto non c&apos;è grubx64.efi: il disco si fermerebbe all&apos;avvio con «Failed to open {path}».</translation>
    </message>
    <message>
        <source>EFI/BOOT/BOOTX64.EFI is there: the drive starts on other UEFI PCs too.</source>
        <translation>EFI/BOOT/BOOTX64.EFI presente: il disco si avvia anche su altri PC UEFI.</translation>
    </message>
    <message>
        <source>Warning: the EFI partition holds no boot loader this program recognises. The drive may only start in the virtual machine.</source>
        <translation>Attenzione: sulla partizione EFI non c&apos;è un bootloader riconosciuto. Il disco potrebbe avviarsi solo nella macchina virtuale.</translation>
    </message>
    <message>
        <source>Added EFI/BOOT/BOOTX64.EFI (a copy of {source}): without it, the drive would only have started in the virtual machine.</source>
        <translation>Aggiunto EFI/BOOT/BOOTX64.EFI (copia di {source}): senza, il disco si sarebbe avviato solo nella macchina virtuale.</translation>
    </message>
    <message>
        <source>lsblk could not read {device} (code {code}): {detail}</source>
        <translation>lsblk non è riuscito a leggere {device} (codice {code}): {detail}</translation>
    </message>
    <message>
        <source>lsblk could not read {device} (code {code})</source>
        <translation>lsblk non è riuscito a leggere {device} (codice {code})</translation>
    </message>
    <message>
        <source>unreadable answer from lsblk for {device}</source>
        <translation>risposta di lsblk non leggibile per {device}</translation>
    </message>
    <message>
        <source>could not mount {partition}: {detail}</source>
        <translation>impossibile montare {partition}: {detail}</translation>
    </message>
    <message>
        <source>{partition} was mounted, but where is not known</source>
        <translation>{partition} montata, ma non si sa dove</translation>
    </message>
    <message>
        <source>could not mount the EFI partition: {detail}</source>
        <translation>impossibile montare la partizione EFI: {detail}</translation>
    </message>
    <message>
        <source>the EFI partition is still mounted in {folder} ({detail}): before unplugging the drive, use &quot;Safely Remove Hardware&quot;</source>
        <translation>la partizione EFI è rimasta montata in {folder} ({detail}): prima di staccare il disco usa «Rimozione sicura dell&apos;hardware»</translation>
    </message>
    <message>
        <source>the EFI partition is still mounted in {folder}: before unplugging the drive, use &quot;Safely Remove Hardware&quot;</source>
        <translation>la partizione EFI è rimasta montata in {folder}: prima di staccare il disco usa «Rimozione sicura dell&apos;hardware»</translation>
    </message>
    <message>
        <source>Warning: no EFI partition found on the drive. The drive may not start on other PCs.</source>
        <translation>Attenzione: nessuna partizione EFI trovata sul disco. Il disco potrebbe non avviarsi sugli altri PC.</translation>
    </message>
    <message>
        <source>Warning: {error}.</source>
        <translation>Attenzione: {error}.</translation>
    </message>
    <message>
        <source>Warning: the boot files could not be checked ({error}). If the drive does not start on another PC, choose it from the firmware&apos;s boot menu.</source>
        <translation>Attenzione: controllo dei file di avvio non riuscito ({error}). Se il disco non si avvia su un altro PC, sceglilo dal menu di avvio del firmware.</translation>
    </message>
</context>
<context>
    <name>privileges</name>
    <message>
        <source>Close the program and start it again by right-clicking it and choosing &quot;Run as administrator&quot;, or from its Start menu entry if you installed it.</source>
        <translation>Chiudi il programma e riavvialo con il tasto destro sul programma e «Esegui come amministratore», oppure dalla sua voce nel menu Start se l&apos;hai installato.</translation>
    </message>
    <message>
        <source>Close the program, open PowerShell as administrator (right-click the Start button, then &quot;Terminal (Admin)&quot; or &quot;Windows PowerShell (Admin)&quot;) and start it again from there with:

{command}</source>
        <translation>Chiudi il programma, apri PowerShell come amministratore (tasto destro sul pulsante Start, poi «Terminale (amministratore)» o «Windows PowerShell (amministratore)») e riavvialo da lì con:

{command}</translation>
    </message>
    <message>
        <source>Start the program as administrator (right-click it, &quot;Run as administrator&quot;).</source>
        <translation>Avvia il programma come amministratore (tasto destro, «Esegui come amministratore»).</translation>
    </message>
    <message>
        <source>Start the program as root (for example with sudo).</source>
        <translation>Avvia il programma come root (per esempio con sudo).</translation>
    </message>
    <message>
        <source>Close the program and start the AppImage again as root from a terminal:

{command}</source>
        <translation>Chiudi il programma e riavvia l&apos;AppImage come root da un terminale:

{command}</translation>
    </message>
    <message>
        <source>Close the program and start it again as root from a terminal:

{command}</source>
        <translation>Chiudi il programma e riavvialo come root da un terminale:

{command}</translation>
    </message>
    <message>
        <source>or:</source>
        <translation>oppure:</translation>
    </message>
    <message>
        <source>start the program again with &quot;Run as administrator&quot; (or from the Start menu, if you installed it)</source>
        <translation>riavvia il programma con «Esegui come amministratore» (o dal menu Start, se l&apos;hai installato)</translation>
    </message>
    <message>
        <source>start it again from PowerShell opened as administrator: {command}</source>
        <translation>riavvialo da PowerShell aperto come amministratore: {command}</translation>
    </message>
    <message>
        <source>start the program as administrator</source>
        <translation>avvia il programma come amministratore</translation>
    </message>
    <message>
        <source>root privileges are needed: {command}</source>
        <translation>servono i privilegi di root: {command}</translation>
    </message>
    <message>
        <source>root privileges are needed</source>
        <translation>servono i privilegi di root</translation>
    </message>
    <message>
        <source>Windows will ask for User Account Control (UAC) confirmation before starting QEMU.</source>
        <translation>Windows chiederà la conferma dell&apos;Account utente (UAC) prima di avviare QEMU.</translation>
    </message>
    <message>
        <source>Neither pkexec nor sudo was found. Install the &quot;policykit-1&quot; package or start the program as root.</source>
        <translation>Non è stato trovato né pkexec né sudo. Installa il pacchetto «policykit-1» oppure avvia il programma come root.</translation>
    </message>
    <message>
        <source>You will be asked for the administrator password.</source>
        <translation>Verrà chiesta la password di amministratore.</translation>
    </message>
</context>
<context>
    <name>report</name>
    <message>
        <source>not found</source>
        <translation>non trovato</translation>
    </message>
    <message>
        <source>unreadable ({error})</source>
        <translation>non leggibile ({error})</translation>
    </message>
    <message>
        <source>unreadable</source>
        <translation>non leggibile</translation>
    </message>
    <message>
        <source>Install OS in USB — log</source>
        <translation>Install OS in USB — registro</translation>
    </message>
    <message>
        <source>Version: {version}</source>
        <translation>Versione: {version}</translation>
    </message>
    <message>
        <source>Operating system: {system}</source>
        <translation>Sistema operativo: {system}</translation>
    </message>
    <message>
        <source>QEMU: not checked</source>
        <translation>QEMU: non controllato</translation>
    </message>
    <message>
        <source>Mode: {mode}</source>
        <translation>Modalità: {mode}</translation>
    </message>
    <message>
        <source>ISO: (none)</source>
        <translation>ISO: (nessuna)</translation>
    </message>
    <message>
        <source>Drive: {device}</source>
        <translation>Disco: {device}</translation>
    </message>
    <message>
        <source>Drive: (none)</source>
        <translation>Disco: (nessuno)</translation>
    </message>
    <message>
        <source>Requirements:</source>
        <translation>Requisiti:</translation>
    </message>
    <message>
        <source>(optional)</source>
        <translation>(facoltativo)</translation>
    </message>
    <message>
        <source>(none)</source>
        <translation>(nessuno)</translation>
    </message>
</context>
<context>
    <name>unmount</name>
    <message>
        <source>Unsupported operating system: {system}</source>
        <translation>Sistema operativo non supportato: {system}</translation>
    </message>
    <message>
        <source>No partition mounted on {device}.</source>
        <translation>Nessuna partizione montata su {device}.</translation>
    </message>
    <message>
        <source>Unmounted {partition}.</source>
        <translation>Smontata {partition}.</translation>
    </message>
    <message>
        <source>Could not unmount {partitions}. Close the programs that are using the drive and try again.</source>
        <translation>Impossibile smontare: {partitions}. Chiudi i programmi che stanno usando il disco e riprova.</translation>
    </message>
    <message>
        <source>Unrecognised drive name: {device}</source>
        <translation>Nome del disco non riconosciuto: {device}</translation>
    </message>
    <message>
        <source>Could not take disk {number} offline: {error}</source>
        <translation>Impossibile mettere offline il disco {number}: {error}</translation>
    </message>
    <message>
        <source>Could not take disk {number} offline. Administrator rights are needed. {detail}</source>
        <translation>Impossibile mettere offline il disco {number}. Servono i privilegi di amministratore. {detail}</translation>
    </message>
    <message>
        <source>Disk {number} taken offline.</source>
        <translation>Disco {number} messo offline.</translation>
    </message>
    <message>
        <source>Warning: could not bring disk {number} back online: {error}</source>
        <translation>Attenzione: impossibile rimettere online il disco {number}: {error}</translation>
    </message>
    <message>
        <source>Warning: disk {number} is still offline. Bring it back online from Disk Management. {detail}</source>
        <translation>Attenzione: il disco {number} è rimasto offline. Rimettilo online da Gestione dischi. {detail}</translation>
    </message>
    <message>
        <source>Disk {number} back online.</source>
        <translation>Disco {number} rimesso online.</translation>
    </message>
</context>
</TS>
