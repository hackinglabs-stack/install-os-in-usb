# Politica di sicurezza

🇬🇧 [English version](SECURITY.md)

## Perché qui conta

Questo programma gira con privilegi di amministratore e scrive direttamente su dispositivi a
blocchi. Un difetto può tradursi in un disco cancellato: prendiamo le segnalazioni sul serio
e preferiamo ricevere un sospetto infondato piuttosto che perderci un problema reale.

## Versioni supportate

Il progetto è in fase pre-alpha. È supportato solo l'ultimo commit su `main`; non esistono
ancora versioni rilasciate da correggere.

## Come segnalare una vulnerabilità

**Non aprire una issue pubblica per un problema di sicurezza.**

Segnalalo privatamente, in uno di questi due modi:

1. **Segnalazione privata su GitHub** — dalla
   [scheda Security](https://github.com/hackinglabs-stack/install-os-in-usb/security/advisories/new),
   scegli "Report a vulnerability". È la strada preferibile.
2. **Email** — scrivi a **info@hackinglabs.it** indicando nell'oggetto "install-os-in-usb security".

Informazioni utili da includere: in cosa consiste il problema, come riprodurlo, su quale
commit l'hai provato, il tuo sistema operativo e cosa potrebbe perderci un malintenzionato
(o un utente sfortunato).

## Cosa succede dopo

- Puntiamo a confermare la ricezione entro **7 giorni**.
- Ti diremo se siamo riusciti a riprodurre il problema e cosa intendiamo fare.
- Quando la correzione è pubblicata ti citiamo con nome o nickname, salvo tua diversa preferenza.

## Ambito

Rientra nell'ambito tutto ciò che è in questo repository, in particolare la selezione del
dispositivo, il partizionamento, l'elevazione dei privilegi e la gestione dei file ISO e
delle righe di comando.

Non rientrano le vulnerabilità di QEMU, wimlib, Windows o delle distribuzioni Linux che
vengono installate: vanno segnalate al progetto di competenza. Se non è ovvio a chi spetti,
siamo volentieri d'aiuto per capirlo.
