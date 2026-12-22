# One portable kit in two PC emulators

The [comparison](../results/PORTABLE-BOOT.md#independent-emulation)
boots copies of the same 64 MiB MBR image. QEMU varies firmware on
one board. Bochs exercises a separate CPU and device implementation.
Run this experiment on demand. The archived observations have a fast
check in `python3 -m unittest tests.test_portable_pointers`.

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
