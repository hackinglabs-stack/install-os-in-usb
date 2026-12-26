#!/bin/bash
# Experiment for #78: does a GRUB selector on the ESP find the active image on an
# exFAT volume, through GRUB's loopback, and refuse what it should refuse?
#
# Builds throwaway disk images in a temporary folder and boots them in QEMU with
# OVMF (no KVM needed, slow under TCG). The images hold MARKERS, not systems:
# this checks the selector's choices, not that Debian boots from a file on exFAT.
#
# Needs root only for a loop device and an exFAT FUSE mount of an image FILE.
# It never opens a physical disk. Debian/Ubuntu packages: qemu-system-x86 ovmf
# grub-efi-amd64-bin mtools exfatprogs exfat-fuse fdisk python3.
#
# Usage: sudo ./run.sh            (prints PASS/FAIL per case, exit 1 on a FAIL)
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
OVMF_CODE=${OVMF_CODE:-/usr/share/OVMF/OVMF_CODE_4M.fd}
OVMF_VARS=${OVMF_VARS:-/usr/share/OVMF/OVMF_VARS_4M.fd}
WAIT=${WAIT:-150}  # seconds; the "absent" case must still be waiting when it ends
work=$(mktemp -d)
loop=""
cleanup() {
    fusermount -u "$work/mnt" 2>/dev/null || true
    [ -n "$loop" ] && losetup -d "$loop" 2>/dev/null || true
    rm -rf "$work"
}
trap cleanup EXIT

# The prefix names a folder but no device, so GRUB takes the device it was
# started from: $root then names that partition, which the selector needs.
grub-mkimage -O x86_64-efi -p /EFI/BOOT -o "$work/BOOTX64.EFI" \
    part_gpt exfat fat loopback regexp serial halt cat test echo normal configfile

payload() {  # payload <file> <marker>: an 8 MiB GPT image whose FAT partition holds marker.txt
    truncate -s 8M "$1"
    printf 'label: gpt\nstart=2048, type=U\n' | sfdisk -q "$1"
    mformat -i "$1"@@1M ::
    echo "$2" > "$work/m.txt"
    mcopy -i "$1"@@1M "$work/m.txt" ::/marker.txt
}

volume() {  # volume <file> <case>: a 64 MiB exFAT volume holding the case's images
    truncate -s 64M "$1"
    mkfs.exfat -L PORTABLE "$1" >/dev/null
    mkdir -p "$work/mnt"
    loop=$(losetup -f --show "$1")
    mount.exfat-fuse "$loop" "$work/mnt" >/dev/null
    local images="$work/mnt/images"
    mkdir -p "$work/mnt/.install-os-in-usb" "$images"
    echo experiment > "$work/mnt/.install-os-in-usb/volume.id"
    case $2 in
        present|decoy)
            payload "$images/system.vtoy" ACTIVE-MARKER
            payload "$images/system-previous.vtoy" PREVIOUS-MARKER
            payload "$images/system-new.partial" PARTIAL-MARKER ;;
        absent|absent-chosen)
            payload "$images/system-previous.vtoy" PREVIOUS-MARKER
            payload "$images/system-new.partial" PARTIAL-MARKER ;;
        restored)  # the rollback rename: previous becomes active again
            payload "$images/system-new.partial" PARTIAL-MARKER
            payload "$images/system-previous.vtoy" PREVIOUS-MARKER
            mv "$images/system-previous.vtoy" "$images/system.vtoy" ;;
        none)
            payload "$images/system-new.partial" PARTIAL-MARKER ;;
        other-drive)  # another drive made by the program: a matching volume, no ESP
            payload "$images/system.vtoy" DECOY-MARKER ;;
    esac
    sync
    fusermount -u "$work/mnt"
    losetup -d "$loop"
    loop=""
}

