"""Tests for the QEMU backend."""

from __future__ import annotations

import subprocess

import pytest

from install_os_in_usb.backends import vm
from install_os_in_usb.backends.base import BackendError, InstallMode, InstallRequest


def make_request(iso: str, **kwargs) -> InstallRequest:
    options = {"disk_device": "/dev/sdz", "mode": InstallMode.VM}
    options.update(kwargs)
    return InstallRequest(iso_path=iso, **options)


# ----------------------------------------------------------------------
# Command line
# ----------------------------------------------------------------------
def test_build_command_contains_iso_and_disk(fake_iso):
    cmd = vm.build_command(make_request(fake_iso))
    joined = " ".join(cmd)
    assert fake_iso in joined
    assert "/dev/sdz" in joined


def test_build_command_uses_sata_not_virtio_for_the_target(fake_iso):
    # The Windows installer ships no virtio drivers.
    cmd = " ".join(vm.build_command(make_request(fake_iso)))
    assert "ide-hd,drive=usbtarget" in cmd
    assert "ich9-ahci" in cmd
    assert "if=virtio" not in cmd


def test_build_command_boots_the_iso_only_once(fake_iso):
    # Windows setup reboots mid-installation; it must continue from the drive.
    cmd = vm.build_command(make_request(fake_iso))
    assert "once=d,menu=on" in cmd


def test_build_command_disables_write_cache(fake_iso):
    cmd = " ".join(vm.build_command(make_request(fake_iso)))
    assert "cache=none" in cmd


def test_build_command_honours_memory_and_cpus(fake_iso):
    cmd = vm.build_command(make_request(fake_iso, memory_mb=8192, cpus=4))
    assert cmd[cmd.index("-m") + 1] == "8192"
    assert cmd[cmd.index("-smp") + 1] == "4"


def test_build_command_adds_firmware_when_available(fake_iso, tmp_path):
    code = tmp_path / "OVMF_CODE.fd"
    code.write_bytes(b"\x00")
    varsfile = tmp_path / "OVMF_VARS.fd"
    varsfile.write_bytes(b"\x00")
    cmd = " ".join(vm.build_command(make_request(fake_iso), str(code), str(varsfile)))
    assert f"if=pflash,format=raw,readonly=on,file={code}" in cmd
    assert f"if=pflash,format=raw,file={varsfile}" in cmd


def test_build_command_without_firmware_has_no_pflash(fake_iso):
    cmd = " ".join(vm.build_command(make_request(fake_iso)))
    assert "pflash" not in cmd


# ----------------------------------------------------------------------
# Firmware discovery
# ----------------------------------------------------------------------
def test_find_ovmf_picks_the_first_complete_pair(tmp_path):
    code = tmp_path / "OVMF_CODE.fd"
    code.write_bytes(b"\x00")
    variables = tmp_path / "OVMF_VARS.fd"
    variables.write_bytes(b"\x00")
    found_code, found_vars = vm.find_ovmf(
        pairs=(
            (str(tmp_path / "missing.fd"), str(tmp_path / "missing_vars.fd")),
            (str(code), str(variables)),
        )
    )
    assert (found_code, found_vars) == (str(code), str(variables))


def test_find_ovmf_refuses_half_a_pair(tmp_path):
    # A code image paired with a variable store of a different size gives a
    # machine that will not boot, so an incomplete pair must be skipped.
    code = tmp_path / "OVMF_CODE_4M.fd"
    code.write_bytes(b"\x00")
    assert vm.find_ovmf(pairs=((str(code), str(tmp_path / "absent_VARS.fd")),)) == (None, None)


def test_find_ovmf_skips_an_incomplete_pair_for_a_complete_one(tmp_path):
    orphan_code = tmp_path / "orphan_CODE.fd"
    orphan_code.write_bytes(b"\x00")
    code = tmp_path / "good_CODE.fd"
    code.write_bytes(b"\x00")
    variables = tmp_path / "good_VARS.fd"
    variables.write_bytes(b"\x00")
    found = vm.find_ovmf(
        pairs=(
            (str(orphan_code), str(tmp_path / "nope.fd")),
            (str(code), str(variables)),
        )
    )
    assert found == (str(code), str(variables))


