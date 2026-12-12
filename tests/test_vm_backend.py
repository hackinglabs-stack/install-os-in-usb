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
def test_find_ovmf_picks_the_first_existing_file(tmp_path):
    present = tmp_path / "OVMF_CODE.fd"
    present.write_bytes(b"\x00")
    code, varsfile = vm.find_ovmf(
        code_candidates=(str(tmp_path / "missing.fd"), str(present)),
        vars_candidates=(str(tmp_path / "missing_vars.fd"),),
    )
    assert code == str(present)
    assert varsfile is None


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
