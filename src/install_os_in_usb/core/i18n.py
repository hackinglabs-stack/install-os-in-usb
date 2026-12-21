"""The interface language: one catalog per language, one function per message.

Every message the user can read goes through :func:`translate`, the window's
and the backends' alike.  The backends must not import Qt, and their messages
reach the window as plain strings through the progress callback, so the
lookup is plain Python too, shared by both sides instead of having one
mechanism for widgets and another for engines.

* **Source text is English**, like the rest of the repository; the context
  is the class or module the message belongs to::

      translate("InstallWorker", "Unexpected error: {error}").format(error=exc)

  Placeholders are named and filled in *after* the lookup, so a translation
  may move them around.  An f-string inside the call would never match the
  catalog.
* **Catalogs are Qt Linguist files** (``resources/translations/<lang>.ts``):
  ``pyside6-lupdate`` finds the calls above and adds them to the file, and a
  translator edits it with Qt Linguist or any text editor.  They are read here
  with the standard XML parser, so there is no ``.qm`` file to compile, commit
  or forget to ship.  Only finished translations are used; anything else
  falls back to the English source.
* **Which language** (:func:`choose_language`): the variable
  ``INSTALL_OS_IN_USB_LANGUAGE`` wins when it names one that is available.
  Otherwise the machine's own interface language decides
  (:func:`system_languages`), with English for languages that have no
  catalog.
* **Numbers** follow the language too: :func:`format_decimal` takes the
  decimal separator from the catalog, so Italian writes ``15,9 GB``.

Nothing here imports Qt or starts a program.
"""

from __future__ import annotations

import contextlib
import os
import platform
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import resources
from xml.etree import ElementTree

# The language the messages are written in, in the code.
SOURCE_LANGUAGE = "en"
# The catalog every build must carry; the self-test and the tests check it.
DEFAULT_LANGUAGE = "it"
# Every message is in English with its Italian translation (v0.5, #18), so the
# machine's language decides.  False would put everybody in DEFAULT_LANGUAGE.
FOLLOW_SYSTEM_LANGUAGE = True
# Set it to "en" or "it" to choose the language whatever the machine says.
LANGUAGE_VARIABLE = "INSTALL_OS_IN_USB_LANGUAGE"

TRANSLATIONS = "translations"
_SKIPPED_TYPES = frozenset({"unfinished", "obsolete", "vanished"})

# (context, English source) -> translation
Catalog = dict[tuple[str, str], str]


@dataclass
class _Active:
    """The catalog :func:`install` loaded, and its language."""

    catalog: Catalog = field(default_factory=dict)
    language: str = SOURCE_LANGUAGE


_active = _Active()


def translate(context: str, text: str) -> str:
    """``text`` in the interface language, or as written when not translated."""
    return _active.catalog.get((context, text), text)


def current_language() -> str:
    """The language :func:`install` chose; English before it runs."""
    return _active.language


# ----------------------------------------------------------------------
# Catalogs
# ----------------------------------------------------------------------
def parse_ts(data: bytes) -> Catalog:
    """The finished translations in a Qt Linguist ``.ts`` file.

    Unfinished, obsolete and vanished entries are left out, and so are empty
    ones and plural forms (``numerus="yes"``), which this program does not
    use: the English source is better than an empty or wrong message.
    """
    catalog: Catalog = {}
    root = ElementTree.fromstring(data)
    for context in root.iter("context"):
        name = context.findtext("name") or ""
        for message in context.iter("message"):
            source = message.findtext("source")
            translation = message.find("translation")
            if (
                source is None
                or translation is None
                or message.get("numerus") == "yes"
                or translation.get("type") in _SKIPPED_TYPES
                or not translation.text
            ):
                continue
            catalog[(name, source)] = translation.text
    return catalog


def _translations():
    return resources.files("install_os_in_usb.resources").joinpath(TRANSLATIONS)


def available_languages() -> tuple[str, ...]:
    """English, and every language a catalog ships for, sorted."""
    folder = _translations()
    if not folder.is_dir():
        return (SOURCE_LANGUAGE,)
    shipped = {
        entry.name.removesuffix(".ts") for entry in folder.iterdir() if entry.name.endswith(".ts")
    }
    return tuple(sorted(shipped | {SOURCE_LANGUAGE}))


def load_catalog(language: str) -> Catalog:
    """The catalog shipped for ``language``; English needs none."""
    if language == SOURCE_LANGUAGE:
        return {}
    return parse_ts(_translations().joinpath(f"{language}.ts").read_bytes())


