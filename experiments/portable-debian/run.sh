#!/bin/bash
# Experiment for #78, after experiments/portable-selector: does ONE Debian
# installation, kept as a RAW image file (images/system.vtoy) on an exFAT
# volume, start both ways?
#   native  the drive's ESP holds a GRUB selector that loads the kernel from inside
#           the image and puts a marker on the command line; an initramfs script
#           mounts the exFAT volume and attaches the image, so the root file
#           system is found inside the file (what a physical UEFI boot does);
#   window  QEMU uses the image file itself as its disk; the image's own ESP
#           starts the same system, with no marker (what the launcher does).
#
# The "window" boots here use QEMU's snapshot=on as a stand-in for Discard. That
# is NOT the session engine of #80 (encrypted QCOW2 overlay, Save/Discard).
#
# Builds throwaway image FILES in a temporary folder; never opens a physical
# disk. Needs root for debootstrap/chroot, a loop device and an exFAT FUSE mount.
# Packages: debootstrap debian-archive-keyring qemu-system-x86 ovmf
# grub-efi-amd64-bin mtools exfatprogs exfat-fuse fdisk e2fsprogs python3.
# Network: deb.debian.org, only to build the root file system (kept in CACHE).
#
# With ENGINE_SRC and BENCH_USER set, three more cases run the session engine of
# #80 (Discard, and a staged candidate that is inspected, booted once and removed)
# on the same image file, as that ordinary user. See engine-bench.py.
#
# Usage: sudo ./run.sh        (prints PASS/FAIL per case, exit 1 on a FAIL)
#        sudo ENGINE_SRC=<checkout of #80>/src BENCH_USER=<user> ./run.sh
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
OVMF_CODE=${OVMF_CODE:-/usr/share/OVMF/OVMF_CODE_4M.fd}
OVMF_VARS=${OVMF_VARS:-/usr/share/OVMF/OVMF_VARS_4M.fd}
SUITE=${SUITE:-trixie}
MIRROR=${MIRROR:-http://deb.debian.org/debian}
ARCH=${ARCH:-amd64}         # the guest; on an arm64 host debootstrap needs qemu-user binfmt
GRUB_DIR=${GRUB_DIR:-/usr/lib/grub/x86_64-efi}   # modules of grub-efi-amd64-bin
CACHE=${CACHE:-/var/tmp/portable-debian-cache}
WAIT=${WAIT:-900}           # seconds per boot (TCG without KVM is slow)
VOL_MB=${VOL_MB:-4096}      # the exFAT volume: room for the image, an overlay and a candidate
ENGINE_SRC=${ENGINE_SRC:-}  # src/ of a checkout that has install_os_in_usb.portable (#80)
BENCH_USER=${BENCH_USER:-}  # ordinary user for the engine cases; QEMU never runs as root there
PYTHON=${PYTHON:-python3}
ROOT_UUID=6c1b1a4e-8f0e-4d2a-9d55-0d6b2b7e0a11   # fixed, so the log is readable
work=$(mktemp -d)
loop=""
cleanup() {
    fusermount -u "$work/mnt" 2>/dev/null || true
    [ -n "$loop" ] && losetup -d "$loop" 2>/dev/null || true
    rm -rf "$work"
}
trap cleanup EXIT

base_dir() {  # a plain Debian root file system, downloaded once and kept in CACHE
    local dir="$CACHE/base-$SUITE"
    [ -f "$dir.complete" ] && { echo "$dir"; return; }
    rm -rf "$dir"; mkdir -p "$CACHE"
    debootstrap --arch="$ARCH" --variant=minbase \
        --include=linux-image-amd64,systemd-sysv,initramfs-tools,udev,kmod,e2fsprogs,util-linux,mount \
        "$SUITE" "$dir" "$MIRROR" >"$work/debootstrap.log" 2>&1 \
        || { tail -20 "$work/debootstrap.log" >&2; exit 1; }
    chroot "$dir" apt-get clean
    touch "$dir.complete"
    echo "$dir"
}

rootfs() {  # $work/root: the base, plus the initramfs script and the bench agent
    local dir="$work/root"
    cp -a "$(base_dir)" "$dir"
    install -m 0755 "$here/guest/hook" "$dir/etc/initramfs-tools/hooks/install-os-in-usb"
    install -m 0755 "$here/guest/local-top" "$dir/etc/initramfs-tools/scripts/local-top/install-os-in-usb"
    install -m 0755 "$here/guest/bench-agent" "$dir/usr/local/sbin/bench-agent"
    install -m 0644 "$here/guest/bench-agent.service" "$dir/etc/systemd/system/bench-agent.service"
    ln -sf /etc/systemd/system/bench-agent.service \
        "$dir/etc/systemd/system/multi-user.target.wants/bench-agent.service"
    # A login prompt on the serial console would hang up the agent's output.
    ln -sf /dev/null "$dir/etc/systemd/system/serial-getty@ttyS0.service"
    echo portable > "$dir/etc/hostname"
    chroot "$dir" update-initramfs -u >/dev/null 2>&1
}

grub-mkimage -O x86_64-efi -d "$GRUB_DIR" -p /EFI/BOOT -o "$work/BOOTX64.EFI" \
    part_gpt exfat ext2 fat loopback regexp probe linux serial halt test echo normal configfile

esp() {  # esp <file> <size> <grub.cfg>
    truncate -s "$2" "$1"
    mformat -i "$1" ::
    mmd -i "$1" ::/EFI ::/EFI/BOOT
    mcopy -i "$1" "$work/BOOTX64.EFI" ::/EFI/BOOT/BOOTX64.EFI
    mcopy -i "$1" "$3" ::/EFI/BOOT/grub.cfg
}

image() {  # system.vtoy: GPT, p1 its own ESP (window boot), p2 ext4 root (shared)
    rootfs
    mkfs.ext4 -q -L portable-root -U "$ROOT_UUID" -d "$work/root" "$work/root.img" 1400M
    rm -rf "$work/root"
    esp "$work/inner-esp.img" 64M "$here/boot-window.cfg"
    truncate -s 1500M "$work/system.vtoy"
    printf 'label: gpt\nstart=2048, size=64M, type=U\nstart=133120, type=L\n' | sfdisk -q "$work/system.vtoy"
    dd if="$work/inner-esp.img" of="$work/system.vtoy" bs=1M seek=1 conv=notrunc,sparse status=none
    dd if="$work/root.img" of="$work/system.vtoy" bs=512 seek=133120 conv=notrunc,sparse status=none
    rm -f "$work/inner-esp.img" "$work/root.img"
}

VOL_START=67584   # sectors: p2 of the drive, after a 32 MiB ESP
drive() {  # disk.img: GPT, p1 ESP with the selector, p2 exFAT volume holding the image
    esp "$work/esp.img" 32M "$here/boot-native.cfg"
    truncate -s "${VOL_MB}M" "$work/vol.img"
    mkfs.exfat -L PORTABLE "$work/vol.img" >/dev/null
    mkdir -p "$work/mnt"
    loop=$(losetup -f --show "$work/vol.img")
    mount.exfat-fuse "$loop" "$work/mnt" >/dev/null
    mkdir -p "$work/mnt/images"
    cp "$work/system.vtoy" "$work/mnt/images/system.vtoy"
    sync; fusermount -u "$work/mnt"; losetup -d "$loop"; loop=""
    rm -f "$work/system.vtoy"
    truncate -s "$((VOL_MB + 40))M" "$work/disk.img"
    printf 'label: gpt\nstart=2048, size=32M, type=U\nstart=%s, size=%sM, type=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7\n' \
        "$VOL_START" "$VOL_MB" | sfdisk -q "$work/disk.img"
    dd if="$work/esp.img" of="$work/disk.img" bs=1M seek=1 conv=notrunc status=none
    dd if="$work/vol.img" of="$work/disk.img" bs=512 seek="$VOL_START" conv=notrunc,sparse status=none
    rm -f "$work/esp.img" "$work/vol.img"
}

control() {  # ctl.img: a small FAT disk labelled BENCHCTL with the agent's action
    rm -f "$work/ctl.img"
    truncate -s 4M "$work/ctl.img"
    mformat -i "$work/ctl.img" -v BENCHCTL ::
    printf '%s\n' "$1" > "$work/action"
    mcopy -i "$work/ctl.img" "$work/action" ::/action
}

qemu() {  # qemu <log> <drive args...>: EXIT halted / timeout / error N
    cp "$OVMF_VARS" "$work/vars.fd"
    local log=$1; shift
    local rc=0
    timeout "$WAIT" qemu-system-x86_64 -machine q35 -m 1024 -smp 2 -display none \
        -no-reboot -net none -serial "file:$log" \
        -drive "if=pflash,format=raw,readonly=on,file=$OVMF_CODE" \
        -drive "if=pflash,format=raw,file=$work/vars.fd" \
        "$@" -drive "file=$work/ctl.img,format=raw,if=virtio,readonly=on" || rc=$?
    case $rc in 0) echo "EXIT: halted" ;; 124) echo "EXIT: timeout" ;; *) echo "EXIT: error $rc" ;; esac
}

