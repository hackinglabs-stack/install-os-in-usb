"""Windows answer files (``unattend.xml``), generated as plain text.

Everything here is a pure function: settings in, XML out.  Two callers:

* **VM mode** (:func:`vm_answer_file`) hands Windows Setup a tiny answer file
  on a second virtual drive.  It answers no question - the installation stays
  interactive - and only makes the result portable.
* **Offline Windows mode** (:func:`offline_answer_file`) writes the full
  answer file into ``Windows\\Panther`` of the applied image: account,
  language, time zone, computer name, plus the same portability settings.

The portability settings, and why each one is there:

* **SAN policy 4 (OFFLINE_INTERNAL).**  Windows' client default (1) mounts
  every disk it finds.  A Windows that boots from USB on somebody else's PC
  would mount that PC's internal disks read-write, which can damage a
  hibernated Windows on them.  This is the setting Microsoft's Windows To Go
  procedure applies, in the ``offlineServicing`` pass.
* **No automatic device encryption.**  BitLocker device encryption seals its
  key to the TPM of the machine that ran Setup - in VM mode the *emulated*
  TPM - so the drive would ask for the 48-digit recovery key on the first
  real PC.  Windows To Go never used the TPM for the same reason.
* **No hibernation.**  A hibernated (or "fast startup") Windows woken up on
  different hardware is a crash waiting to happen; Windows To Go turned it off.

``PortableOperatingSystem`` is deliberately *not* set: Microsoft documents it
as the Windows To Go marker that makes Setup and servicing behave as on a
Windows To Go workspace, and a wrongly set value as the cause of failures
(KB 2778881).
"""

from __future__ import annotations

import base64
import difflib
import re
from dataclasses import dataclass
from xml.sax.saxutils import escape

from install_os_in_usb.backends.base import BackendError, UserSettings
from install_os_in_usb.backends.windows_zones import NO_WINDOWS_ZONE, WINDOWS_TIME_ZONES
from install_os_in_usb.core.i18n import translate

# OFFLINE_INTERNAL: internal disks offline, external disks and the boot disk
# online (VDS_SAN_POLICY).
SAN_POLICY_OFFLINE_INTERNAL = 4

# Run during the specialize pass, as SYSTEM, before anyone has logged in.
# The descriptions go into the answer file, not in front of the user, so they
# stay out of the catalog: the file is the same whatever the program's language,
# and written in English like the rest of the repository.
PORTABILITY_COMMANDS: tuple[tuple[str, str], ...] = (
    (
        r'reg add "HKLM\SYSTEM\CurrentControlSet\Control\BitLocker" '
        r"/v PreventDeviceEncryption /t REG_DWORD /d 1 /f",
        "No automatic encryption tied to this PC's TPM",
    ),
    (
        r'reg add "HKLM\SYSTEM\CurrentControlSet\Control\Power" '
        r"/v HibernateEnabledDefault /t REG_DWORD /d 0 /f",
        "No hibernation: the drive moves from one PC to another",
    ),
    (
        r'reg add "HKLM\SYSTEM\CurrentControlSet\Control\Power" '
        r"/v HibernateEnabled /t REG_DWORD /d 0 /f",
        "No hibernation and no Fast Startup",
    ),
)

_HEADER = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<unattend xmlns="urn:schemas-microsoft-com:unattend" '
    'xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">\n'
)
_FOOTER = "</unattend>\n"
# The one architecture these answer files are written for.  Windows matches a
# component by name *and* architecture and ignores, without a word outside
# setupact.log, one that does not match: on an arm64 or 32-bit image the whole
# file would do nothing - no account, no SAN policy.  So the backends refuse
# such an image instead (windows_offline.require_supported_architecture).
ARCHITECTURE = "amd64"

_COMPONENT = (
    f'<component name="{{name}}" processorArchitecture="{ARCHITECTURE}" '
    'publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">'
)