build() {  # build <case>: disk.img = GPT, p1 ESP with the selector, p2 exFAT volume
    rm -f "$work"/disk.img "$work"/esp.img "$work"/vol.img "$work"/decoy.img
    truncate -s 32M "$work/esp.img"
    mformat -i "$work/esp.img" ::
    mmd -i "$work/esp.img" ::/EFI ::/EFI/BOOT
    mcopy -i "$work/esp.img" "$work/BOOTX64.EFI" ::/EFI/BOOT/BOOTX64.EFI
    mcopy -i "$work/esp.img" "$here/selector.cfg" ::/EFI/BOOT/grub.cfg
    volume "$work/vol.img" "$1"
    truncate -s 100M "$work/disk.img"
    printf 'label: gpt\nstart=2048, size=32M, type=U\nstart=67584, size=64M, type=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7\n' \
        | sfdisk -q "$work/disk.img"
    dd if="$work/esp.img" of="$work/disk.img" bs=1M seek=1 conv=notrunc status=none
    dd if="$work/vol.img" of="$work/disk.img" bs=512 seek=67584 conv=notrunc status=none
    if [ "$1" = decoy ]; then
        # Same layout, but p1 is an empty FAT partition: OVMF cannot boot it, and
        # it is attached FIRST, so a global search would find its volume first.
        volume "$work/vol.img" other-drive
        truncate -s 100M "$work/decoy.img"
        printf 'label: gpt\nstart=2048, size=32M, type=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7\nstart=67584, size=64M, type=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7\n' \
            | sfdisk -q "$work/decoy.img"
        truncate -s 32M "$work/empty.img"
        mformat -i "$work/empty.img" ::
        dd if="$work/empty.img" of="$work/decoy.img" bs=1M seek=1 conv=notrunc status=none
        dd if="$work/vol.img" of="$work/decoy.img" bs=512 seek=67584 conv=notrunc status=none
    fi
}

boot() {  # boot <choose>: the console log, then the EXIT line from serial_drive.py
    cp "$OVMF_VARS" "$work/vars.fd"
    local disks=()
    [ -f "$work/decoy.img" ] && disks+=(-drive "file=$work/decoy.img,format=raw,if=virtio")
    disks+=(-drive "file=$work/disk.img,format=raw,if=virtio")
    local status
    status=$(python3 -I "$here/serial_drive.py" "$work/serial.log" "$WAIT" "$1" -- \
        qemu-system-x86_64 -machine q35 -m 256 -display none -no-reboot -net none \
        -drive "if=pflash,format=raw,readonly=on,file=$OVMF_CODE" \
        -drive "if=pflash,format=raw,file=$work/vars.fd" "${disks[@]}")
    grep -a -o -E '[A-Z]+-MARKER|RESULT: .*|ROUTE: .*|Start the previous version' "$work/serial.log" \
        | sort -u || true
    echo "$status"
}

failed=0
check() {  # check <case> <choose|-> <EXIT outcome> <must contain>... -- <must not contain>...
    local name=$1 choose=$2 outcome=$3; shift 3
    local want=() bad=()
    while [ $# -gt 0 ] && [ "$1" != -- ]; do want+=("$1"); shift; done
    [ $# -gt 0 ] && shift
    bad=("$@")
    build "$name"
    local out; out=$(boot "$choose")
    local ok=1
    grep -q -- "EXIT: $outcome" <<<"$out" || ok=0
    for text in "${want[@]}"; do grep -q -- "$text" <<<"$out" || ok=0; done
    for text in "${bad[@]}"; do grep -q -- "$text" <<<"$out" && ok=0; done
    if [ $ok = 1 ]; then echo "PASS $name: $(tr '\n' ' ' <<<"$out")"
    else echo "FAIL $name: $(tr '\n' ' ' <<<"$out")"; failed=1; fi
}

#     case          press Enter after                 how QEMU must end
check present       -                                 halted  ACTIVE-MARKER "booted active" -- PREVIOUS-MARKER PARTIAL-MARKER
check absent        -                                 timeout "must be chosen" "Start the previous version" -- MARKER booted
check absent-chosen "Start the previous version"      halted  PREVIOUS-MARKER "booted previous" -- PARTIAL-MARKER ACTIVE-MARKER
check restored      -                                 halted  PREVIOUS-MARKER "booted active" -- PARTIAL-MARKER
check none          -                                 halted  "no complete image" -- MARKER
check decoy         -                                 halted  ACTIVE-MARKER "ROUTE: volume (hd1,gpt2)" -- DECOY-MARKER PREVIOUS-MARKER
exit $failed
