from install_os_in_usb.backends import vm


def test_build_command_contains_iso_and_disk():
    cmd = vm.build_command("/tmp/test.iso", "/dev/sdz")
    assert "-cdrom" in cmd and "/tmp/test.iso" in cmd
    assert any("/dev/sdz" in part for part in cmd)