# A Windows language tag: language, optional Script, REGION (two letters or a
# UN M.49 number, as in es-419), optional variant - it-IT, sr-Latn-RS,
# zh-Hans-CN, ca-ES-valencia.  "_" is accepted between the parts because the
# form speaks glibc ("it_IT.UTF-8").  Used with fullmatch().
_LANGUAGE_RE = re.compile(
    r"(?P<language>[A-Za-z]{2,3})"
    r"(?:[-_](?P<script>[A-Za-z]{4}))?"
    r"[-_](?P<region>[A-Za-z]{2}|[0-9]{3})"
    r"(?:[-_](?P<variant>[A-Za-z0-9]{5,8}|[0-9][A-Za-z0-9]{3}))?"
)
# What glibc writes after "@", as the script or variant Windows uses for it.
# "euro" only ever selected a currency symbol.
_GLIBC_MODIFIERS: dict[str, tuple[str, str]] = {
    "latin": ("Latn", ""),
    "cyrillic": ("Cyrl", ""),
    "devanagari": ("Deva", ""),
    "valencia": ("", "valencia"),
    "euro": ("", ""),
}
_MODIFIER_RE = re.compile(r"[A-Za-z0-9]+")
# Local account names: at most 20 characters, none of these, not only dots
# or spaces.
_ACCOUNT_FORBIDDEN = set('"/\\[]:;|=,+*?<>@')
_RESERVED_ACCOUNTS = {
    "administrator",
    "guest",
    "defaultaccount",
    "wdagutilityaccount",
    "system",
    "administrators",
    "users",
}
_MAX_ACCOUNT_LENGTH = 20
_MAX_FULL_NAME_LENGTH = 256
_FIRST_PRINTABLE = 32

# Characters XML 1.0 has no way to represent, not even as an entity reference:
# the C0 controls except tab/CR/LF, the surrogate halves, and the two
# non-characters at the end of the Basic Multilingual Plane.  They are worth a
# rule of their own because ``escape()`` does not touch them - it only replaces
# ``&``, ``<`` and ``>`` - so one of them in a form field travels all the way
# into the answer file and makes it unparseable.
_XML_FORBIDDEN_RE = re.compile(
    "[\u0000-\u0008\u000b\u000c\u000e-\u001f\ud800-\udfff\ufffe\uffff]"
)

_MAX_COMPUTER_NAME = 15
# NetBIOS computer names: 1-15 letters, digits and hyphens, not only digits.
# Used with fullmatch(): "$" would let a trailing newline through.
_COMPUTER_NAME_RE = re.compile(r"[A-Za-z0-9-]{1,15}")


def xml_unsafe(text: str) -> bool:
    """True when ``text`` cannot be put in an XML document at all.

    Windows reads the answer file with a strict parser: a single character
    from this set and the whole file is rejected, which happens at the first
    boot - long after the drive has been erased and the image applied.
    """
    return _XML_FORBIDDEN_RE.search(text) is not None


# ----------------------------------------------------------------------
# Settings translated from the Linux-style form
# ----------------------------------------------------------------------
def windows_language(locale: str) -> str:
    """The Windows language tag for what the form holds.

    ``it_IT.UTF-8`` -> ``it-IT``; ``es_419`` -> ``es-419``;
    ``sr_RS@latin`` -> ``sr-Latn-RS``; ``ca_ES@valencia`` -> ``ca-ES-valencia``.
    A tag already written the Windows way (``zh-Hans-CN``) passes through,
    with its capitals put right.

    A region is required: the answer file's locale settings take
    ``language-REGION``, and a bare ``it`` or glibc's ``C`` name no country's
    formats.
    """
    name, _, modifier = locale.partition("@")
    name = name.split(".", 1)[0]
    modifier = modifier.split(".", 1)[0].lower()
    match = _LANGUAGE_RE.fullmatch(name)
    if not match or (modifier and not _MODIFIER_RE.fullmatch(modifier)):
        raise BackendError(
            translate(
                "unattend",
                "Language not valid for Windows: {locale}. Write it with the country, like "
                "en_US.UTF-8 or en-US.",
            ).format(locale=repr(locale))
        )
    # A modifier Windows has no word for (glibc has a dozen) is left out
    # rather than refused: the language and the country are still right.
    script, variant = _GLIBC_MODIFIERS.get(modifier, ("", ""))
    parts = [
        match["language"].lower(),
        (match["script"] or script).title(),
        match["region"].upper(),
        (match["variant"] or variant).lower(),
    ]
    return "-".join(part for part in parts if part)


