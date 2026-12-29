# One portable kit in two PC emulators

The [comparison](../results/PORTABLE-BOOT.md#independent-emulation)
boots copies of the same 64 MiB MBR image. QEMU varies firmware on
one board. Bochs exercises a separate CPU and device implementation.
Run this experiment on demand. The archived observations have a fast
check in `python3 -m unittest tests.test_portable_pointers`.

## USB transfer recovery

Run from the root with QEMU, OVMF, KVM and the [portable build tools](../../worlds/portable/README.md#try-it).
For the control use Clang 21, the pinned Rust linker and a checkout
containing `e8368fb7`. The runner rebuilds the old driver and checks
its digest against the v0.13.8 release before boot.

```sh
python3 -m bench.portable_boot.recovery --control > control.json
python3 -m bench.portable_boot.recovery > recovery.json
python3 -m unittest tests.test_portable_boot.Native tests.test_portable_pointers.InterruptRecovery
```

The [test application](recovery.c) installs a synthetic USB I/O protocol
in a disposable guest. The [runner](recovery.py) sends keys to that
interface and reads the map, driver status and draft from the screen.
It loads the actual driver file for each release. F7 cuts delivery on
the current subscription. F9 requires cancellation and clearing a halt
before a new subscription. F10 also refuses new requests until F11.
Only the new driver reaches the stall tests. The [observations](../results/PORTABLE-BOOT.md#usb-transfer-recovery)
cover the callback contract. The fake interface never talks to a USB
host controller. Neither release includes the fixture.

## Relative motion

With the [portable build tools](../../worlds/portable/README.md#try-it),
QEMU x86, OVMF and access to KVM, run the following from the repository
root. This test uses four disposable guests and no Bochs packages.

```sh
python3 -m bench.portable_boot.motion
python3 -m unittest tests.test_portable_pointers.RelativeTransfer
```

The first command tests the current code. The second checks the
[archived v0.13.8 results](../results/PORTABLE-BOOT.md#how-far-relative-input-transfers).
Each stroke row contains the function key number, logical X and Y and
the visible selection after release. The last two strokes deliberately
supply bad metadata. A zero count of changed corner pixels records a
visibility defect in that version.

## Reproduce on Linux

Use the [portable build tools](../../worlds/portable/README.md#try-it),
QEMU x86 with KVM, OVMF, mtools and the SeaBIOS VGA ROM at
`/usr/share/seabios/vgabios-stdvga.bin`. The recorded run used Ubuntu
amd64 and Bochs 2.8 with the terminal plugin. The commands unpack the
extra packages into a temporary directory. The small OVMF image comes
from Ubuntu 22.04 because Bochs rejected the 4 MiB ROM. The package
digest comes from Ubuntu's signed Jammy release index. Keep this older
firmware confined to the disposable test.

```sh
./positron build --platform portable
(
  set -eu
  lab=$(mktemp -d)
  echo "$lab"
  (
    cd "$lab"
    apt-get download bochs=2.8+dfsg-1 bochs-term=2.8+dfsg-1 u-boot-qemu=2025.10-0ubuntu2.2
    curl -fsSL https://archive.ubuntu.com/ubuntu/pool/main/e/edk2/ovmf_2022.02-3_all.deb -o ovmf.deb
    echo '3fb2f83bf53622dcbc9a36e6d7bb88808db5635a5c67a648cb967d0e83b1fe9e  ovmf.deb' | sha256sum -c -
    for pkg in ./*.deb
    do
      dpkg-deb -x "$pkg" files
    done
  )
  export PATH="$lab/files/usr/bin:$PATH"
  export LTDL_LIBRARY_PATH="$lab/files/usr/lib/x86_64-linux-gnu/bochs/plugins"
  python3 -m bench.portable_boot.independent "$lab/out" \
    --uboot "$lab/files/usr/lib/u-boot/qemu-x86_64/u-boot.rom" \
    --ovmf2 "$lab/files/usr/share/ovmf/OVMF.fd"
)
```

Inspect `out/runs.json` under the printed directory. The runner checks
the ZIP against a fresh build and checks both supplied firmware hashes.
FAT timestamps and volume IDs can differ between invocations. Within
one comparison, every application boot starts with identical disk bytes.
The two shell controls rename only the boot executable before startup.

Bochs uses two private pseudo-terminals. One serves its display plugin.
The other sends keys and reads the firmware serial console. The runner
waits for a fresh POSITRON screen after each key. Each Bochs guest has just
one simulated disk. The disk and firmware copies are discarded on exit.

## Bochs tablet

The [graphical comparison](../results/PORTABLE-BOOT.md#usb-pointer-reports-in-v0137)
uses the same small OVMF image, plus the Cirrus VGA ROM from SeaBIOS,
the Bochs X plugin, Xvfb, libXtst and Pillow with X11 support. It
requires neither KVM nor a desktop session. Use the printed directory
from the setup above as `lab` and run from the repository root.

```sh
(
  set -eu
  cd "$lab"
  apt-get download bochs-x=2.8+dfsg-1
  dpkg-deb -x bochs-x_2.8+dfsg-1_amd64.deb files
)
(
  export PATH="$lab/files/usr/bin:$PATH"
  export LTDL_LIBRARY_PATH="$lab/files/usr/lib/x86_64-linux-gnu/bochs/plugins"
  export BXSHARE="$lab/files/usr/share/bochs"
  out=$(mktemp -d)
  echo "$out/trial"
  python3 -m bench.portable_boot.tablet "$out/trial" \
    --ovmf2 "$lab/files/usr/share/ovmf/OVMF.fd"
)
```

The output directory contains the last card selection for each build
and `runs.json` with the USB reports in hex. The runner expects Bochs 2.8
window geometry and report grouping. It opens a separate Xvfb display
for each boot. Both boots must select Processor and Bluetooth, then drag
to the origin without selecting a card. The portable driver reads the
descriptor. Only the control uses a fixed six-byte layout. To reproduce
the [earlier missed clicks](../results/PORTABLE-BOOT.md#bochs-tablet),
use the runner and sources at `884e3fb3`.

## QEMU pointer changes

Use a fresh directory with the same build tools, KVM, QEMU and OVMF.

```sh
out=$(mktemp -d)
python3 -m bench.portable_boot.pointers "$out/pointers"
python3 -m bench.portable_boot.replug > "$out/replug.json"
```

The first command compares devices and controls in separate guests.
The second uses one socket on each accelerator. After each removal the
map must return to INPUT SERVICE and retain the selected card. Check
that the three selections alternate and the note ends as `sunrise`.
