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
# grub-efi-amd64-bin mtools exfatprogs exfat-fuse fdisk.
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

grub-mkstandalone -O x86_64-efi -o "$work/BOOTX64.EFI" \
    --modules="part_gpt exfat fat loopback search search_fs_file serial halt cat test echo normal" \
    "boot/grub/grub.cfg=$here/selector.cfg"

payload() {  # payload <file> <marker>: an 8 MiB GPT image whose FAT partition holds marker.txt
    truncate -s 8M "$1"
    printf 'label: gpt\nstart=2048, type=U\n' | sfdisk -q "$1"
    mformat -i "$1"@@1M ::
    echo "$2" > "$work/m.txt"
    mcopy -i "$1"@@1M "$work/m.txt" ::/marker.txt
}

build() {  # build <case>: disk.img = GPT, p1 ESP with the selector, p2 exFAT volume
    rm -f "$work"/disk.img "$work"/esp.img "$work"/vol.img
    truncate -s 32M "$work/esp.img"
    mformat -i "$work/esp.img" ::
    mmd -i "$work/esp.img" ::/EFI ::/EFI/BOOT
    mcopy -i "$work/esp.img" "$work/BOOTX64.EFI" ::/EFI/BOOT/BOOTX64.EFI
    truncate -s 64M "$work/vol.img"
    mkfs.exfat -L PORTABLE "$work/vol.img" >/dev/null
    mkdir -p "$work/mnt"
    loop=$(losetup -f --show "$work/vol.img")
    mount.exfat-fuse "$loop" "$work/mnt" >/dev/null
    local images="$work/mnt/images"
    mkdir -p "$work/mnt/.install-os-in-usb" "$images"
    echo experiment > "$work/mnt/.install-os-in-usb/volume.id"
    case $1 in
        present)
            payload "$images/system.vtoy" ACTIVE-MARKER
            payload "$images/system-previous.vtoy" PREVIOUS-MARKER
            payload "$images/system-new.partial" PARTIAL-MARKER ;;
        absent)
            payload "$images/system-previous.vtoy" PREVIOUS-MARKER
            payload "$images/system-new.partial" PARTIAL-MARKER ;;
        restored)  # the rollback rename: previous becomes active again
            payload "$images/system-new.partial" PARTIAL-MARKER
            payload "$images/system-previous.vtoy" PREVIOUS-MARKER
            mv "$images/system-previous.vtoy" "$images/system.vtoy" ;;
        none)
            payload "$images/system-new.partial" PARTIAL-MARKER ;;
    esac
    sync
    fusermount -u "$work/mnt"
    losetup -d "$loop"
    loop=""
    truncate -s 100M "$work/disk.img"
    printf 'label: gpt\nstart=2048, size=32M, type=U\nstart=67584, size=64M, type=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7\n' \
        | sfdisk -q "$work/disk.img"
    dd if="$work/esp.img" of="$work/disk.img" bs=1M seek=1 conv=notrunc status=none
    dd if="$work/vol.img" of="$work/disk.img" bs=512 seek=67584 conv=notrunc status=none
}

boot() {  # boot: the serial output of the selector, markers and RESULT lines only
    cp "$OVMF_VARS" "$work/vars.fd"
    rm -f "$work/serial.log"
    timeout "$WAIT" qemu-system-x86_64 -machine q35 -m 256 -display none -no-reboot \
        -serial "file:$work/serial.log" -net none \
        -drive "if=pflash,format=raw,readonly=on,file=$OVMF_CODE" \
        -drive "if=pflash,format=raw,file=$work/vars.fd" \
        -drive "file=$work/disk.img,format=raw,if=virtio" >/dev/null 2>&1 || true
    tr -d '\r' < "$work/serial.log" | sed 's/\x1b\[[0-9;?]*[a-zA-Z]//g' \
        | grep -a -o -E '[A-Z]+-MARKER|RESULT: .*' | sort -u || true
}

failed=0
check() {  # check <case> <must contain> <must not contain...>
    local name=$1 want=$2; shift 2
    build "$name"
    local out; out=$(boot)
    local ok=1
    grep -q -- "$want" <<<"$out" || ok=0
    for bad in "$@"; do grep -q -- "$bad" <<<"$out" && ok=0; done
    if [ $ok = 1 ]; then echo "PASS $name: $(tr '\n' ' ' <<<"$out")"
    else echo "FAIL $name: $(tr '\n' ' ' <<<"$out")"; failed=1; fi
}

check present  ACTIVE-MARKER   PREVIOUS-MARKER PARTIAL-MARKER
check absent   "must be chosen" PREVIOUS-MARKER PARTIAL-MARKER "booted"
check restored PREVIOUS-MARKER PARTIAL-MARKER
check none     "no complete image" MARKER
exit $failed