def test_find_ovmf_resolves_firmware_shipped_with_qemu(tmp_path):
    # The Windows build keeps share/ next to the binary.
    share = tmp_path / "share"
    share.mkdir()
    (share / "code.fd").write_bytes(b"\x00")
    (share / "vars.fd").write_bytes(b"\x00")
    qemu = tmp_path / "qemu-system-x86_64.exe"
    qemu.write_bytes(b"\x00")
    code, variables = vm.find_ovmf(
        pairs=(("share/code.fd", "share/vars.fd"),), qemu=str(qemu)
    )
    assert code == str(share / "code.fd")
    assert variables == str(share / "vars.fd")


def test_find_ovmf_ignores_relative_pairs_without_qemu(tmp_path):
    assert vm.find_ovmf(pairs=(("share/code.fd", "share/vars.fd"),)) == (None, None)


def test_the_shipped_firmware_pairs_are_consistent():
    # Every pair must name a code image and a variable store, never two of one.
    for code, variables in vm.FIRMWARE_PAIRS:
        assert code != variables
        assert "VARS" in variables.upper() or "vars" in variables


def test_prepare_vars_copy_is_writable_and_separate(tmp_path):
    template = tmp_path / "OVMF_VARS.fd"
    template.write_bytes(b"template")
    target_dir = tmp_path / "run"
    target_dir.mkdir()
    copy = vm.prepare_vars_copy(str(template), str(target_dir))
    assert copy != str(template)
    with open(copy, "r+b") as handle:  # must not raise
        handle.write(b"x")
    assert template.read_bytes() == b"template"


def test_accelerator_is_a_known_value():
    assert vm.accelerator() in {"kvm,tcg", "whpx,tcg", "tcg"}


def test_check_requirements_reports_every_dependency():
    names = {r.name for r in vm.check_requirements()}
    assert "QEMU" in names
    assert "Firmware UEFI (OVMF)" in names


def test_missing_requirements_is_a_subset_of_requirements():
    assert set(vm.missing_requirements()).issubset(set(vm.check_requirements()))


# ----------------------------------------------------------------------
# Validation
# ----------------------------------------------------------------------
def test_validate_request_rejects_a_missing_iso(tmp_path):
    request = make_request(str(tmp_path / "nope.iso"))
    with pytest.raises(BackendError, match="non trovato"):
        vm.validate_request(request)


def test_validate_request_rejects_an_empty_disk(fake_iso):
    with pytest.raises(BackendError, match="disco"):
        vm.validate_request(make_request(fake_iso, disk_device=""))


@pytest.mark.parametrize("memory", [0, 512, vm.MAX_MEMORY_MB + 1])
def test_validate_request_rejects_impossible_memory(fake_iso, memory):
    with pytest.raises(BackendError, match="Memoria"):
        vm.validate_request(make_request(fake_iso, memory_mb=memory))


@pytest.mark.parametrize("cpus", [0, -1, vm.MAX_CPUS + 1])
def test_validate_request_rejects_impossible_cpu_counts(fake_iso, cpus):
    with pytest.raises(BackendError, match="CPU"):
        vm.validate_request(make_request(fake_iso, cpus=cpus))


def test_validate_request_accepts_a_sane_request(fake_iso):
    vm.validate_request(make_request(fake_iso))  # must not raise


# ----------------------------------------------------------------------
# Running and cancelling
# ----------------------------------------------------------------------
class FakeProcess:
    """A stand-in for a QEMU process, with no process involved."""

    def __init__(self, lines: list[str] | None = None, returncode: int = 0) -> None:
        self.stdout = iter(lines or [])
        self._returncode = returncode
        self.terminated = False
        self.killed = False

    def poll(self):
        return None if not self.terminated else self._returncode

    def wait(self, timeout=None):
        return self._returncode

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True


@pytest.fixture
def patched_vm(monkeypatch, tmp_path):
    """A backend whose external dependencies are all faked."""
    code = tmp_path / "OVMF_CODE.fd"
    code.write_bytes(b"\x00")
    varsfile = tmp_path / "OVMF_VARS.fd"
    varsfile.write_bytes(b"\x00")
    monkeypatch.setattr(vm, "qemu_binary", lambda: "/usr/bin/qemu-system-x86_64")
    monkeypatch.setattr(vm, "find_ovmf", lambda *a, **k: (str(code), str(varsfile)))
    monkeypatch.setattr(vm.unmount, "restore_disk", lambda device: [])
    monkeypatch.setattr(vm, "accelerator", lambda: "kvm,tcg")
    monkeypatch.setattr(vm.unmount, "release_disk", lambda device: [f"{device} liberato."])
    monkeypatch.setattr(vm.privileges, "elevate_command", lambda cmd, env=None: list(cmd))
    return vm.VmBackend()