boot_native() {  # with decoy.img, if present, attached FIRST (as /dev/vda)
    local extra=()
    [ -f "$work/decoy.img" ] && extra=(-drive "file=$work/decoy.img,format=raw,if=virtio")
    qemu "$1" "${extra[@]}" -drive "file=$work/disk.img,format=raw,if=virtio"
}

decoy() {  # decoy.img: a small ext4 disk with the SAME file system UUID as the root
    mkdir -p "$work/decoy"
    echo decoy > "$work/decoy/DECOY"
    mkfs.ext4 -q -L decoy-root -U "$ROOT_UUID" -d "$work/decoy" "$work/decoy.img" 32M
    rm -rf "$work/decoy"
}

boot_window() {  # QEMU opens the image FILE on the exFAT volume, as the launcher would
    loop=$(losetup -f --show -o $((VOL_START * 512)) --sizelimit "${VOL_MB}M" "$work/disk.img")
    mount.exfat-fuse -o ro "$loop" "$work/mnt" >/dev/null
    qemu "$1" -drive "file=$work/mnt/images/system.vtoy,format=raw,if=virtio,snapshot=on"
    fusermount -u "$work/mnt"; losetup -d "$loop"; loop=""
}

boot_engine() {  # boot_engine <log> <discard|stage> [options]: #80's engine on the image FILE
    local log=$1 mode=$2 dir="$work/engine"; shift 2
    rm -rf "$dir"; mkdir -p "$dir"
    cp "$work/ctl.img" "$dir/ctl.img"
    control -; cp "$work/ctl.img" "$dir/empty.img"   # for booting a candidate once
    chown -R "$BENCH_USER" "$dir"; chmod 711 "$work"
    loop=$(losetup -f --show -o $((VOL_START * 512)) --sizelimit "${VOL_MB}M" "$work/disk.img")
    mount.exfat-fuse -o "uid=$(id -u "$BENCH_USER"),gid=$(id -g "$BENCH_USER"),allow_other" \
        "$loop" "$work/mnt" >/dev/null
    runuser -u "$BENCH_USER" -- env PYTHONPATH="$ENGINE_SRC" "$PYTHON" "$here/engine-bench.py" \
        "$mode" --volume "$work/mnt" --control "$dir/ctl.img" --empty-control "$dir/empty.img" \
        --work "$dir" --code "$OVMF_CODE" --vars "$OVMF_VARS" --wait "$WAIT" "$@" \
        || echo "ENGINE: error $?"
    cat "$dir/session.serial" > "$log" 2>/dev/null || true
    fusermount -u "$work/mnt"; losetup -d "$loop"; loop=""
}
boot_engine_discard() { boot_engine "$1" discard --second-open; }
boot_engine_stage() { boot_engine "$1" stage; }

