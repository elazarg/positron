# BeagleV-Fire target dossier

Status: **selected M6 reference target; source-audited profile and deterministic
HSS boot payload built, not yet run on a physical board.**

This is a port decision, not a hardware result. It pins the facts the first
physical image will be built against and names the retained authority that must
be removed before POSITRON can claim complete control of the machine.

## Why this target

BeagleV-Fire combines the mechanisms M6 needs on one die:

- four RV64GC U54 application harts with M/S/U privilege and PMP;
- one RV64IMAC E51 monitor hart;
- a PLIC and CLINT close to the QEMU `virt` mechanisms already proved;
- per-master memory-protection units for real DMA engines; and
- FPGA fabric on the same SoC, providing a plausible eventual home for the
  actuator cutoff and signed allowed-heartbeat verifier without putting either
  policy into the generic gate.

The last two properties decide the target. A cheaper RISC-V Linux board might
boot POSITRON, but would not answer the DMA or embodied-hardware questions that
make M6 worth doing.

## Evidence snapshot

The audit on 2026-07-30 used these upstream revisions:

| Source | Revision | Fact used |
|---|---|---|
| [Hart Software Services](https://github.com/polarfire-soc/hart-software-services/tree/c8e60a911688f2359c91ad7601e2422ee68ed1fe) | `c8e60a9` | reset/boot split, M-mode payload launch, board configuration |
| [PolarFire SoC platform](https://github.com/polarfire-soc/platform/tree/6b77f42f2fef5b6044f6ca1ce6e03c90ec07cdab) | `6b77f42` | vendor HAL and controller register geometry |
| [BeagleV-Fire sources](https://github.com/beagleboard/beaglev-fire/tree/cdbd4b6892cebc5eab2d73c5a098b73aa0c2612c) | `cdbd4b6` | board identity and gateware source boundary |

The port must be re-audited if these inputs change. Copying constants out of a
moving vendor tree without recording the revision would make the resulting
physical claim irreproducible.

## Boot and privilege boundary

The stock chain is:

```text
mask ROM
  -> eNVM decompressor
  -> HSS superloop on E51
  -> HSS M-mode IPI/trap path on U54 harts
  -> selected payload
```

HSS's payload format accepts `priv-mode: prv_m` with `skip-opensbi: true`.
Its documented and implemented path launches that payload with `mret`, so
POSITRON can become the U54 harts' M-mode owner without OpenSBI remaining above
it. The first instructions in POSITRON must replace `mtvec`, disable inherited
interrupt state, and install its own PMP layout before accepting work.

That is necessary but not sufficient. HSS continues on the E51, which can
write shared DRAM and machine controllers outside the U54s' per-hart PMP
checks. Stock HSS is therefore initially part of the trusted base. Calling the
U54 payload “bare metal” does not remove this authority.

The intended topology is:

```text
E51:    minimal constitutional root and cold-recovery owner
         |
         +-- releases and can reset the U54 group
         +-- future: controls the fabric actuator-authority boundary

U54 1..4: POSITRON gate peers; ordinary worlds run below them in S/U mode
```

The E51 is not a fifth ordinary gate hart: it is a different core, lacks the
U54 application-hart role, and must never be included in the delegable hart
set. The physical port therefore uses `mhartid` values 1 through 4, with U54_1
as the BSS/hello boot hart. Index zero remains absent in the fixed hart table.

M6 may begin with a source-pinned HSS build to get measurements, but it cannot
exit while the whole HSS monitor is an unnamed trusted dependency. Exit
requires either:

1. replacing HSS after immutable initialization with a small reviewed E51
   root whose only retained powers are explicit; or
2. reducing and pinning HSS to an equivalently auditable root, with its
   authority represented in the constitution and formal model.

DDR training and immutable mask-ROM behavior may remain platform premises, but
their code/data provenance and recovery path must be published.

## Runtime profile

These values come from the pinned BeagleV-Fire HSS board description and
PolarFire SoC HAL:

| Mechanism | Physical realization |
|---|---|
| Gate load candidate | cached DDR beginning at `0x8000_0000` |
| Port | MMUART0 at `0x2000_0000`, NS16550-compatible, 32-bit register accesses, register shift 2 |
| Clock/IPI | CLINT at `0x0200_0000`; standard MSIP/MTIMECMP/MTIME offsets; 1 MHz timebase |
| External IRQ | PLIC at `0x0c00_0000`; sources 1–186 |
| PLIC contexts | E51 M=0; U54_1 M/S=1/2; U54_2=3/4; U54_3=5/6; U54_4=7/8 |
| U54 harts | physical IDs 1–4; U54_1 is POSITRON's boot hart |
| Discovery input | HSS payload ancillary pointer in `a1`, normally a DTB |

The CLINT base and offsets match QEMU `virt`; its frequency does not. The PLIC
base matches but its context function does not. The UART is register-compatible
only after applying its four-byte stride and access width. These are precisely
the mechanics isolated in `platform.rs`; none requires a new gate verb.

## DMA authority: I/O PMP, not translation

PolarFire SoC has memory-protection units on its external master ports. The
pinned HAL exposes NAPOT regions with read/write/execute permissions, a minimum
4 KiB power-of-two range, violation status, and an optional reset-persistent
lock:

| Master | Regions |
|---|---:|
| FIC0 / FIC1 / FIC2 | 16 / 16 / 8 |
| GEM0 / GEM1 Ethernet | 8 / 8 |
| crypto | 4 |
| USB | 4 |
| MMC | 4 |
| system-controller bus | 8 |
| trace | 2 |

This is an **I/O PMP (IOPMP)**: it confines a master's physical accesses but
does not translate addresses. Translation is not an M6 requirement; exclusive,
revocable DMA reachability is. Keeping physical addresses unchanged also
avoids adding a second address namespace to the gate.

The first DMA experiment will use one GEM Ethernet master. Before any untrusted
world receives its MMIO cell:

1. the operator quiesces the GEM using device-specific recipe code;
2. the machine-side mechanism installs and reads back an IOPMP range containing
   only the world's ring/buffer cell;
3. the world receives GEM registers and the corresponding interrupt;
4. out-of-cell DMA is attempted and must produce a protection violation without
   changing protected bytes; and
5. transition revocation occurs before provisional successor entry, with
   regrant only on authoritative acknowledgement.

The IOPMP register block is authority, not ordinary device cargo. Lower
privilege code must never receive it inside `pmpio`. Whether the smallest sound
machine interface is a checked synthetic register or a transition descriptor
field will be decided after direct hardware read/write and violation tests; the
gate will not grow a generic device model in anticipation.

The pre-interface probe is `harness/platforms/polarfire_mpu.py`. It reproduces
the pinned HAL's raw 64-bit NAPOT encoding and operates only through the
existing `peek`/`poke` verbs. Its exclusive sequence refuses any
access-granting locked region, disables and reads back every mutable GEM region
before enabling one, and attempts immediate revocation if the enabling readback
fails. This is preparation for the direct hardware experiment, not evidence
that silicon enforces it.

One vendor-source discrepancy is intentionally unresolved in code: the status
bitfield places `failed` at bit 43, while the adjacent comment names bit 42.
The probe reports both until a physical violation identifies the real bit.

Before that mutating probe, `bench/m6_preflight.py` records a read-only first
boot verdict: the four physical hart identities and ISA privilege extensions,
advancing physical time, gate revision 5 and its protected range, the exact
eight TOR PMP entries (including each U54's S claim word), and the complete
GEM0 IOPMP reset state. A locked GEM0 access grant rejects the substrate without
attempting to rewrite it.

Only after that preflight passes, the `metal-iopmp` instrument performs the
first write:

```sh
./positron bench metal-iopmp \
  --backend serial:path=/dev/ttyUSB0,baud=115200 \
  --workdir run/beaglev-iopmp
```

It changes the address field of the final GEM0 region while its address mode and
permissions remain zero, reads the 64-bit register back, restores its exact
original raw value, and verifies the complete eight-region snapshot is
unchanged. A locked or enabled target is refused before mutation; failed
readback attempts an exact restore. This establishes register reachability
only. It grants no DMA, quiesces no device, and is not evidence of confinement.

## Acceptance sequence

The physical work proceeds in this order:

1. build a distinct BeagleV-Fire image with U54 hart geometry, linker address,
   MMUART stride, timer frequency, and PLIC contexts;
2. cold boot through a pinned M-mode/`skip-opensbi` payload and receive `hello`
   on the dedicated MMUART;
3. run the existing hostile-spin watchdog and PMP denial tests on all four
   U54s;
4. bind one real PLIC source directly to an S-mode reflex;
5. exercise GEM quiescence and IOPMP denial before designing its transition
   representation;
6. repeat successful and forced-rollback world transitions with DMA confined;
   and
7. replace or reduce the E51 monitor, then repeat the cold-boot suite.

The target is rejected if U54 M-mode ownership is incomplete, fewer than eight
writable PMP entries survive the handoff, the E51 root cannot be made
auditable, GEM can bypass its named IOPMP, or recovery requires opaque mutable
firmware.

The first profile is buildable without the board:

```sh
./positron build gate --platform beaglev-fire
```

It is a compile-time hardware profile, not runtime device discovery. A build
with both profiles—or neither—is rejected. Its ELF, flat image, and sidecar are
written as `build/gate/gate-beaglev-fire.*` and
`gate/gate-beaglev-fire.json`; its Cargo target directory is isolated from the
QEMU build so switching profiles cannot silently reuse the wrong final image.

The exact four-hart HSS handoff is
[`beaglev-fire-hss.yaml`](beaglev-fire-hss.yaml). The payload generator needs
Make, a host GCC supporting `-ftrivial-auto-var-init=zero`, and development
headers and libraries for ELF, YAML, zlib and OpenSSL. On Debian or Ubuntu
the packages are `build-essential`,
`libelf-dev`, `libyaml-dev`, `zlib1g-dev` and `libssl-dev`. If the dependencies
are installed locally, set `CPATH` and `LIBRARY_PATH` for the host compiler.

From the POSITRON root, prepare a clean checkout of the pinned HSS revision
and build the unsigned development payload. Skip the clone if you already
have a clean checkout at that revision.

```sh
git clone https://github.com/polarfire-soc/hart-software-services.git build/tools/hss-source
git -C build/tools/hss-source checkout --detach c8e60a911688f2359c91ad7601e2422ee68ed1fe
python3 tools/build_beaglev_fire.py --hss-source build/tools/hss-source
git diff --exit-code -- gate/gate-beaglev-fire.json gate/gate-beaglev-fire.hss.json
python3 -m unittest tests.test_beaglev_image
```

The wrapper refuses a different revision or a dirty vendor tree, builds the
vendor's own payload generator, rebuilds the isolated gate profile, and records
both input and output hashes. The payload is deliberately marked unsigned:
HSS image authentication and the future externally signed allowed-heartbeat
authority are different protocols and must not be blurred together.

The generator writes each C chunk descriptor including the padding after
its owner field. On GCC 13.4, four runs of the default vendor build produced
four different outputs for the same ELF. The wrapper rebuilds the tool with
automatic storage initialized to zero and runs it twice in separate processes.
It replaces the payload only when both outputs match byte for byte. The CI
gate job also compares both regenerated manifests with the tracked versions.
Local builds with GCC 13.4 and 15.2 both reproduced the same unsigned
payload. [The payload manifest](../gate-beaglev-fire.hss.json) records its
size, input ELF digest and output digest. These are host build checks.
The board boot remains unverified.

## Boot media and cold boot

Pinned HSS does not open a file named `payload.bin`. Its eMMC boot service
validates the primary GPT and partition-entry CRCs, finds the partition with
type GUID `21686148-6449-6e6f-744e-656564454649`, and reads the payload from
that partition's first LBA. The GUID's on-disk bytes spell
`Hah!IdontNeedEFI`. If GPT discovery fails, this HSS revision still attempts
LBA 0; POSITRON's preparation path rejects the image instead of reproducing
that fallback.

Prepare an ordinary output file from a BeagleV-Fire `sdcard.img`:

```sh
python3 tools/prepare_beaglev_fire_image.py \
  --base /path/to/beaglev-fire-sdcard.img \
  --output run/beaglev-fire-positron.img
```

The tool requires regular input files and a new regular output path. It refuses
devices and existing outputs, validates both primary GPT CRCs and the exact HSS
partition geometry consumed by pinned firmware, verifies the payload against
`gate/gate-beaglev-fire.hss.json`, and verifies the installed bytes. Only the
HSS partition changes; its unused tail is cleared so an older, longer payload
cannot remain latent. The adjacent `.positron.json` manifest records the base,
payload, and resulting image hashes. This is still an unsigned development
image.

To reproduce the minimal 16 MiB lab image used for host-side verification,
create a fresh regular file with the following layout from the repository
root. The image contains just the boot payload. Use the board's own base image
above when its existing partitions need to be preserved.

```sh
mkdir -p build/beaglev-fire
base=build/beaglev-fire/blank-gpt.img
test ! -e "$base" && truncate -s 16M "$base" && sfdisk "$base" <<'GPT'
label: gpt
label-id: b4572d1c-78df-4eae-bcca-1480c6ea4534
unit: sectors

start=2048,size=8192,type=21686148-6449-6e6f-744e-656564454649,uuid=2bd198d6-1422-4b11-931c-28db4992c5c4,name="HSS"
GPT
python3 tools/prepare_beaglev_fire_image.py --base "$base" \
  --output build/beaglev-fire/positron.img
sgdisk -v build/beaglev-fire/positron.img
```

The physical operation then follows BeagleBoard's
[eMMC flashing procedure](https://docs.beagleboard.org/boards/beaglev/fire/demos-and-tutorials/flashing-board.html):

1. connect a 3.3 V USB-UART adapter at 115200 baud and interrupt HSS;
2. select `mmc`, then run `usbdmsc` to expose eMMC over the board's USB-C port;
3. on the host, positively identify and unmount the newly exposed device;
4. write the entire prepared image to that device using the documented imaging
   method—never pass the device path to POSITRON's preparation tool;
5. finish and remove the mass-storage connection, then power the board off;
6. start `./positron hello --backend
   serial:path=/dev/ttyUSB0,baud=115200,timeout=30 --workdir run/beaglev-first`;
   and
7. cold-power the board while that listener is already waiting.

The listener's frame decoder discards HSS's textual boot preamble and accepts
the first valid POSITRON `HELLO`. No physical reset capability is claimed until
a reset line is actually wired.

## Future embodiment

FPGA fabric makes the board a useful bridge rather than the final robot. A
later fixed block can place actuator writes behind an epoch/freshness gate and
accept only externally signed allowed heartbeats. The E51 root can supervise
that block's boot and fail-safe reset without becoming the policy engine.

This is only an architectural affordance today. M6 must establish physical
authority and timing first; no cryptographic or actuator-safety claim follows
from the presence of FPGA fabric alone.
