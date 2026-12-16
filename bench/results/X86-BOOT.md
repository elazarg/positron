# A second architecture for the gate

On 16 December 2026 one x86-64 EFI executable passed twelve virtual USB
boots. Six ran with a live challenge. Six ran with no test ports. All
returned to the gate from a user-mode page fault, interrupted a loop
and ran new code. The final result stayed on the screen. **A physical
cold boot is still pending.**

> **Label added 2026-12-16.** The twelve boots are six under KVM and six
> under TCG on one host, recounted from [`boots.json`](x86-boot/boots.json).
> "Pending" was true of this report's run. Two later ThinkPad sessions are
> recorded in [X86-LINK](X86-LINK.md#thinkpad-usb-run) and
> [X86-LIVE](X86-LIVE.md#thinkpad-function-replacement) as hand-transcribed
> screen photographs, one session each, with no binary hash and no archived
> photos. They are manual observations and do not replace a recorded cold boot.

![Standalone KVM screen](x86-boot/standalone.png)

## Reproduce

The [boot guide](../../gate/x86/README.md) covers prerequisites and a
single run. To repeat this matrix, use an unused directory on a Linux
machine with KVM access and the required OVMF files.

```sh
./positron build gate --platform x86-uefi
python3 -m bench.x86_boot --workdir run/x86-first
python3 -m bench.x86_boot --verify run/x86-first
```

Recheck the published results with Python alone, without launching a VM.

```sh
python3 -m bench.x86_boot --verify bench/results/x86-boot
```

The [verifier](../x86_boot.py) checks the [boot records](x86-boot/boots.json)
against the [build manifest](x86-boot/manifest.json), including the order of
profiles, boot and loader digests, unique challenges and gate output.
It decompresses each screen named by its SHA-256 and reads the title,
six indicators and all 16 displayed hex digits. Identical frames share a
file. The PNG above is a lossless conversion of the standalone PPM.
The checker detects disagreements in these files. It trusts the original
measurement host and the capture program.

## Measurement

The host had an Intel Core Ultra 7 155U. QEMU 10.2.1 ran a q35 machine
with one virtual CPU, 256 MiB RAM, VGA, xHCI and a read-only USB disk.
Each run used a fresh OVMF variable store. The VM had no network and no
host disk. A preliminary loader sometimes stalled in OVMF with the default
KVM interrupt controller. The recorded KVM configuration uses
`kernel-irqchip=split` and `-cpu host`. TCG uses `-cpu max`. Standalone
runs also disable the CPUID hypervisor flag.

| Accelerator and input | Boot 1 ms | Boot 2 ms | Boot 3 ms |
|---|---:|---:|---:|
| KVM, display only | 780.597 | 788.199 | 776.101 |
| KVM, challenge | 749.367 | 748.179 | 747.936 |
| TCG, display only | 1402.445 | 1294.980 | 1409.214 |
| TCG, challenge | 1316.630 | 1316.658 | 1527.356 |

Time runs from spawning QEMU through stopping it for the final capture
and reading the screen. Display-only runs poll for a completed frame at
roughly 100 ms intervals. The full project suite was running on the same
host. These observations give no bound on laptop firmware startup.

The build used Clang 21.1.8 and LLD 22.1.6. Two builds produced identical
30,720-byte EFI files and 40 MiB disk images. Independent `sgdisk --verify`
and `fsck.fat -n` checks accepted the GPT and the extracted partition.
The loader, gate, display and test programs together measured 792
nonblank, noncomment lines using `python3 tools/kloc.py --root gate/x86`.

## What ran after handoff

1. The [loader](../../gate/x86/efi.c) captured GOP and the current EFI
   memory map. It left boot services and wrote to the display directly.
2. The [gate](../../gate/x86/platform.c) installed private page tables and
   interrupt gates. It checked the active CR3 register against its root.
3. The [first user program](../../gate/x86/traps.S) returned 42 through a
   user-callable interrupt. The gate checked the user code and stack
   selectors and the saved instruction and stack pointers.
4. The next program tried to read the supervisor page containing the
   root. The gate checked the saved address, vector 14, protection error
   code 5 and faulting instruction. The recorded root matched CR2.
5. The local APIC timer interrupted a ring 3 loop. The gate checked that
   the loop counter had advanced and the saved instruction was in the loop.
6. The [probe](../../gate/x86/probe.c) replaced the program at the same
   user address. The new code returned 43. Standalone runs showed
   `000000000000002B` on the final screen.
7. With test ports attached, the [runner](../../harness/x86_boot.py)
   chose a fresh 64-bit value after seeing the successor return. It sent
   the value through COM1. A new user program returned it through the gate.
   The diagnostic record and screen had to agree with that value.

This is a bounded test with embedded code. The challenge proves a fresh
round trip in this setup. It supplies neither a general command interface
nor a security proof. The test does not exercise other CPUs, arbitrary
programs, privilege recovery from a kernel, DMA isolation, the laptop's
native peripherals, Unix or a persistent installation.

## Removable media readback

On 16 December 2026 the 30,720-byte executable was copied to the
fallback path of a physical FAT32 USB drive, synced, unmounted and
read back after a read-only remount. Its SHA-256 matched the
[recorded loader](x86-boot/manifest.json). The [readback procedure](../../gate/x86/README.md#reusing-an-installer-drive)
reproduced the original GPT image byte for byte. Both TCG and KVM ran
that image with the test ports disabled.

A second virtual check copied just the 38 MiB FAT32 partition of the
verified image to LBA 2048 of a zeroed 40 MiB file with one active MBR
entry of type `0x0c`. Both accelerators reached the same final screen
with that layout. All four [screen observations](x86-boot/readback.json)
match the archived standalone frame. These checks used fresh virtual
disks. The laptop firmware and the physical disk geometry remain untested.
