# Experiment: recovery from an interrupted activation (#78)

**Status: experiment.** Nothing here is used by the program, and nothing here is
an approved design. Save stays unavailable in the program. This answers a
question from [#78](https://github.com/hackinglabs-stack/install-os-in-usb/issues/78):
if switching to a staged copy stops halfway, which copy does each boot path
pick, and can the user always get back to a verified copy?

## The candidate it tests

The file name is the only pointer to the active image, as in
`../portable-selector`. In the `images` folder of the exFAT volume:

```
system.vtoy              the active image
system-previous.vtoy     the previous version (starts only when chosen)
.pending-*.raw           a staged candidate (draft #80's name; never starts)
.retired-previous.raw    the older previous version, set aside (never starts)
```

`activate.py` switches to a staged candidate in four steps, with a directory
sync after each:

1. `system-previous.vtoy` → `.retired-previous.raw` (if there is one)
2. `system.vtoy` → `system-previous.vtoy`
3. `.pending-*.raw` → `system.vtoy`
4. delete `.retired-previous.raw`

No rename replaces an existing file. Only after step 2 is there no
`system.vtoy`. In that state, both paths ask the user to choose the previous
version explicitly, and nothing starts by itself.

`recover` brings the folder back to one active image. After step 1 or 2 it rolls
back: the old active image and the older previous version get their names
back. After step 3 it finishes the switch by deleting the older previous
version. It never touches a staged candidate, so after a rollback the candidate
is still there.

`choose` is the launcher's rule. It is the same as the GRUB selector's:
`system.vtoy`, else the previous version only when chosen, never a candidate.

## What it checks

`run.sh` builds a 64 MiB exFAT volume as an image file, with three marker images:
A active, P previous, B staged. Then, for each case:

1. It runs the activation, stopped after step 1, 2, 3 or 4.
2. It boots the volume with the GRUB selector of `../portable-selector`, in QEMU
   with OVMF, and asks the launcher rule the same question.
3. It runs `recover`, then boots again and asks again.
4. It compares each path's outcome and the folder's contents (by SHA-256) with
   the expected ones.

Each stop comes in three modes:

| Mode | How the activation ends | What may be lost |
|---|---|---|
| `stop` | the process ends right after the step and its sync; clean unmount | nothing |
| `unplug` | same, then the exFAT driver (the FUSE process) is killed before it unmounts | anything it had not written |
| `nosync` | as `unplug`, but the step's directory sync is skipped first | that step, too |

For `nosync`, the outcome of either the step or the step before is accepted.

Expected outcomes:

| Last step on the volume | Before recovery (GRUB and launcher) | After recovery | Files after recovery |
|---|---|---|---|
| none (baseline) | A | A | A active, P previous, B staged |
| 1 | A | A | A active, P previous, B staged |
| 2 | **choice**: no default, the previous version (A) is offered | A | A active, P previous, B staged |
| 3 | B | B | B active, A previous |
| 4 | B | B | B active, A previous |

The pytest file `tests/test_experiment_portable_recovery.py` checks the same
sequence on plain files, without a volume, VM or root.

## What it does not show

- **A power cut in the middle of a rename.** The bench stops between steps.
  Killing the FUSE driver drops what it had not written, but it is not a power
  cut: the loop device and the host kernel still write everything they
  received. A real drive can also lose or reorder writes in its own cache.
  That needs tests on lab media.
- **The kernel's exFAT driver and Windows.** The container's kernel has no
  exFAT, so only exfat-fuse was used. Windows renames on exFAT are untested.
- **Debian.** The images are markers. `../portable-debian` (#103) boots a real
  system from `system.vtoy`, but not in this bench.
- **Who runs `recover`, and when.** GRUB cannot rename files on exFAT. The
  proposal is that the launcher offers it, explicitly, when it finds the state
  after step 2 or an older previous version set aside.
- That there is always room for three copies. Checking that is the engine's
  job before Save, as agreed in #78.

## Running it

On Debian or Ubuntu, with `qemu-system-x86 ovmf grub-efi-amd64-bin mtools
exfatprogs exfat-fuse fdisk python3` installed:

```
sudo ./run.sh            # every case
sudo ./run.sh 2-unplug   # one case
```

Root is needed only for a loop device and an exFAT FUSE mount of an image file in
a temporary folder. The scripts never open a physical disk. `WAIT` (default 90
seconds) is how long a boot may take; a "choice" outcome must still be waiting
when it ends.

## Results

Ubuntu 24.04 container, x86-64, QEMU 8.2.2, OVMF 2024.02, GRUB 2.12,
exfat-fuse 1.4.0, exfatprogs 1.2.2, TCG (no KVM), `WAIT=40`:
**13/13 PASS** on 2027-01-02 (baseline, then steps 1–4 × `stop`, `unplug`,
`nosync`). Both paths agreed in every case, before and after recovery.

Two observations, not claims about real drives:

- `fsck.exfat -n` reported every volume clean, even after the driver was
  killed.
- In the `nosync` cases the step was never lost: exfat-fuse had already
  written the renamed entry. So on this driver, these cases only show that
  either outcome can be recovered. They do not show that the sync is not
  needed.