def test_run_reports_progress_and_succeeds(patched_vm, monkeypatch, fake_iso):
    monkeypatch.setattr(
        subprocess, "Popen", lambda *a, **k: FakeProcess(["avvio\n", "pronto\n"])
    )
    events: list[tuple[int | None, str]] = []
    code = patched_vm.run(make_request(fake_iso), lambda p, m: events.append((p, m)))
    assert code == 0
    percentages = [p for p, _ in events if p is not None]
    assert percentages == sorted(percentages)
    assert percentages[-1] == 100
    assert any("QEMU: avvio" in m for _, m in events)


def test_run_raises_when_qemu_is_missing(patched_vm, monkeypatch, fake_iso):
    monkeypatch.setattr(vm, "qemu_binary", lambda: None)
    with pytest.raises(BackendError, match="QEMU non è installato"):
        patched_vm.run(make_request(fake_iso), lambda p, m: None)


def test_run_raises_when_firmware_is_missing(patched_vm, monkeypatch, fake_iso):
    monkeypatch.setattr(vm, "find_ovmf", lambda *a, **k: (None, None))
    with pytest.raises(BackendError, match="OVMF"):
        patched_vm.run(make_request(fake_iso), lambda p, m: None)


def test_run_reports_a_non_zero_exit_code(patched_vm, monkeypatch, fake_iso):
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess([], returncode=3))
    with pytest.raises(BackendError, match="codice 3"):
        patched_vm.run(make_request(fake_iso), lambda p, m: None)


def test_run_wraps_a_failing_launch(patched_vm, monkeypatch, fake_iso):
    def boom(*args, **kwargs):
        raise OSError("permesso negato")

    monkeypatch.setattr(subprocess, "Popen", boom)
    with pytest.raises(BackendError, match="Impossibile avviare QEMU"):
        patched_vm.run(make_request(fake_iso), lambda p, m: None)


def test_cancel_before_start_is_harmless(patched_vm):
    patched_vm.cancel()
    assert patched_vm.cancelled


def test_cancel_stops_the_process(patched_vm):
    process = FakeProcess()
    patched_vm._process = process
    patched_vm.cancel()
    assert process.terminated
    assert patched_vm.cancelled


def test_cancel_kills_a_process_that_ignores_terminate(patched_vm):
    class Stubborn(FakeProcess):
        def wait(self, timeout=None):
            if timeout is not None:
                raise subprocess.TimeoutExpired(cmd="qemu", timeout=timeout)
            return 0

    process = Stubborn()
    patched_vm._process = process
    patched_vm.cancel()
    assert process.killed


def test_cancelled_run_does_not_raise(patched_vm, fake_iso):
    patched_vm.cancel()
    code = patched_vm.run(make_request(fake_iso), lambda p, m: None)
    assert code == 0


def test_run_cleans_up_its_temporary_directory(patched_vm, monkeypatch, fake_iso):
    import os

    created: list[str] = []
    real_mkdtemp = vm.tempfile.mkdtemp

    def record(*args, **kwargs):
        path = real_mkdtemp(*args, **kwargs)
        created.append(path)
        return path

    monkeypatch.setattr(vm.tempfile, "mkdtemp", record)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess())
    patched_vm.run(make_request(fake_iso), lambda p, m: None)
    assert created
    assert not any(os.path.isdir(path) for path in created)


def test_run_puts_a_windows_disk_back_online(patched_vm, monkeypatch, fake_iso):
    restored: list[str] = []
    monkeypatch.setattr(
        vm.unmount,
        "restore_disk",
        lambda device: restored.append(device) or [f"Disco {device} rimesso online."],
    )
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess())
    messages: list[str] = []
    patched_vm.run(make_request(fake_iso), lambda p, m: messages.append(m))
    assert restored == ["/dev/sdz"]
    assert any("rimesso online" in m for m in messages)


def test_the_disk_is_restored_even_when_qemu_fails(patched_vm, monkeypatch, fake_iso):
    restored: list[str] = []
    monkeypatch.setattr(vm.unmount, "restore_disk", lambda device: restored.append(device) or [])
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess([], returncode=3))
    with pytest.raises(BackendError):
        patched_vm.run(make_request(fake_iso), lambda p, m: None)
    assert restored == ["/dev/sdz"]
