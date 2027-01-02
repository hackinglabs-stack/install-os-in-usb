"""Prototype activation and recovery for the portable volume (experiment for #78).

Nothing here is used by the program, and nothing here is an approved design.
It tests one candidate: the file name is the only pointer to the active image
(the rule of ``experiments/portable-selector``), and activating a staged copy
is a short sequence of renames that either boot path can read at any point.

Files in the ``images`` folder of the volume::

    system.vtoy              the active image
    system-previous.vtoy     the previous version (starts only when chosen)
    .pending-*.raw           a staged candidate (draft #80 names; never starts)
    .retired-previous.raw    the older previous version, set aside (never starts)

Activation, one directory sync after each step::

    1. system-previous.vtoy -> .retired-previous.raw   (only if it exists)
    2. system.vtoy          -> system-previous.vtoy
    3. .pending-*.raw       -> system.vtoy
    4. delete .retired-previous.raw                     (only if it exists)

Only step 2 leaves no ``system.vtoy``. Then both paths ask the user to choose
the previous version explicitly, and ``recover`` renames it back.

Commands (run on a mounted volume; markers only, no system is started)::

    activate.py activate IMAGES CANDIDATE [--stop-after N] [--no-sync-last]
    activate.py recover IMAGES
    activate.py choose IMAGES

``--stop-after N`` ends the process right after step N, as a crash would.
``--no-sync-last`` skips the directory sync of that last step, so that a
simulated unplug can lose it. No third-party modules.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ACTIVE = "system.vtoy"
PREVIOUS = "system-previous.vtoy"
RETIRED = ".retired-previous.raw"
PENDING_PREFIX = ".pending-"


def sync_dir(folder: Path) -> None:
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _rename(folder: Path, old: str, new: str) -> None:
    # os.rename would replace an existing target; a lost target is never an option.
    if (folder / new).exists():
        raise FileExistsError(f"{new} already exists")
    os.rename(folder / old, folder / new)


def activate(folder: Path, candidate: str, stop_after: int | None, sync_last: bool) -> None:
    if not candidate.startswith(PENDING_PREFIX) or "/" in candidate:
        raise ValueError("The candidate must be a .pending-*.raw file in the images folder")
    if not (folder / ACTIVE).is_file() or not (folder / candidate).is_file():
        raise FileNotFoundError("Activation needs an active image and a staged candidate")
    if (folder / RETIRED).exists():
        raise FileExistsError("Run recover first: an older previous version is set aside")

    def step(number: int, action) -> None:
        action()
        last = stop_after == number
        if not (last and not sync_last):
            sync_dir(folder)
        if last:
            print(f"STOPPED after step {number}", flush=True)
            os._exit(137)  # as a crash: no cleanup, no further step

    has_previous = (folder / PREVIOUS).is_file()
    step(1, (lambda: _rename(folder, PREVIOUS, RETIRED)) if has_previous else (lambda: None))
    step(2, lambda: _rename(folder, ACTIVE, PREVIOUS))
    step(3, lambda: _rename(folder, candidate, ACTIVE))
    step(4, (lambda: os.unlink(folder / RETIRED)) if has_previous else (lambda: None))
    print("ACTIVATED")


def recover(folder: Path) -> str:
    """Bring the folder back to a state with one active image. Never touches a candidate."""
    active = (folder / ACTIVE).is_file()
    previous = (folder / PREVIOUS).is_file()
    retired = (folder / RETIRED).is_file()
    actions = []
    if not active and previous:
        # Stopped after step 2: the new copy was never active. Roll back.
        _rename(folder, PREVIOUS, ACTIVE)
        actions.append("previous restored as active")
        previous = False
    if retired and not previous:
        # Stopped after step 1, or rolled back above: put the older previous back.
        _rename(folder, RETIRED, PREVIOUS)
        actions.append("older previous restored")
    elif retired:
        # Stopped after step 3: the switch is done; the older previous can go.
        os.unlink(folder / RETIRED)
        actions.append("older previous deleted")
    if actions:
        sync_dir(folder)
    if not (folder / ACTIVE).is_file():
        return "nothing to start"
    return "; ".join(actions) or "nothing to do"


def choose(folder: Path) -> str:
    """The launcher's rule, the same as the GRUB selector's. Never a candidate."""
    if (folder / ACTIVE).is_file():
        return "active"
    if (folder / PREVIOUS).is_file():
        return "previous-needs-choice"
    return "none"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    act = sub.add_parser("activate")
    act.add_argument("images", type=Path)
    act.add_argument("candidate")
    act.add_argument("--stop-after", type=int, choices=range(1, 5))
    act.add_argument("--no-sync-last", action="store_true")
    for name in ("recover", "choose"):
        sub.add_parser(name).add_argument("images", type=Path)
    args = parser.parse_args(argv)
    if args.command == "activate":
        activate(args.images, args.candidate, args.stop_after, not args.no_sync_last)
    elif args.command == "recover":
        print(f"RECOVER: {recover(args.images)}")
    else:
        print(f"CHOICE: {choose(args.images)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