def windows_time_zone(timezone: str) -> str:
    """``Europe/Rome`` -> ``W. Europe Standard Time``.

    The table is CLDR's, with every name a zone has had: see
    :mod:`install_os_in_usb.backends.windows_zones`.
    """
    try:
        return WINDOWS_TIME_ZONES[timezone]
    except KeyError:
        pass
    if timezone in NO_WINDOWS_ZONE:
        # A real place, spelled right: a "did you mean" would be an insult.
        raise BackendError(
            translate(
                "unattend",
                "Windows has no time zone for {timezone}. Choose one with the same time, "
                "for example UTC, and correct it in Windows if needed.",
            ).format(timezone=timezone)
        )
    # Usually a typo or the wrong capitals: name what it probably was.
    by_lower = {name.lower(): name for name in WINDOWS_TIME_ZONES}
    close = difflib.get_close_matches(timezone.lower(), list(by_lower), n=3, cutoff=0.6)
    if close:
        zones = ", ".join(by_lower[name] for name in close)
        raise BackendError(
            translate(
                "unattend", "Time zone not recognised: {timezone}. Did you mean {zones}?"
            ).format(timezone=repr(timezone), zones=zones)
        )
    raise BackendError(
        translate(
            "unattend",
            "Time zone not recognised: {timezone}. Write it as Continent/City, like "
            "Europe/Rome or Asia/Kolkata.",
        ).format(timezone=repr(timezone))
    )


def computer_name(settings: UserSettings) -> str:
    """The NetBIOS computer name, derived from the user name when left empty.

    Windows refuses an account named like the computer, so the derived name
    is ``<user>-PC`` rather than the user name itself.
    """
    if settings.hostname:
        return settings.hostname
    cleaned = re.sub(r"[^A-Za-z0-9-]", "", settings.username)[: _MAX_COMPUTER_NAME - 3]
    return f"{cleaned}-PC" if cleaned and not cleaned.isdigit() else "PC-USB"


def validate_windows_settings(settings: UserSettings) -> None:
    """Raise :class:`BackendError` for settings Windows would refuse."""
    name = settings.username
    if not name:
        raise BackendError(
            translate("unattend", "User name missing: offline mode creates an account.")
        )
    if (
        len(name) > _MAX_ACCOUNT_LENGTH
        or any(c in _ACCOUNT_FORBIDDEN for c in name)
        or not name.strip(". ")
        or any(ord(c) < _FIRST_PRINTABLE for c in name)
    ):
        raise BackendError(
            translate(
                "unattend",
                "User name not valid for Windows: {name} (at most 20 characters, "
                'none of " / \\ [ ] : ; | = , + * ? < > @).',
            ).format(name=name)
        )
    if name.lower() in _RESERVED_ACCOUNTS:
        raise BackendError(
            translate("unattend", "User name reserved by Windows: {name}.").format(name=name)
        )
    host = computer_name(settings)
    if not _COMPUTER_NAME_RE.fullmatch(host) or host.isdigit():
        raise BackendError(
            translate(
                "unattend",
                "Computer name not valid for Windows: {name} (1 to 15 letters, digits "
                "or hyphens, not only digits).",
            ).format(name=host)
        )
    if host.lower() == name.lower():
        raise BackendError(
            translate(
                "unattend",
                "Windows does not accept an account with the same name as the computer: "
                "change the computer name or the user name.",
            )
        )
    full_name = settings.full_name
    if any(c in full_name for c in "\r\n\t") or len(full_name) > _MAX_FULL_NAME_LENGTH:
        raise BackendError(translate("unattend", "Full name not valid: no line breaks."))
    if xml_unsafe(full_name):
        # Word puts a vertical tab (U+000B) in the clipboard for Shift+Enter,
        # so "paste your name from a document" is the ordinary way to hit this.
        raise BackendError(
            translate(
                "unattend",
                "Full name not valid: it contains an invisible character that Windows "
                "cannot read. Type it by hand instead of pasting it.",
            )
        )
    if "\n" in settings.password or "\r" in settings.password:
        raise BackendError(translate("unattend", "The password cannot contain line breaks."))
    if not settings.password:
        raise BackendError(
            translate(
                "unattend",
                "Enter a password: Windows does not allow signing in over the network "
                "or remotely to an account without a password.",
            )
        )
    windows_language(settings.locale)
    windows_time_zone(settings.timezone)


def choose_ui_language(locale: str, image_languages: list[str], default: str) -> str:
    """The display language: the user's own if the image has it, else the image's.

    An image only carries the languages it was built with; asking for another
    one would leave Setup with nothing to show.
    """
    wanted = windows_language(locale).lower()
    for language in image_languages:
        if language.lower() == wanted:
            return language
    return default or (image_languages[0] if image_languages else "en-US")


def encode_password(password: str, purpose: str = "Password") -> str:
    """The ``PlainText=false`` form: base64 of UTF-16LE ``password + purpose``.

    This is obfuscation, not encryption - it only keeps the password from
    being readable at a glance.  Windows removes it from the cached answer
    file once Setup has used it.
    """
    return base64.b64encode((password + purpose).encode("utf-16-le")).decode("ascii")


