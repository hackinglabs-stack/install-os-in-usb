"""Offline Windows backend: apply a Windows image straight onto the drive (v0.3).

Instead of running Windows Setup inside QEMU, this backend does what Setup
itself does, with the tools every Windows 10/11 machine already has:

1. ``diskpart``: a GPT disk with an EFI system partition (FAT32), the
   Microsoft reserved partition and a Windows partition (NTFS).
2. ``DISM /Apply-Image``: one edition of ``sources\\install.wim`` (or
   ``install.esd``) from the ISO, mounted with ``Mount-DiskImage``.
3. ``Windows\\Panther\\unattend.xml``: account, language, time zone, computer
   name and the portability settings, read at the first boot
   (``backends/unattend.py``).
4. ``DISM /Apply-Unattend``: SAN policy 4, so the drive never mounts the
   internal disks of the PCs it boots on - Microsoft's Windows To Go step.
5. ``bcdboot W:\\Windows /s S: /f UEFI``: the boot files on the drive's own
   ESP and **no** boot entry in the firmware of the machine running this;
   with ``/s`` bcdboot relies on ``EFI\\BOOT\\BOOTX64.EFI``, which is then
   checked (``core/esp.py``).

Windows' own hardware checks (TPM, Secure Boot, CPU) belong to Setup, which
never runs here.

**Windows hosts only, for now.**  On Linux the image could be applied with
wimlib, but the boot configuration (BCD) is a registry hive only ``bcdboot``
writes reliably; doing it from Linux needs its own research.  From Linux,
Windows installs through VM mode.

Like the Linux backend, the decisions live in pure functions (the diskpart
script, command lines, edition choice, progress parsing) and the few
wrappers that touch the machine are replaced in the tests.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass

from install_os_in_usb.backends import unattend
from install_os_in_usb.backends.base import (
    BackendError,
    InstallRequest,
    ProgressCallback,
    Requirement,
)
from install_os_in_usb.core import disks, esp, privileges, proc, unmount
from install_os_in_usb.core.i18n import translate

ESP_SIZE_MB = 300
MSR_SIZE_MB = 16

REQUIRED_TOOLS: tuple[str, ...] = ("diskpart", "dism", "bcdboot", "powershell")

# Where the image sits on a Windows installation medium, in order of preference.
IMAGE_CANDIDATES: tuple[str, ...] = ("sources/install.wim", "sources/install.esd")
SPLIT_IMAGE = "sources/install.swm"

# Drive letters tried for the two partitions while they are being written.
# S: and W: are the ones Microsoft's own procedures use.
_PREFERRED_LETTERS = ("S", "W")
_FALLBACK_LETTERS = "RTUVXYZPQONMLKJIHGFED"

# DISM prints "[==========         50.0%                    ]", redrawn with a
# carriage return; some languages use a decimal comma.
_DISM_PERCENT_RE = re.compile(r"(\d{1,3})(?:[.,]\d+)?%")

# Progress range of the image application, the longest step by far.
APPLY_LOW, APPLY_HIGH = 15, 80
APPLY_STEPS = 20
_FULL = 100

_PRO_RE = re.compile(r"\bpro$", re.IGNORECASE)

# How DISM reports an image's architecture: the PROCESSOR_ARCHITECTURE_*
# number, as the name answer files and Windows itself use for it.
IMAGE_ARCHITECTURES: dict[int, str] = {0: "x86", 5: "arm", 6: "ia64", 9: "amd64", 12: "arm64"}
# The same, should a DISM ever answer with a word instead of the number.
_ARCHITECTURE_NAMES: dict[str, str] = {"x64": "amd64", "x86_64": "amd64", "i386": "x86"}
_TIMEOUT_S = 120


@dataclass(frozen=True)
class WimImage:
    """One edition inside install.wim/esd."""

    index: int
    name: str
    description: str = ""


# ----------------------------------------------------------------------
# Pure helpers
# ----------------------------------------------------------------------
def diskpart_script(
    disk_number: int,
    esp_letter: str,
    windows_letter: str,
    esp_size_mb: int = ESP_SIZE_MB,
) -> str:
    """The partition plan: GPT, ESP (FAT32), MSR, Windows (NTFS).

    ``online``/``attributes`` undo what VM mode or a crashed run may have left
    (an offline or read-only disk); ``noerr`` because there is usually
    nothing to undo.  Every other command stops the script on failure.
    """
    return "\n".join(
        [
            f"select disk {disk_number}",
            "online disk noerr",
            "attributes disk clear readonly noerr",
            "clean",
            "convert gpt",
            f"create partition efi size={esp_size_mb}",
            'format quick fs=fat32 label="System"',
            f"assign letter={esp_letter}",
            f"create partition msr size={MSR_SIZE_MB}",
            "create partition primary",
            'format quick fs=ntfs label="Windows"',
            f"assign letter={windows_letter}",
            "exit",
            "",
        ]
    )


def remove_letters_script(letters: Sequence[str]) -> str:
    """Take the temporary drive letters away again (``noerr``: best effort)."""
    lines: list[str] = []
    for letter in letters:
        lines += [f"select volume {letter} noerr", f"remove letter={letter} noerr"]
    return "\n".join([*lines, "exit", ""])


def pick_letters(used: set[str], count: int = 2) -> list[str]:
    """Free drive letters for the ESP and the Windows partition."""
    taken = {letter.upper() for letter in used}
    free = [c for c in (*_PREFERRED_LETTERS, *_FALLBACK_LETTERS) if c not in taken]
    if len(free) < count:
        raise BackendError(
            translate("windows_offline", "There are no free drive letters for the partitions.")
        )
    return free[:count]


def apply_image_command(image: str, index: int, target: str) -> list[str]:
    return ["dism", "/Apply-Image", f"/ImageFile:{image}", f"/Index:{index}", f"/ApplyDir:{target}"]


def apply_unattend_command(target: str, answer_file: str) -> list[str]:
    return ["dism", f"/Image:{target}", f"/Apply-Unattend:{answer_file}"]


def bcdboot_command(
    windows_dir: str, esp_letter: str, language: str, tool: str = "bcdboot"
) -> list[str]:
    """Boot files on the drive's ESP, no boot entry on this machine.

    With ``/s`` bcdboot writes to the named partition and relies on the
    firmware opening ``EFI\\BOOT\\BOOTX64.EFI`` - Microsoft documents it for
    "a drive that will be booted on another computer".
    """
    return [tool, windows_dir, "/s", f"{esp_letter}:", "/f", "UEFI", "/l", language]


def image_bcdboot(windows_dir: str) -> str:
    """The applied image's own bcdboot, falling back to this machine's.

    Microsoft's deployment scripts run ``W:\\Windows\\System32\\bcdboot.exe``:
    the boot files then match the Windows being installed, not an older
    Windows that happens to run this program.
    """
    own = os.path.join(windows_dir, "System32", "bcdboot.exe")
    return own if os.path.isfile(own) else "bcdboot"


def parse_images(output: str) -> list[WimImage]:
    """Read ``Get-WindowsImage | ConvertTo-Json`` (one object or a list)."""
    try:
        data = json.loads(output) if output.strip() else []
    except json.JSONDecodeError as exc:
        raise BackendError(
            translate("windows_offline", "Could not read the list of editions: {error}").format(
                error=exc
            )
        ) from exc
    if isinstance(data, dict):
        data = [data]
    return [
        WimImage(
            index=int(item["ImageIndex"]),
            name=str(item.get("ImageName") or ""),
            description=str(item.get("ImageDescription") or ""),
        )
        for item in data
    ]


def choose_image(images: list[WimImage], preferred: str = "") -> WimImage:
    """The edition to apply.

    An explicit choice is matched against the edition names (exactly, then as
    a part of the name); with no choice, Pro when the image has it, because
    a home-made portable system usually wants it, otherwise the first one.
    """
    if not images:
        raise BackendError(
            translate("windows_offline", "The Windows image does not contain any edition.")
        )
    wanted = preferred.strip().lower()
    if wanted:
        exact = [i for i in images if i.name.lower() == wanted]
        partial = [i for i in images if wanted in i.name.lower()]
        # "Pro" should pick "Windows 11 Pro", not "Windows 11 Pro N".
        partial.sort(key=lambda i: len(i.name))
        if exact or partial:
            return (exact or partial)[0]
        names = ", ".join(i.name for i in images)
        raise BackendError(
            translate(
                "windows_offline", 'Edition "{edition}" not found. Available editions: {editions}.'
            ).format(edition=preferred, editions=names)
        )
    pro = [i for i in images if _PRO_RE.search(i.name)]
    return pro[0] if pro else images[0]


def parse_languages(output: str) -> tuple[list[str], str]:
    """Read ``(Languages, default language)`` from ``Get-WindowsImage -Index``."""
    try:
        data = json.loads(output) if output.strip() else {}
    except json.JSONDecodeError as exc:
        raise BackendError(
            translate("windows_offline", "Could not read the edition details: {error}").format(
                error=exc
            )
        ) from exc
    if isinstance(data, list):
        data = data[0] if data else {}
    languages = [str(language) for language in data.get("Languages") or []]
    default_index = data.get("DefaultLanguageIndex")
    default = ""
    if isinstance(default_index, int) and 0 <= default_index < len(languages):
        default = languages[default_index]
    return languages, default


def parse_architecture(output: str) -> str:
    """The image's architecture from ``Get-WindowsImage -Index``.

    ``"amd64"``, ``"arm64"``, ``"x86"``...; for a value this program has no
    name for, the value itself, which is then refused as "not amd64"; an
    empty string only when DISM reported nothing at all.
    """
    try:
        data = json.loads(output) if output.strip() else {}
    except json.JSONDecodeError as exc:
        raise BackendError(
            translate("windows_offline", "Could not read the edition details: {error}").format(
                error=exc
            )
        ) from exc
    if isinstance(data, list):
        data = data[0] if data else {}
    code = data.get("Architecture")
    if code is None or isinstance(code, bool):
        return ""
    # DISM gives the number.  A word, or the number as text, must not open
    # the guard by being unexpected: anything that is there is compared.
    text = str(code).strip().lower()
    if not text:
        return ""
    if text.isdigit():
        return IMAGE_ARCHITECTURES.get(int(text), text)
    return _ARCHITECTURE_NAMES.get(text, text)


def require_supported_architecture(architecture: str) -> None:
    """Refuse an image this program would turn into a drive that half works.

    The answer file names ``amd64`` in every component, and Windows ignores
    in silence a component written for another architecture: no local
    account, so the first boot demands a Microsoft account; no portability
    settings; and no SAN policy, so a Windows started from the drive brings
    the host PC's internal disks online read-write - the damage the answer
    file exists to prevent.  The boot files are x64 only as well
    (``EFI\\BOOT\\BOOTX64.EFI``).  An image whose architecture DISM did not
    report is let through.
    """
    if not architecture or architecture == unattend.ARCHITECTURE:
        return
    raise BackendError(
        translate(
            "windows_offline",
            "This Windows image is for {processors}. The program only prepares drives "
            "for 64-bit (x64) PCs: with any other architecture Windows would silently "
            "ignore the answer file, which means no local account and other PCs' "
            "internal disks left online. Use a 64-bit (x64) Windows ISO.",
        ).format(processors=_processors(architecture))
    )


def _processors(architecture: str) -> str:
    """The processors an image is for, as the refusal above names them."""
    if architecture == "x86":
        return translate("windows_offline", "32-bit (x86) processors")
    if architecture == "arm":
        return translate("windows_offline", "32-bit ARM processors")
    if architecture == "arm64":
        return translate("windows_offline", "64-bit ARM (arm64) processors")
    if architecture == "ia64":
        return translate("windows_offline", "Itanium processors")
    return translate("windows_offline", "processors of type {architecture}").format(
        architecture=architecture
    )


def dism_percent(line: str) -> int | None:
    """The last percentage in one redraw of DISM's progress bar."""
    matches = _DISM_PERCENT_RE.findall(line)
    if not matches:
        return None
    value = int(matches[-1])
    return value if 0 <= value <= _FULL else None


