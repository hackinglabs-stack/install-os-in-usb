"""The activation prototype of experiments/portable-recovery, on plain files.

No volume, VM or root: the images are small files in a temporary folder, and
each stopped activation runs in its own process, as a crash would end it.
The QEMU and exFAT cases are in experiments/portable-recovery/run.sh.
Linux only, like the prototype: it syncs directories, which Windows cannot
open that way.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "linux", reason="The prototype syncs directories (Linux only)"
)

SCRIPT = Path(__file__).resolve().parents[1] / "experiments" / "portable-recovery" / "activate.py"
spec = importlib.util.spec_from_file_location("portable_recovery_activate", SCRIPT)
assert spec and spec.loader
activate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(activate)


@pytest.fixture
def images(tmp_path: Path) -> Path:
    folder = tmp_path / "images à"
    folder.mkdir()
    for name, content in (
        ("system.vtoy", b"A"),
        ("system-previous.vtoy", b"P"),
        (".pending-b.raw", b"B"),
    ):
        (folder / name).write_bytes(content)
    return folder


def files(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(folder.iterdir())}


def run(folder: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "activate", str(folder), ".pending-b.raw", *extra],
        capture_output=True,
        text=True,
        check=False,
    )


BEFORE_RECOVERY = {
    1: ("active", {".pending-b.raw": b"B", ".retired-previous.raw": b"P", "system.vtoy": b"A"}),
    2: (
        "previous-needs-choice",
        {".pending-b.raw": b"B", ".retired-previous.raw": b"P", "system-previous.vtoy": b"A"},
    ),
    3: (
        "active",
        {".retired-previous.raw": b"P", "system-previous.vtoy": b"A", "system.vtoy": b"B"},
    ),
    4: ("active", {"system-previous.vtoy": b"A", "system.vtoy": b"B"}),
}
ROLLED_BACK = {".pending-b.raw": b"B", "system-previous.vtoy": b"P", "system.vtoy": b"A"}
SWITCHED = {"system-previous.vtoy": b"A", "system.vtoy": b"B"}


@pytest.mark.parametrize("step", [1, 2, 3, 4])
def test_each_stop_is_readable_and_recovers_without_losing_a_copy(images, step):
    result = run(images, "--stop-after", str(step))
    assert result.returncode == 137 and f"after step {step}" in result.stdout
    choice, state = BEFORE_RECOVERY[step]
    assert files(images) == state
    assert activate.choose(images) == choice
    activate.recover(images)
    assert files(images) == (ROLLED_BACK if step <= 2 else SWITCHED)
    assert activate.choose(images) == "active"
    # A second recovery changes nothing.
    assert activate.recover(images) == "nothing to do"


def test_a_full_activation_switches_and_keeps_the_last_copy_as_previous(images):
    result = run(images)
    assert result.returncode == 0 and "ACTIVATED" in result.stdout
    assert files(images) == SWITCHED


def test_a_candidate_never_starts(images):
    (images / "system.vtoy").unlink()
    (images / "system-previous.vtoy").unlink()
    assert activate.choose(images) == "none"
    assert activate.recover(images) == "nothing to start"
    assert files(images) == {".pending-b.raw": b"B"}


def test_activation_refuses_what_it_must_not_touch(images):
    with pytest.raises(ValueError):
        activate.activate(images, "system-previous.vtoy", None, True)
    (images / ".retired-previous.raw").write_bytes(b"P0")
    with pytest.raises(FileExistsError):
        activate.activate(images, ".pending-b.raw", None, True)
    assert (images / ".pending-b.raw").read_bytes() == b"B"


def test_a_rename_never_replaces_an_existing_file(images):
    with pytest.raises(FileExistsError):
        activate._rename(images, ".pending-b.raw", "system.vtoy")
    assert (images / "system.vtoy").read_bytes() == b"A"
