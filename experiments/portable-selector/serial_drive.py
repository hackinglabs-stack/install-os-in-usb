"""Run QEMU with its serial console on a socket, log it, and press Enter once when asked.

Usage: serial_drive.py LOG SECONDS CHOOSE -- QEMU-COMMAND...

CHOOSE is a text to wait for on the console before pressing Enter, or "-" to
press nothing.  The last line printed says how QEMU ended:

    EXIT: halted        QEMU exited with status 0 (the guest powered off)
    EXIT: timeout       still running after SECONDS, stopped by this script
    EXIT: error N       QEMU exited with another status

Experiment for #78; no third-party modules.
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import tempfile
import time

ESCAPES = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z]")


def main(argv: list[str]) -> int:
    log_path, seconds, choose = argv[0], float(argv[1]), argv[2]
    command = argv[argv.index("--") + 1 :]
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "serial")
        qemu = subprocess.Popen(
            [*command, "-serial", f"unix:{path},server=on,wait=on"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        console = socket.socket(socket.AF_UNIX)
        for _ in range(100):
            try:
                console.connect(path)
                break
            except OSError:
                time.sleep(0.1)
        else:
            qemu.kill()
            print("EXIT: error no-console")
            return 1
        console.settimeout(0.5)
        seen = b""
        pressed = choose == "-"
        deadline = time.monotonic() + seconds
        while qemu.poll() is None and time.monotonic() < deadline:
            try:
                chunk = console.recv(4096)
            except TimeoutError:
                chunk = b""
            except OSError:
                break
            seen += chunk
            plain = ESCAPES.sub(b"", seen)
            if not pressed and choose.encode() in plain:
                time.sleep(1)  # let GRUB finish drawing the menu
                console.sendall(b"\r")
                print(f"SENT: Enter after {choose!r}")
                pressed = True
        if qemu.poll() is None:
            qemu.kill()
            qemu.wait()
            outcome = "timeout"
        else:
            outcome = "halted" if qemu.returncode == 0 else f"error {qemu.returncode}"
        console.close()
    with open(log_path, "wb") as log:
        log.write(ESCAPES.sub(b"", seen).replace(b"\r", b""))
    print(f"EXIT: {outcome}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
