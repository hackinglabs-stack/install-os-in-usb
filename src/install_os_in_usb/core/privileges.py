"""Privilege elevation: polkit/sudo on Linux, UAC on Windows.

Writing to a whole physical disk needs administrator rights on every supported
platform.  Rather than asking the user to start the whole application as root,
only the command that touches the disk is elevated.

On Linux ``pkexec`` is preferred because it shows a graphical prompt, but it
clears the environment, which would leave a graphical child process such as
QEMU without a display.  The variables listed in :data:`GUI_ENV_VARS` are
therefore re-injected through ``env`` on the far side of the elevation.
"""

from __future__ import annotations

import ctypes
import os
import platform
import shutil

# Environment variables a graphical child process needs after elevation.
GUI_ENV_VARS = (
    "DISPLAY",
    "XAUTHORITY",
    "WAYLAND_DISPLAY",
    "XDG_RUNTIME_DIR",
    "QT_QPA_PLATFORM",
    "SDL_VIDEODRIVER",
)


def is_elevated() -> bool:
    """Return True when the current process already has administrator rights."""
    if platform.system() == "Windows":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            return False
    try:
        return os.geteuid() == 0
    except AttributeError:  # pragma: no cover - non-POSIX without Windows
        return False


def elevation_tool() -> str | None:
    """Return the name of the elevation helper available on this system.

    ``None`` means no helper was found; on Windows elevation is handled by the
    operating system itself, so ``"uac"`` is reported instead of a binary.
    """
    if platform.system() == "Windows":
        return "uac"
    for tool in ("pkexec", "sudo"):
        if shutil.which(tool):
            return tool
    return None


def _gui_env_assignments(env: dict[str, str] | None = None) -> list[str]:
    """Return ``NAME=value`` pairs for the GUI variables that are actually set."""
    source = os.environ if env is None else env
    return [f"{name}={source[name]}" for name in GUI_ENV_VARS if source.get(name)]


def elevate_command(command: list[str], env: dict[str, str] | None = None) -> list[str]:
    """Wrap ``command`` so that it runs with administrator rights.

    The command is returned unchanged when the process is already elevated, or
    when the platform elevates the process as a whole (Windows/UAC).
    """
    if not command:
        raise ValueError("command must not be empty")
    if is_elevated():
        return list(command)

    tool = elevation_tool()
    if tool == "pkexec":
        assignments = _gui_env_assignments(env)
        if assignments:
            return ["pkexec", "env", *assignments, *command]
        return ["pkexec", *command]
    if tool == "sudo":
        # -E keeps the environment, so the GUI variables survive on their own.
        return ["sudo", "-E", *command]
    # "uac" or None: run as-is and let the caller report a missing privilege.
    return list(command)


def privilege_hint() -> str:
    """Return a user-facing hint about how to obtain the missing privileges."""
    if is_elevated():
        return ""
    if platform.system() == "Windows":
        return (
            "Avvia il programma come amministratore: fai clic destro sul "
            "collegamento e scegli «Esegui come amministratore»."
        )
    if elevation_tool() is None:
        return (
            "Non è stato trovato né pkexec né sudo. Installa il pacchetto "
            "«policykit-1» oppure avvia il programma come root."
        )
    return "Verrà chiesta la password di amministratore."
