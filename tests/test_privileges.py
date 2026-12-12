"""Tests for privilege elevation."""

from __future__ import annotations

import pytest

from install_os_in_usb.core import privileges


@pytest.fixture
def unprivileged(monkeypatch):
    monkeypatch.setattr(privileges, "is_elevated", lambda: False)


def test_elevate_command_rejects_an_empty_command():
    with pytest.raises(ValueError):
        privileges.elevate_command([])


def test_elevate_command_is_a_no_op_when_already_root(monkeypatch):
    monkeypatch.setattr(privileges, "is_elevated", lambda: True)
    assert privileges.elevate_command(["qemu", "-m", "2048"]) == ["qemu", "-m", "2048"]


def test_elevate_command_does_not_mutate_the_input(monkeypatch):
    monkeypatch.setattr(privileges, "is_elevated", lambda: True)
    command = ["qemu"]
    privileges.elevate_command(command).append("extra")
    assert command == ["qemu"]


def test_pkexec_reinjects_the_display_variables(unprivileged, monkeypatch):
    monkeypatch.setattr(privileges, "elevation_tool", lambda: "pkexec")
    env = {"DISPLAY": ":0", "XAUTHORITY": "/tmp/xauth", "IRRELEVANT": "x"}
    result = privileges.elevate_command(["qemu"], env=env)
    assert result[:2] == ["pkexec", "env"]
    assert "DISPLAY=:0" in result
    assert "XAUTHORITY=/tmp/xauth" in result
    assert "IRRELEVANT=x" not in result
    assert result[-1] == "qemu"


def test_pkexec_without_a_display_skips_the_env_wrapper(unprivileged, monkeypatch):
    monkeypatch.setattr(privileges, "elevation_tool", lambda: "pkexec")
    assert privileges.elevate_command(["qemu"], env={}) == ["pkexec", "qemu"]


def test_wayland_sessions_keep_their_socket(unprivileged, monkeypatch):
    monkeypatch.setattr(privileges, "elevation_tool", lambda: "pkexec")
    env = {"WAYLAND_DISPLAY": "wayland-0", "XDG_RUNTIME_DIR": "/run/user/1000"}
    result = privileges.elevate_command(["qemu"], env=env)
    assert "WAYLAND_DISPLAY=wayland-0" in result
    assert "XDG_RUNTIME_DIR=/run/user/1000" in result


def test_sudo_keeps_the_environment(unprivileged, monkeypatch):
    monkeypatch.setattr(privileges, "elevation_tool", lambda: "sudo")
    assert privileges.elevate_command(["qemu"]) == ["sudo", "-E", "qemu"]


def test_windows_runs_the_command_unchanged(unprivileged, monkeypatch):
    monkeypatch.setattr(privileges, "elevation_tool", lambda: "uac")
    assert privileges.elevate_command(["qemu.exe"]) == ["qemu.exe"]


def test_no_helper_runs_the_command_unchanged(unprivileged, monkeypatch):
    monkeypatch.setattr(privileges, "elevation_tool", lambda: None)
    assert privileges.elevate_command(["qemu"]) == ["qemu"]


def test_privilege_hint_is_empty_when_already_elevated(monkeypatch):
    monkeypatch.setattr(privileges, "is_elevated", lambda: True)
    assert privileges.privilege_hint() == ""


def test_privilege_hint_explains_a_missing_helper(unprivileged, monkeypatch):
    fake_platform = type("P", (), {"system": staticmethod(lambda: "Linux")})
    monkeypatch.setattr(privileges, "platform", fake_platform)
    monkeypatch.setattr(privileges, "elevation_tool", lambda: None)
    assert "pkexec" in privileges.privilege_hint()


def test_elevation_tool_returns_a_known_value():
    assert privileges.elevation_tool() in {"pkexec", "sudo", "uac", None}
