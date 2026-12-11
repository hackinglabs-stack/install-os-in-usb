"""Punto di ingresso dell'applicazione."""

import sys


def main() -> int:
    from install_os_in_usb.gui.app import run

    return run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
