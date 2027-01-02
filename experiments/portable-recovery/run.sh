#!/bin/bash
# Experiment for #78: after an activation stopped at each step, which copy does
# each boot path pick, and does recovery always leave a verified copy active?
#
# Builds throwaway disk images in a temporary folder. Each image of the volume
# is a MARKER image, not a system. The GRUB path is the selector of
# ../portable-selector booted in QEMU with OVMF (TCG is enough). The launcher
# path is the same rule in activate.py ("choose"). It never opens a physical
# disk. Root is needed only for a loop device and an exFAT FUSE mount of an
# image FILE. Debian/Ubuntu packages: qemu-system-x86 ovmf grub-efi-amd64-bin
# mtools exfatprogs exfat-fuse fdisk python3.
#
# Usage: sudo ./run.sh [CASE...]   (default: every case; exit 1 on a FAIL)
# A case is "baseline" or STEP-MODE, with STEP 1-4 and MODE one of:
#   stop      the activation process ends after the step (and its directory
#             sync); the volume is then unmounted cleanly
#   unplug    same, then the exFAT driver (the FUSE process) is killed before
#             it unmounts: whatever it had not written is lost
#   nosync    as unplug, but the step's directory sync is skipped first
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
selector=$here/../portable-selector
OVMF_CODE=${OVMF_CODE:-/usr/share/OVMF/OVMF_CODE_4M.fd}
OVMF_VARS=${OVMF_VARS:-/usr/share/OVMF/OVMF_VARS_4M.fd}
WAIT=${WAIT:-90}  # seconds; a "choice" outcome must still be waiting when it ends
work=$(mktemp -d)
loop=""
fuse_pid=""
cleanup() {
    fusermount -u -z "$work/mnt" 2>/dev/null || true
    [ -n "$loop" ] && losetup -d "$loop" 2>/dev/null || true
    rm -rf "$work"
}
trap cleanup EXIT
mkdir -p "$work/mnt"

grub-mkimage -O x86_64-efi -p /EFI/BOOT -o "$work/BOOTX64.EFI" \
    part_gpt exfat fat loopback regexp serial halt cat test echo normal configfile
truncate -s 32M "$work/esp.img"
mformat -i "$work/esp.img" ::
mmd -i "$work/esp.img" ::/EFI ::/EFI/BOOT
mcopy -i "$work/esp.img" "$work/BOOTX64.EFI" ::/EFI/BOOT/BOOTX64.EFI
mcopy -i "$work/esp.img" "$selector/selector.cfg" ::/EFI/BOOT/grub.cfg

payload() {  # payload <file> <marker>: an 8 MiB GPT image whose FAT partition holds marker.txt
    truncate -s 8M "$1"
    printf 'label: gpt\nstart=2048, type=U\n' | sfdisk -q "$1"
    mformat -i "$1"@@1M ::
    echo "$2" > "$work/m.txt"
    mcopy -i "$1"@@1M "$work/m.txt" ::/marker.txt
}

mount_vol() {
    loop=$(losetup -f --show "$work/vol.img")
    mount.exfat-fuse "$loop" "$work/mnt" >/dev/null 2>&1
    fuse_pid=$(pgrep -n -f "mount.exfat-fuse $loop")
}

umount_vol() {  # umount_vol clean|unplug
    if [ "$1" = unplug ]; then
        kill -9 "$fuse_pid"
        while kill -0 "$fuse_pid" 2>/dev/null; do sleep 0.1; done
        fusermount -u -z "$work/mnt" 2>/dev/null || true
    else
        fusermount -u "$work/mnt"
    fi
    losetup -d "$loop"
    loop=""
}

build_volume() {  # active A, previous P, staged candidate B; remembers their SHA-256
    rm -f "$work/vol.img"
    truncate -s 64M "$work/vol.img"
    mkfs.exfat -L PORTABLE "$work/vol.img" >/dev/null
    mount_vol
    mkdir -p "$work/mnt/.install-os-in-usb" "$work/mnt/images"
    echo experiment > "$work/mnt/.install-os-in-usb/volume.id"
    payload "$work/mnt/images/system.vtoy" A-MARKER
    payload "$work/mnt/images/system-previous.vtoy" P-MARKER
    payload "$work/mnt/images/.pending-b.raw" B-MARKER
    local entry
    for entry in system.vtoy:A system-previous.vtoy:P .pending-b.raw:B; do
        echo "$(sha256sum < "$work/mnt/images/${entry%%:*}" | cut -d' ' -f1) ${entry##*:}"
    done > "$work/hashes"
    sync
    umount_vol clean
}