def apply_progress(percent: int) -> int:
    """Map DISM's 0-100 onto the backend's apply range."""
    return APPLY_LOW + (APPLY_HIGH - APPLY_LOW) * percent // _FULL


def find_image(root: str) -> str:
    """The install image on a mounted ISO, refusing split images."""
    for candidate in IMAGE_CANDIDATES:
        path = os.path.join(root, *candidate.split("/"))
        if os.path.isfile(path):
            return path
    if os.path.isfile(os.path.join(root, *SPLIT_IMAGE.split("/"))):
        raise BackendError(
            translate(
                "windows_offline",
                "This ISO holds a Windows image split into several files (install.swm), "
                "which is not supported yet. Use an original Microsoft ISO.",
            )
        )
    raise BackendError(
        translate(
            "windows_offline",
            "This ISO does not hold a Windows installation (sources\\install.wim or "
            "sources\\install.esd). For other systems, use virtual machine mode.",
        )
    )


def account_settings(
    request: InstallRequest, languages: list[str], default_language: str
) -> unattend.AccountSettings:
    """Translate the form into what the answer file needs."""
    user = request.user
    return unattend.AccountSettings(
        username=user.username,
        full_name=user.full_name,
        password=user.password,
        computer_name=unattend.computer_name(user),
        language=unattend.windows_language(user.locale),
        ui_language=unattend.choose_ui_language(user.locale, languages, default_language),
        time_zone=unattend.windows_time_zone(user.timezone),
    )


