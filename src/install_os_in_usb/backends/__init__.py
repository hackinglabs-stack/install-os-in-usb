"""Motori di installazione.

Ogni backend espone una classe con metodo ``run(iso, disk, options, progress)``.
- vm: avvia l'installer nativo in QEMU con il disco USB passato come disco fisico.
- linux_offline: estrazione diretta di distribuzioni Debian/Ubuntu (in sviluppo).
- windows_offline: applicazione install.wim con wimlib + file di avvio (in sviluppo).
"""