inventory() {  # names of the images folder, each with the copy its content is (A, P, B or ?)
    local file hash copy out=()
    for file in "$work"/mnt/images/* "$work"/mnt/images/.[!.]*; do
        [ -f "$file" ] || continue
        hash=$(sha256sum < "$file" | cut -d' ' -f1)
        copy=$(awk -v h="$hash" '$1 == h {print $2}' "$work/hashes")
        out+=("$(basename "$file")=${copy:-?}")
    done
    printf '%s\n' "${out[@]}" | sort | tr '\n' ' '
}

fsck_state() {
    if fsck.exfat -n "$work/vol.img" >/dev/null 2>&1; then echo clean; else echo "needs-repair"; fi
}

boot() {  # boot: prints the GRUB path's outcome, e.g. "active:A", "choice", "none"
    rm -f "$work/disk.img"
    truncate -s 100M "$work/disk.img"
    printf 'label: gpt\nstart=2048, size=32M, type=U\nstart=67584, size=64M, type=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7\n' \
        | sfdisk -q "$work/disk.img"
    dd if="$work/esp.img" of="$work/disk.img" bs=1M seek=1 conv=notrunc status=none
    dd if="$work/vol.img" of="$work/disk.img" bs=512 seek=67584 conv=notrunc status=none
    cp "$OVMF_VARS" "$work/vars.fd"
    local status log="$work/serial.log"
    status=$(python3 -I "$selector/serial_drive.py" "$log" "$WAIT" - -- \
        qemu-system-x86_64 -machine q35 -m 256 -display none -no-reboot -net none \
        -drive "if=pflash,format=raw,readonly=on,file=$OVMF_CODE" \
        -drive "if=pflash,format=raw,file=$work/vars.fd" \
        -drive "file=$work/disk.img,format=raw,if=virtio")
    local marker
    marker=$(grep -a -o -E '[A-Z]-MARKER' "$log" | head -1 | cut -c1)
    if grep -aq "booted active" "$log"; then echo "active:${marker:-?}"
    elif grep -aq "must be chosen" "$log" && grep -q "EXIT: timeout" <<<"$status"; then echo choice
    elif grep -aq "no complete image" "$log"; then echo none
    else echo "error($(tr '\n' ' ' <<<"$status"))"; fi
}

launcher() {  # the launcher path's outcome, in the same words as boot
    local choice
    choice=$(python3 -I "$here/activate.py" choose "$work/mnt/images" | sed 's/^CHOICE: //')
    case $choice in
        active) echo "active:$(awk -v h="$(sha256sum < "$work/mnt/images/system.vtoy" | cut -d' ' -f1)" \
                    '$1 == h {print $2}' "$work/hashes")" ;;
        previous-needs-choice) echo choice ;;
        *) echo "$choice" ;;
    esac
}

# Expected outcome once each step has reached the volume (index = last step kept).
before=(active:A active:A choice active:B active:B)
after=(active:A active:A active:A active:B active:B)
# And the files after recovery: nothing lost, the candidate kept until it is active.
rolled_back=".pending-b.raw=B system-previous.vtoy=P system.vtoy=A "
switched="system-previous.vtoy=A system.vtoy=B "
files=("$rolled_back" "$rolled_back" "$rolled_back" "$switched" "$switched")

failed=0
run_case() {  # run_case baseline | STEP-MODE
    local name=$1 step=0 mode=stop
    if [ "$name" != baseline ]; then step=${name%%-*}; mode=${name#*-}; fi
    build_volume
    mount_vol
    if [ "$step" != 0 ]; then
        local extra=()
        [ "$mode" = nosync ] && extra=(--no-sync-last)
        python3 -I "$here/activate.py" activate "$work/mnt/images" .pending-b.raw \
            --stop-after "$step" "${extra[@]}" >/dev/null || true
    fi
    umount_vol "$([ "$mode" = stop ] && echo clean || echo unplug)"
    local disk_state; disk_state=$(fsck_state)
    # Which steps may have reached the volume: all up to STEP, or one fewer when
    # its sync was skipped and the driver was killed.
    local kept=("$step"); [ "$mode" = nosync ] && kept=("$((step - 1))" "$step")
    local grub1; grub1=$(boot)
    mount_vol
    local found1 launch1; found1=$(inventory); launch1=$(launcher)
    local rec; rec=$(python3 -I "$here/activate.py" recover "$work/mnt/images" | sed 's/^RECOVER: //')
    local found2 launch2; found2=$(inventory); launch2=$(launcher)
    umount_vol clean
    local grub2; grub2=$(boot)
    local ok=0 k
    for k in "${kept[@]}"; do
        if [ "$grub1" = "${before[$k]}" ] && [ "$launch1" = "${before[$k]}" ] \
            && [ "$grub2" = "${after[$k]}" ] && [ "$launch2" = "${after[$k]}" ] \
            && [ "$found2" = "${files[$k]}" ]; then ok=1; fi
    done
    local line="$name: fsck=$disk_state | before: grub=$grub1 launcher=$launch1 files=[ $found1] | recover: $rec | after: grub=$grub2 launcher=$launch2 files=[ $found2]"
    if [ $ok = 1 ]; then echo "PASS $line"; else echo "FAIL $line"; failed=1; fi
}

cases=("$@")
if [ ${#cases[@]} = 0 ]; then
    cases=(baseline)
    for step in 1 2 3 4; do for mode in stop unplug nosync; do cases+=("$step-$mode"); done; done
fi
for name in "${cases[@]}"; do run_case "$name"; done
exit $failed