# ----------------------------------------------------------------------
# Validation and requirements
# ----------------------------------------------------------------------
def validate_request(request: InstallRequest) -> None:
    """Raise :class:`BackendError` when the request cannot be carried out."""
    if not request.iso_path:
        raise BackendError(translate("windows_offline", "No ISO file selected."))
    if not os.path.isfile(request.iso_path):
        raise BackendError(
            translate("windows_offline", "ISO file not found: {path}").format(path=request.iso_path)
        )
    if not request.disk_device:
        raise BackendError(translate("windows_offline", "No USB drive selected."))
    if unmount.windows_disk_number(request.disk_device) is None:
        raise BackendError(
            translate("windows_offline", "Drive name not recognised: {device}").format(
                device=request.disk_device
            )
        )
    unattend.validate_windows_settings(request.user)


def check_requirements() -> list[Requirement]:
    """Report which external dependencies of this backend are available."""
    on_windows = platform.system() == "Windows"
    # "Windows" and the tool names are names, the same in every language, and
    # _install() lists the missing ones by them: they stay out of the catalog.
    requirements = [
        Requirement(
            name="Windows",
            found=on_windows,
            detail=platform.system()
            if on_windows
            else translate(
                "windows_offline",
                "only works from Windows for now: from Linux, use virtual machine mode",
            ),
        )
    ]
    for tool in REQUIRED_TOOLS:
        path = shutil.which(tool)
        requirements.append(
            Requirement(
                name=tool,
                found=path is not None,
                detail=path or translate("windows_offline", "{tool} not found").format(tool=tool),
            )
        )
    elevated = privileges.is_elevated()
    requirements.append(
        Requirement(
            name=translate("windows_offline", "Administrator privileges"),
            found=elevated,
            detail=translate("windows_offline", "yes")
            if elevated
            else privileges.run_as_admin_detail(),
        )
    )
    return requirements


