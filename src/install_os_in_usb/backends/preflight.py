"""Checks the window runs before anything is written, on request.

"Check before writing" answers four questions with what the program can
learn without touching the drive: are the method's tools there, is the image
readable and of the expected kind, can this computer run the method on this
drive, and does the system fit.  Every check only reads: the image file, the
drive list the window already has and the host's tools.

The checks repeat, in a form the user can read in one place, what the
backends check again before they write.  They never replace those checks:
:meth:`MainWindow.build_request` and the backends still run their own, and a
drive is still confirmed twice before it is erased.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum

from install_os_in_usb.backends import image_writer, registry
from install_os_in_usb.backends.base import BackendError, InstallMode
from install_os_in_usb.core import disks
from install_os_in_usb.core.i18n import format_decimal, translate

# ISO 9660 (ECMA-119): the first volume descriptor starts at sector 16 of
# 2048 bytes; its bytes 1-5 are the standard identifier.  Windows ISOs (UDF)
# carry an ISO 9660 bridge with the same descriptor.
_ISO_DESCRIPTOR_OFFSET = 16 * 2048
_ISO_IDENTIFIER = b"CD001"


class Topic(Enum):
    """What a check is about, in the order the window lists them."""

    REQUIREMENTS = "requirements"
    IMAGE = "image"
    COMPATIBILITY = "compatibility"
    SPACE = "space"


class Status(Enum):
    """``PROBLEM`` blocks the installation; ``WARNING`` asks the user to look."""

    OK = "ok"
    WARNING = "warning"
    PROBLEM = "problem"


@dataclass(frozen=True)
class Check:
    topic: Topic
    status: Status
    detail: str


def topic_name(topic: Topic) -> str:
    return {
        Topic.REQUIREMENTS: translate("preflight", "Requirements"),
        Topic.IMAGE: translate("preflight", "Image"),
        Topic.COMPATIBILITY: translate("preflight", "Compatibility"),
        Topic.SPACE: translate("preflight", "Space"),
    }[topic]


def status_name(status: Status) -> str:
    return {
        Status.OK: translate("preflight", "ready"),
        Status.WARNING: translate("preflight", "check this"),
        Status.PROBLEM: translate("preflight", "blocked"),
    }[status]


def run(path: str, disk: disks.Disk | None, mode: InstallMode) -> list[Check]:
    """One check per :class:`Topic`, in order.  Nothing is written."""
    return [
        check_requirements(mode),
        check_image(path, mode),
        check_compatibility(path, disk, mode),
        check_space(path, disk, mode),
    ]


def blocked(checks: list[Check]) -> bool:
    return any(c.status is Status.PROBLEM for c in checks)


def check_requirements(mode: InstallMode) -> Check:
    if not registry.is_available(mode):
        return Check(
            Topic.REQUIREMENTS,
            Status.PROBLEM,
            translate("preflight", "This method is not available yet."),
        )
    found = registry.check_requirements(mode)
    missing = [r.name for r in found if not r.found and not r.optional]
    if missing:
        return Check(
            Topic.REQUIREMENTS,
            Status.PROBLEM,
            translate("preflight", "Missing: {names}.").format(names=", ".join(missing)),
        )
    optional = [r.name for r in found if not r.found and r.optional]
    if optional:
        return Check(
            Topic.REQUIREMENTS,
            Status.WARNING,
            translate(
                "preflight", "Everything needed was found. Optional, not found: {names}."
            ).format(names=", ".join(optional)),
        )
    return Check(
        Topic.REQUIREMENTS,
        Status.OK,
        translate("preflight", "Everything this method needs was found."),
    )


def _looks_like_iso(path: str) -> bool:
    with open(path, "rb") as handle:
        handle.seek(_ISO_DESCRIPTOR_OFFSET)
        return handle.read(6)[1:6] == _ISO_IDENTIFIER


def _no_file(path: str) -> Check | None:
    if not path:
        return Check(Topic.IMAGE, Status.PROBLEM, translate("preflight", "No image chosen."))
    if not os.path.isfile(path):
        return Check(Topic.IMAGE, Status.PROBLEM, translate("preflight", "File not found."))
    return None


def check_image(path: str, mode: InstallMode) -> Check:
    missing = _no_file(path)
    if missing:
        return missing
    try:
        size = os.path.getsize(path)
        if size == 0:
            return Check(Topic.IMAGE, Status.PROBLEM, translate("preflight", "The file is empty."))
        if mode is InstallMode.IMAGE:
            return _check_disk_image(path)
        iso = _looks_like_iso(path)
    except OSError as exc:
        return Check(
            Topic.IMAGE,
            Status.PROBLEM,
            translate("preflight", "The file cannot be read: {error}").format(
                error=exc.strerror or exc
            ),
        )
    gb = format_decimal(size / disks.GB, 2)
    if not iso:
        return Check(
            Topic.IMAGE,
            Status.WARNING,
            translate(
                "preflight", "{size} GB, but the file does not look like an ISO image."
            ).format(size=gb),
        )
    return Check(
        Topic.IMAGE, Status.OK, translate("preflight", "ISO image, {size} GB.").format(size=gb)
    )


def _check_disk_image(path: str) -> Check:
    try:
        size = image_writer.image_size(path)
    except BackendError as exc:
        return Check(Topic.IMAGE, Status.PROBLEM, str(exc))
    if size is None:
        return Check(
            Topic.IMAGE,
            Status.WARNING,
            translate(
                "preflight",
                "Compressed disk image: its unpacked size is only known while writing.",
            ),
        )
    return Check(
        Topic.IMAGE,
        Status.OK,
        translate("preflight", "Disk image, {size} GB unpacked.").format(
            size=format_decimal(size / disks.GB, 2)
        ),
    )


def check_compatibility(path: str, disk: disks.Disk | None, mode: InstallMode) -> Check:
    problem = registry.host_problem(mode)
    if problem:
        return Check(Topic.COMPATIBILITY, Status.PROBLEM, problem)
    if disk is not None and path and os.path.isfile(path):
        try:
            disks.check_not_source(path, disk)
        except BackendError as exc:
            return Check(Topic.COMPATIBILITY, Status.PROBLEM, str(exc))
    if path and mode is not InstallMode.IMAGE and image_writer.is_image_name(path):
        return Check(
            Topic.COMPATIBILITY,
            Status.WARNING,
            translate(
                "preflight",
                'This looks like a disk image: the method for it is "Disk image as it is".',
            ),
        )
    if path and mode is InstallMode.IMAGE and path.lower().endswith(".iso"):
        return Check(
            Topic.COMPATIBILITY,
            Status.WARNING,
            translate(
                "preflight",
                "An ISO is written as it is with this method: nothing is installed.",
            ),
        )
    return Check(
        Topic.COMPATIBILITY,
        Status.OK,
        translate("preflight", "This computer can run the chosen method."),
    )


def check_space(path: str, disk: disks.Disk | None, mode: InstallMode) -> Check:
    if disk is None:
        return Check(
            Topic.SPACE, Status.PROBLEM, translate("preflight", "No target drive selected.")
        )
    capacity = disk.identity().size_bytes
    if not path or not os.path.isfile(path):
        return Check(
            Topic.SPACE,
            Status.PROBLEM,
            translate("preflight", "Choose an image to estimate space."),
        )
    image = mode is InstallMode.IMAGE
    try:
        if image:
            needed = image_writer.image_size(path)
            image_writer.check_fits(path, disk)
        else:
            iso_size = os.path.getsize(path)
            needed = disks.required_label_gb(iso_size, mode)
            disks.check_capacity(iso_size, disk, mode)
    except BackendError as exc:
        return Check(Topic.SPACE, Status.PROBLEM, str(exc))
    except OSError as exc:
        return Check(Topic.SPACE, Status.PROBLEM, str(exc.strerror or exc))
    if capacity <= 0 or needed is None:
        return Check(
            Topic.SPACE,
            Status.WARNING,
            translate("preflight", "The space required cannot be compared before writing."),
        )
    return Check(Topic.SPACE, Status.OK, _fits(image, needed, capacity))


def _fits(image: bool, needed: int, capacity: int) -> str:
    size = disks.format_gb(capacity)
    if image:
        text = translate("preflight", "The image takes {needed} GB, the drive has {size} GB.")
        return text.format(needed=format_decimal(needed / disks.GB, 2), size=size)
    text = translate("preflight", "Needs at least {needed} GB, the drive has {size} GB.")
    return text.format(needed=needed, size=size)