volume_state() {  # is the exFAT volume clean after the guest powered off?
    loop=$(losetup -f --show -o $((VOL_START * 512)) --sizelimit "${VOL_MB}M" "$work/disk.img")
    if fsck.exfat -n "$loop" >/dev/null 2>&1; then echo "VOLUME: clean"; else echo "VOLUME: needs repair"; fi
    losetup -d "$loop"; loop=""
}

selector() {  # selector <sed expression>: the drive's grub.cfg, edited (empty: as shipped)
    sed -e "${1:-}" "$here/boot-native.cfg" > "$work/grub.cfg"
    mcopy -o -i "$work/disk.img@@1M" "$work/grub.cfg" ::/EFI/BOOT/grub.cfg
}

failed=0
check() {  # check <case> <native|window> <action> <must contain>... -- <must not contain>...
    local name=$1 how=$2 action=$3; shift 3
    local want=() bad=()
    while [ $# -gt 0 ] && [ "$1" != -- ]; do want+=("$1"); shift; done
    [ $# -gt 0 ] && shift
    bad=("$@")
    control "$action"
    local log="$work/$name.log" status
    status=$("boot_$how" "$log")
    cp "$log" "${LOGS:-$work}/$name.log" 2>/dev/null || true
    local out
    out=$( (grep -a -o -E 'ROUTE: .*|BENCH: .*|install-os-in-usb: .*' "$log" | tr -d '\r' || true; echo "$status"; volume_state) )
    want+=("VOLUME: clean")  # every case: the exFAT volume must need no repair
    local ok=1
    for text in "${want[@]}"; do grep -q -- "$text" <<<"$out" || ok=0; done
    for text in "${bad[@]}"; do grep -q -- "$text" <<<"$out" && ok=0; done
    if [ $ok = 1 ]; then echo "PASS $name: $(tr '\n' ';' <<<"$out")"
    else echo "FAIL $name: $(tr '\n' ';' <<<"$out")"; failed=1; fi
}

image
drive
#     case             how     action            must contain ... -- must not contain
check native-write-a   native  write:A           "EXIT: halted" "ROUTE: native" "BENCH: root /dev/loop0p2" "BENCH: volume /dev/vda2 exfat" "BENCH: marker install_os_in_usb.volume=" "BENCH: files A $" -- "BENCH: files A B"
check window-sees-a    window  write:B           "EXIT: halted" "ROUTE: window" "BENCH: root /dev/vda2" "BENCH: marker none" "BENCH: files A B $"
check native-discarded native  initramfs         "EXIT: halted" "BENCH: root /dev/loop0p2" "BENCH: initramfs updated, hook present" "BENCH: files A $" -- "files A B"
check native-new-initrd native write:C           "EXIT: halted" "BENCH: root /dev/loop0p2" "BENCH: files A C $"
check window-sees-c    window  -                 "EXIT: halted" "BENCH: root /dev/vda2" "BENCH: files A C $" -- "files A B"
# A marker the initramfs cannot honour must stop the boot, never start from another
# disk. panic=10 turns the initramfs stop into a reboot, which ends QEMU.
selector 's|install_os_in_usb.volume=$voluuid|install_os_in_usb.volume=0000-0000 panic=10|'
check wrong-volume     native  write:X           "EXIT: halted" "volume 0000-0000 not found" -- "BENCH:"
selector 's|install_os_in_usb.image=/images/system.vtoy|install_os_in_usb.image=/images/../images/system.vtoy panic=10|'
check bad-image-path   native  write:X           "EXIT: halted" "refused image path" -- "BENCH:"
selector ""
check still-a-c        native  -                 "EXIT: halted" "BENCH: root /dev/loop0p2" "BENCH: files A C $" -- "files A C X"
# Another disk with the root's UUID, attached before the drive: the root must
# still be the partition of the loop device attached for the selected image.
decoy
check decoy-root       native  write:D           "EXIT: halted" "root /dev/loop0p2" "BENCH: root /dev/loop0p2" "BENCH: volume /dev/vdb2 exfat" "BENCH: files A C D $"
rm -f "$work/decoy.img"
# A root UUID that is not inside the image stops the boot.
selector 's|root=UUID=$rootuuid|root=UUID=00000000-0000-0000-0000-000000000000 panic=10|'
check wrong-root       native  write:X           "EXIT: halted" "not inside /images/system.vtoy" -- "BENCH:"
selector ""
[ -n "$ENGINE_SRC" ] && [ -n "$BENCH_USER" ] || exit $failed
# The session engine of #80, as an ordinary user, on the same image file. Discard:
# E never reaches the image. Stage: with too little room the engine refuses and
# leaves nothing; with room, the candidate holds F, the active image does not, and
# the candidate is removed again without any rename. The next native boot shows
# that nothing was activated.
check engine-discard   engine_discard write:E    "EXIT: halted" "ROUTE: window" "BENCH: root /dev/vda2" "BENCH: marker none" "BENCH: files A C D E $" "ENGINE: second open refused" "ENGINE: discarded" "ENGINE: base unchanged" "ENGINE: leftovers none (0 fuse_hidden)" -- "EXIT: interrupted" "ENGINE: error"
check engine-stage     engine_stage   write:F    "EXIT: halted" "BENCH: files A C D F $" "ENGINE: no room refused, state deciding" "ENGINE: after refusal none" "ENGINE: staged .pending-" "ENGINE: base unchanged" "ENGINE: candidate differs" "CANDIDATE: debugfs files A C D F$" "CANDIDATE: booted files A C D F" "ENGINE: base still unchanged" "ENGINE: leftovers none (0 fuse_hidden)" -- "files A C D E" "EXIT: interrupted" "ENGINE: error"
check native-not-activated native -              "EXIT: halted" "BENCH: root /dev/loop0p2" "BENCH: files A C D $" -- "files A C D E" "files A C D F"
exit $failed