def host_problem() -> str:
    """Why this machine cannot run the mode at all; empty when it can.

    Asked before the confirmation dialog, so nobody types the erase word only
    to be told the mode cannot run here.
    """
    if platform.system() != "Windows":
        return translate(
            "windows_offline",
            "Offline Windows mode only works from Windows for now. From Linux, use "
            '"Virtual machine".',
        )
    if not privileges.is_elevated():
        # The installed executable always asks for elevation, so this mostly
        # reaches people running from source; the advice names their build.
        return translate(
            "windows_offline",
            "Offline Windows mode writes the drive with diskpart and DISM, so it needs "
            "administrator privileges. {hint}",
        ).format(hint=privileges.run_as_admin_hint())
    return ""


def missing_requirements() -> list[Requirement]:
    return [r for r in check_requirements() if not r.found and not r.optional]


def used_drive_letters() -> set[str]:
    """Letters already in use on this machine (Windows only)."""
    if platform.system() != "Windows":
        return set()
    import ctypes

    mask = ctypes.windll.kernel32.GetLogicalDrives()  # type: ignore[attr-defined]
    return {chr(ord("A") + bit) for bit in range(26) if mask & (1 << bit)}


class _Cancelled(Exception):
    """Internal signal: the user asked to stop the installation."""


def _console_encoding() -> str:
    """DISM, diskpart and bcdboot write in the console (OEM) code page."""
    return "oem" if platform.system() == "Windows" else "utf-8"