# ----------------------------------------------------------------------
# Choosing the language
# ----------------------------------------------------------------------
def language_of(name: str) -> str:
    """The language part of a locale or tag: ``it_IT.UTF-8``, ``it-IT``, ``IT`` -> ``it``.

    ``C``, ``POSIX`` and anything that does not start with letters give ``""``.
    """
    head = name.strip().replace("-", "_").partition("_")[0].partition(".")[0]
    head = head.partition("@")[0].lower()
    if not head.isalpha() or not head.isascii() or head in {"c", "posix"}:
        return ""
    return head


# Where a POSIX system keeps the interface language, strongest first: the
# order in which gettext reads them for messages.
_POSIX_MESSAGE_VARIABLES = ("LC_ALL", "LC_MESSAGES", "LANG")


def posix_languages(environ: Mapping[str, str]) -> tuple[str, ...]:
    """The interface languages a Linux desktop asks for, preferred first.

    As gettext reads them: the locale for messages is the first of
    ``LC_ALL``, ``LC_MESSAGES`` and ``LANG`` that is set; when it is a real
    language (not ``C`` or ``POSIX``), ``LANGUAGE`` may list preferences
    before it, separated by colons (``LANGUAGE=fr:it``).
    """
    locale = next(
        (environ[name] for name in _POSIX_MESSAGE_VARIABLES if environ.get(name, "").strip()),
        "",
    )
    if not language_of(locale):
        return ()
    preferred = [part for part in environ.get("LANGUAGE", "").split(":") if part.strip()]
    return (*preferred, locale)


def _windows_ui_language() -> str:
    """The display language of Windows for this user (``it-IT``), or ``""``.

    The display language, not the regional format: English Windows with
    Italian dates and currency should still get English.
    """
    import ctypes

    with contextlib.suppress(AttributeError, OSError):
        kernel32 = ctypes.windll.kernel32
        language_id = kernel32.GetUserDefaultUILanguage()
        buffer = ctypes.create_unicode_buffer(85)  # LOCALE_NAME_MAX_LENGTH
        if kernel32.LCIDToLocaleName(language_id, buffer, len(buffer), 0):
            return buffer.value
    return ""


def system_languages(
    environ: Mapping[str, str] | None = None, system: str | None = None
) -> tuple[str, ...]:
    """The machine's interface languages, preferred first; empty when unknown."""
    system = platform.system() if system is None else system
    if system == "Windows":
        language = _windows_ui_language()
        return (language,) if language else ()
    return posix_languages(os.environ if environ is None else environ)


def choose_language(
    environ: Mapping[str, str],
    system_locales: str | Sequence[str],
    available: Collection[str],
    follow_system: bool = FOLLOW_SYSTEM_LANGUAGE,
) -> str:
    """The language to show: asked for, else the machine's, else English.

    A request for a language that ships no catalog is ignored rather than
    obeyed half-way.  ``system_locales`` are the machine's languages,
    preferred first; the first one with a catalog wins.  With
    ``follow_system`` off everybody gets :data:`DEFAULT_LANGUAGE`.
    """
    requested = language_of(environ.get(LANGUAGE_VARIABLE, ""))
    if requested in available:
        return requested
    if not follow_system:
        return DEFAULT_LANGUAGE if DEFAULT_LANGUAGE in available else SOURCE_LANGUAGE
    if isinstance(system_locales, str):
        system_locales = (system_locales,)
    for locale in system_locales:
        language = language_of(locale)
        if language == SOURCE_LANGUAGE or language in available:
            return language
    return SOURCE_LANGUAGE


def install(language: str | None = None) -> str:
    """Load the catalog every later :func:`translate` uses, and return its language.

    With no argument the language is chosen as :func:`choose_language`
    describes.  Called once at start-up, before any window or backend
    exists; replacing the catalog while messages are being shown is not
    supported.
    """
    available = available_languages()
    if language is None:
        machine = system_languages() if FOLLOW_SYSTEM_LANGUAGE else ()
        language = choose_language(os.environ, machine, available)
    if language not in available:
        raise ValueError(f"no catalog for language {language!r}")
    _active.catalog = load_catalog(language)
    _active.language = language
    return language


# ----------------------------------------------------------------------
# Numbers
# ----------------------------------------------------------------------
def format_decimal(value: float, decimals: int = 1) -> str:
    """``15.9`` as the interface language writes it: ``15.9`` or ``15,9``.

    The decimal separator is a message of its own (context ``numbers``), so
    a translator sets it in the catalog like any other text.
    """
    text = f"{value:.{decimals}f}"
    # Translators: the decimal separator of your language, "." or ",".
    separator = translate("numbers", ".")
    return text.replace(".", separator) if separator != "." else text