# ----------------------------------------------------------------------
# XML
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class AccountSettings:
    """The parts of an offline answer file that come from the form."""

    username: str
    full_name: str
    password: str
    computer_name: str
    language: str
    ui_language: str
    time_zone: str


def _component(name: str, body: str) -> str:
    return f"    {_COMPONENT.format(name=name)}\n{body}    </component>\n"


def _san_policy_settings() -> str:
    body = f"      <SanPolicy>{SAN_POLICY_OFFLINE_INTERNAL}</SanPolicy>\n"
    return (
        '  <settings pass="offlineServicing">\n'
        + _component("Microsoft-Windows-PartitionManager", body)
        + "  </settings>\n"
    )


def _run_synchronous() -> str:
    commands = []
    for order, (path, description) in enumerate(PORTABILITY_COMMANDS, start=1):
        commands.append(
            '        <RunSynchronousCommand wcm:action="add">\n'
            f"          <Order>{order}</Order>\n"
            f"          <Path>{escape(path)}</Path>\n"
            f"          <Description>{escape(description)}</Description>\n"
            "        </RunSynchronousCommand>\n"
        )
    return "      <RunSynchronous>\n" + "".join(commands) + "      </RunSynchronous>\n"


def san_policy_answer_file() -> str:
    """Only the offlineServicing pass, for ``DISM /Apply-Unattend`` on an image.

    This is how Microsoft's Windows To Go procedure sets the SAN policy of an
    applied image before its first boot.
    """
    return _HEADER + _san_policy_settings() + _FOOTER


def vm_answer_file() -> str:
    """The answer file VM mode puts next to a Windows installer.

    It answers none of Setup's questions, so the installation stays exactly
    as interactive as before; it only carries the portability settings.
    """
    specialize = (
        '  <settings pass="specialize">\n'
        + _component("Microsoft-Windows-Deployment", _run_synchronous())
        + "  </settings>\n"
    )
    return _HEADER + _san_policy_settings() + specialize + _FOOTER


def offline_answer_file(account: AccountSettings) -> str:
    """The answer file for an image applied offline, read at its first boot.

    The account, language, region and time zone are answered here, so the
    first boot goes from "Getting ready" to the desktop of that account; the
    privacy questions are still asked.  The SAN policy is applied separately
    with :func:`san_policy_answer_file` before the first boot.
    """
    password = encode_password(account.password)
    specialize = (
        '  <settings pass="specialize">\n'
        + _component(
            "Microsoft-Windows-Shell-Setup",
            f"      <ComputerName>{escape(account.computer_name)}</ComputerName>\n"
            f"      <TimeZone>{escape(account.time_zone)}</TimeZone>\n",
        )
        + _component("Microsoft-Windows-Deployment", _run_synchronous())
        + "  </settings>\n"
    )
    international = (
        f"      <InputLocale>{escape(account.language)}</InputLocale>\n"
        f"      <SystemLocale>{escape(account.language)}</SystemLocale>\n"
        f"      <UILanguage>{escape(account.ui_language)}</UILanguage>\n"
        f"      <UserLocale>{escape(account.language)}</UserLocale>\n"
    )
    shell = (
        "      <OOBE>\n"
        "        <HideOEMRegistrationScreen>true</HideOEMRegistrationScreen>\n"
        "        <HideOnlineAccountScreens>true</HideOnlineAccountScreens>\n"
        "        <HideLocalAccountScreen>true</HideLocalAccountScreen>\n"
        "      </OOBE>\n"
        "      <UserAccounts>\n"
        "        <LocalAccounts>\n"
        '          <LocalAccount wcm:action="add">\n'
        f"            <Name>{escape(account.username)}</Name>\n"
        f"            <DisplayName>{escape(account.full_name or account.username)}</DisplayName>\n"
        "            <Group>Administrators</Group>\n"
        "            <Password>\n"
        f"              <Value>{password}</Value>\n"
        "              <PlainText>false</PlainText>\n"
        "            </Password>\n"
        "          </LocalAccount>\n"
        "        </LocalAccounts>\n"
        "      </UserAccounts>\n"
        f"      <TimeZone>{escape(account.time_zone)}</TimeZone>\n"
    )
    oobe = (
        '  <settings pass="oobeSystem">\n'
        + _component("Microsoft-Windows-International-Core", international)
        + _component("Microsoft-Windows-Shell-Setup", shell)
        + "  </settings>\n"
    )
    return _HEADER + specialize + oobe + _FOOTER