class WindowsOfflineBackend:
    """Apply a Windows image onto a USB drive without a virtual machine."""

    def __init__(self) -> None:
        self._process: subprocess.Popen[str] | None = None
        self._cancelled = False
        # While tidying up, a click on Cancel must not interrupt the commands
        # that give the letters back and close the ISO.
        self._cleaning = False
        self._workdir: str | None = None
        self._mounted_iso: str | None = None
        self._letters: list[str] = []

    # ------------------------------------------------------------------
    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def cancel(self) -> None:
        """Stop the run; safe from another thread and before anything started."""
        self._cancelled = True
        if self._cleaning:
            return
        process = self._process
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()

    # ------------------------------------------------------------------
    def run(self, request: InstallRequest, progress: ProgressCallback) -> int:
        """Carry out the installation.  Returns 0, also when cancelled."""
        try:
            return self._run(request, progress)
        finally:
            self._cleanup(progress)

    def _run(self, request: InstallRequest, progress: ProgressCallback) -> int:
        try:
            return self._install(request, progress)
        except _Cancelled:
            progress(100, translate("windows_offline", "Installation cancelled."))
            return 0

    def _install(self, request: InstallRequest, progress: ProgressCallback) -> int:
        progress(0, translate("windows_offline", "Checking the requirements…"))
        validate_request(request)
        if platform.system() != "Windows":
            raise BackendError(
                translate(
                    "windows_offline",
                    "Offline Windows mode only works from Windows for now. From Linux, "
                    "use virtual machine mode.",
                )
            )
        missing = [r.name for r in check_requirements() if not r.found]
        if missing:
            raise BackendError(
                translate("windows_offline", "Missing requirements: {requirements}.").format(
                    requirements=", ".join(missing)
                )
            )
        disk_number = unmount.windows_disk_number(request.disk_device)
        assert disk_number is not None  # checked by validate_request

        self._workdir = tempfile.mkdtemp(prefix="install-os-in-usb-")
        progress(2, translate("windows_offline", "Opening the ISO…"))
        iso_root = self._mount_iso(request.iso_path)
        image = find_image(iso_root)
        self._check_cancelled()

        progress(4, translate("windows_offline", "Reading the Windows editions…"))
        chosen = choose_image(self._list_images(image), request.windows_edition)
        progress(
            None,
            translate("windows_offline", "Edition: {edition} (index {index}).").format(
                edition=chosen.name, index=chosen.index
            ),
        )
        details = self._image_details(image, chosen.index)
        # Before the drive is touched: see require_supported_architecture().
        self._check_architecture(details, progress)
        languages, default_language = parse_languages(details)
        account = account_settings(request, languages, default_language)
        progress(
            None,
            translate("windows_offline", "Windows language: {language}.").format(
                language=account.ui_language
            ),
        )
        self._check_cancelled()

        esp_letter, windows_letter = pick_letters(used_drive_letters())
        progress(
            6,
            translate("windows_offline", "Preparing the drive {device}…").format(
                device=request.disk_device
            ),
        )
        disks.ensure_unchanged(request.disk_device, request.expected_disk)
        progress(
            8, translate("windows_offline", "Creating the partitions (GPT: EFI, MSR, Windows)…")
        )
        self._diskpart(diskpart_script(disk_number, esp_letter, windows_letter))
        # Only now are the letters certainly ours: if diskpart stopped before
        # assigning them, cleanup must not take them from another volume.
        self._letters = [esp_letter, windows_letter]
        target = f"{windows_letter}:\\"

        progress(
            APPLY_LOW,
            translate(
                "windows_offline", "Copying {edition} to the drive (the longest part)…"
            ).format(edition=chosen.name),
        )
        self._apply_image(image, chosen.index, target, progress)

        progress(
            82,
            translate("windows_offline", "Writing the answer file (account, language, time zone)…"),
        )
        panther = os.path.join(target, "Windows", "Panther")
        self._write_file(
            os.path.join(panther, "unattend.xml"), unattend.offline_answer_file(account)
        )

        progress(
            85,
            translate("windows_offline", "Keeping other PCs' internal disks offline (SAN policy)…"),
        )
        san_policy = os.path.join(self._workdir, "san_policy.xml")
        self._write_file(san_policy, unattend.san_policy_answer_file())
        self._run_command(apply_unattend_command(target, san_policy))

        progress(90, translate("windows_offline", "Writing the UEFI boot files (bcdboot)…"))
        windows_dir = os.path.join(target, "Windows")
        self._run_command(
            bcdboot_command(
                windows_dir, esp_letter, account.ui_language, image_bcdboot(windows_dir)
            )
        )
        progress(94, translate("windows_offline", "Checking that it boots on other PCs…"))
        for line in esp.repair_fallback(f"{esp_letter}:\\"):
            progress(None, line)

        progress(96, translate("windows_offline", "Writing the data still in memory to the drive…"))
        self._flush(progress)
        progress(97, translate("windows_offline", "Cleaning up…"))
        progress(
            100,
            translate(
                "windows_offline",
                "Installation complete. At the first start Windows sets up the devices and "
                "creates the account: it can take a few minutes and a few restarts.",
            ),
        )
        return 0

    # ------------------------------------------------------------------
    # Thin wrappers: the only code that touches the machine
    # ------------------------------------------------------------------
    def _check_cancelled(self) -> None:
        if self._cancelled and not self._cleaning:
            raise _Cancelled

    def _run_command(
        self, argv: Sequence[str], on_line: ProgressCallback | None = None
    ) -> str:
        """Run one command, optionally reading its output as it arrives."""
        self._check_cancelled()
        try:
            process = subprocess.Popen(
                list(argv),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding=_console_encoding(),
                errors="replace",
                creationflags=proc.no_window_flags(),
            )
        except OSError as exc:
            raise BackendError(
                translate("windows_offline", "Could not run {command}: {error}").format(
                    command=argv[0], error=exc
                )
            ) from exc
        self._process = process
        lines: list[str] = []
        assert process.stdout is not None
        for raw_line in process.stdout:
            line = raw_line.rstrip()
            lines.append(line)
            if on_line is not None and line:
                on_line(None, line)
        code = process.wait()
        self._process = None
        self._check_cancelled()
        output = "\n".join(lines).strip()
        if code != 0:
            if output:
                raise BackendError(
                    translate(
                        "windows_offline", "The command {command} failed (code {code}).\n{output}"
                    ).format(command=argv[0], code=code, output=output[-2000:])
                )
            raise BackendError(
                translate("windows_offline", "The command {command} failed (code {code}).").format(
                    command=argv[0], code=code
                )
            )
        return output

    def _powershell(self, script: str) -> str:
        """Run a PowerShell script; any error stops it with a non-zero exit code.

        Without ``Stop`` most cmdlet errors are non-terminating: the script
        would carry on and exit 0 with an empty answer.
        """
        return self._run_command(
            ["powershell", "-NoProfile", "-Command", f"$ErrorActionPreference = 'Stop'; {script}"]
        )

    def _diskpart(self, script: str) -> str:
        assert self._workdir is not None
        path = os.path.join(self._workdir, "diskpart.txt")
        self._write_file(path, script)
        return self._run_command(["diskpart", "/s", path])

    def _apply_image(
        self, image: str, index: int, target: str, progress: ProgressCallback
    ) -> None:
        last_step = -1

        def on_line(_percent: int | None, line: str) -> None:
            nonlocal last_step
            value = dism_percent(line)
            if value is None:
                return
            step = value * APPLY_STEPS // _FULL
            if step != last_step:
                last_step = step
                progress(
                    apply_progress(value),
                    translate("windows_offline", "Copying Windows to the drive: {percent}%").format(
                        percent=value
                    ),
                )

        self._run_command(apply_image_command(image, index, target), on_line)

    def _mount_iso(self, iso_path: str) -> str:
        """Mount the ISO (or reuse it if the user already opened it).

        The path is normalised first: Qt hands out ``C:/...`` and Windows keeps
        track of attached images by their ``C:\\...`` spelling.
        """
        iso_path = os.path.normpath(iso_path)
        quoted = iso_path.replace("'", "''")
        output = self._powershell(
            f"$i = Get-DiskImage -ImagePath '{quoted}'; $was = $i.Attached; "
            f"if (-not $was) {{ $i = Mount-DiskImage -ImagePath '{quoted}' -PassThru }}; "
            "$l = ($i | Get-Volume).DriveLetter; \"$was|$l\""
        )
        lines = output.strip().splitlines() or [""]
        was_attached, _, letter = lines[-1].partition("|")
        if was_attached.strip().lower() != "true":
            # Ours to close, even if what follows fails.
            self._mounted_iso = iso_path
        if not letter.strip():
            raise BackendError(
                translate(
                    "windows_offline", "The ISO was opened but Windows did not give it a letter."
                )
            )
        return f"{letter.strip()}:\\"

    def _list_images(self, image: str) -> list[WimImage]:
        quoted = image.replace("'", "''")
        return parse_images(
            self._powershell(
                f"Get-WindowsImage -ImagePath '{quoted}' | "
                "Select-Object ImageIndex, ImageName, ImageDescription | "
                "ConvertTo-Json -Compress"
            )
        )

    @staticmethod
    def _check_architecture(details: str, progress: ProgressCallback) -> None:
        architecture = parse_architecture(details)
        require_supported_architecture(architecture)
        if not architecture:
            # Let through, but not in silence: silence is what #30 was about.
            progress(
                None,
                translate(
                    "windows_offline",
                    "Warning: DISM did not report the image's architecture. The program "
                    "treats it as x64; if it is not, Windows will ignore the answer file "
                    "(no local account, the internal disks of other PCs online).",
                ),
            )

    def _image_details(self, image: str, index: int) -> str:
        """One edition's details as JSON, for the ``parse_*`` functions.

        Only this form of the call has them: without ``-Index``,
        ``Get-WindowsImage`` lists names and sizes and no architecture.
        """
        quoted = image.replace("'", "''")
        return self._powershell(
            f"Get-WindowsImage -ImagePath '{quoted}' -Index {index} | "
            "Select-Object Languages, DefaultLanguageIndex, Architecture | "
            "ConvertTo-Json -Compress"
        )

    def _write_file(self, path: str, content: str) -> None:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
        except OSError as exc:
            raise BackendError(
                translate("windows_offline", "Could not write {path}: {error}").format(
                    path=path, error=exc
                )
            ) from exc

    def _flush(self, progress: ProgressCallback) -> None:
        """Write what Windows still holds in memory to the drive.

        Users unplug as soon as the window says "completed"; removing the
        drive letters does not flush the volumes.
        """
        letters = ",".join(self._letters)
        try:
            self._powershell(f"Write-VolumeCache -DriveLetter {letters}")
        except BackendError as exc:
            progress(
                None,
                translate(
                    "windows_offline",
                    "Warning: writing the cache failed ({error}). Before unplugging the "
                    'drive, use "Safely Remove Hardware".',
                ).format(error=exc),
            )

    # ------------------------------------------------------------------
    def _cleanup(self, progress: ProgressCallback) -> None:
        """Give the letters back, close the ISO, remove the work directory.

        Reports instead of raising: a failure to tidy up must not mask the
        result of the installation.  The lines are collected and handed to
        ``progress`` at the end: it is the caller's callback, and one that
        raised half way would leave the ISO mounted and the work directory
        behind.
        """
        report: list[str] = []
        self._cleaning = True
        try:
            self._release_letters(report)
        finally:
            try:
                if self._mounted_iso:
                    quoted = self._mounted_iso.replace("'", "''")
                    try:
                        self._powershell(f"Dismount-DiskImage -ImagePath '{quoted}' | Out-Null")
                    except BackendError as exc:
                        report.append(
                            translate(
                                "windows_offline", "Warning: the ISO is still open: {error}"
                            ).format(error=exc)
                        )
            finally:
                if self._workdir:
                    shutil.rmtree(self._workdir, ignore_errors=True)
                self._cleaning = False
                self._workdir = None
                self._mounted_iso = None
                self._letters = []
                self._process = None
        for line in report:
            progress(None, line)

    def _release_letters(self, report: list[str]) -> None:
        if not (self._letters and self._workdir):
            return
        try:
            self._diskpart(remove_letters_script(self._letters))
        except BackendError as exc:
            report.append(
                translate("windows_offline", "Warning: drive letters not removed: {error}").format(
                    error=exc
                )
            )
        # Every removal line is "noerr", so diskpart cannot say which one
        # failed: look instead.
        left = [letter for letter in self._letters if os.path.exists(f"{letter}:\\")]
        if left:
            report.append(
                translate(
                    "windows_offline",
                    "Warning: the letters {letters} are still assigned. They will go away "
                    "when the drive is unplugged.",
                ).format(letters=", ".join(f"{letter}:" for letter in left))
            )
