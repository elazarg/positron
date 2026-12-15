# M6 progress — selected metal and boot handoff

Date: 2026-07-30

This is pre-hardware evidence. It selects and source-audits the physical target,
builds a distinct gate profile, and packages the exact vendor boot handoff. It
does **not** claim that POSITRON has run on the board.

## Target and trust boundary

BeagleV-Fire / PolarFire SoC is the M6 reference target. The source snapshot and
rejection criteria are recorded in `gate/targets/beaglev-fire.md`.

The four U54 application harts can enter a `skip-opensbi` payload in M-mode.
The separate E51 continues running HSS and can access shared DRAM and machine
controllers, so stock HSS remains a provisional TCB dependency. M6 exit still
requires replacing or reducing it to an explicit, auditable constitutional
root.

## Artifacts

The table records the July 2026 build. Later gate changes produced a
33,112-byte development payload. The current [gate manifest](../../gate/gate-beaglev-fire.json),
[HSS manifest](../../gate/gate-beaglev-fire.hss.json) and
[rebuild procedure](../../gate/targets/beaglev-fire.md#boot-media-and-cold-boot)
identify the matching files. The hardware acceptance steps remain open.

The ordinary and physical profiles use isolated Cargo and output paths:

| Image | ELF SHA-256 | Flat image SHA-256 | Size |
|---|---|---|---:|
| QEMU `gate` | `2b419a3d9646c418b0f30c05f641097ed5859de3a087abf84779463cb350f746` | `6622958b87b93f02315b7d28b068952f467a728434f339340bb9b8b07cc7d556` | 37,432 |
| BeagleV-Fire gate | `eca1679d57fbcfe9e8f2a04d54d94297e753a0f033dde7221381c5b7997b7eab` | `b519905bdca4114e1dfce7b6cff853eb06391dee36216e4fc461db085c56ac01` | 37,368 |
| HSS development payload | input ELF above | `6dbe7ebbbf95cd57e95c74487ef332b4aba4b8c70bc222f14f3d168bf37b1908` | 30,896 |

The HSS payload is unsigned and is identified as such in
`gate/gate-beaglev-fire.hss.json`. Boot-image authentication is separate from
the later externally signed allowed-heartbeat protocol.

## Boot-media preparation

The pinned eMMC path reads the payload raw from the first LBA of the GPT
BIOS-boot/HSS partition; it does not search a filesystem. Its failure path can
fall back to LBA 0. `tools/prepare_beaglev_fire_image.py` deliberately accepts
neither that ambiguity nor direct device writes.

It validates the primary GPT header and full partition-entry-array CRCs,
requires exactly one in-bounds HSS partition, checks the payload's pinned-build
manifest, embedded length, and HSS header CRC, then creates a new regular image.
Only the named partition is replaced, its stale tail is zeroed, and the result
is reread before base/payload/output hashes are published. Twelve synthetic
image tests cover the successful byte boundary and the malformed, duplicate,
oversize, stale-hash, existing-output, and device-input refusal paths.

## Handoff inspection

Microchip's payload generator `v0.99.53`, built from the pinned HSS commit
`c8e60a911688f2359c91ad7601e2422ee68ed1fe`, reports:

- U54_1 through U54_4 entry: `0x80000000`;
- all four privilege modes: `3` (`PRV_M`);
- all four flags: `0x40` (`SKIP_OPENSBI`);
- U54_1 owns three load chunks and one zero-initialized chunk;
- U54_2 through U54_4 own no duplicate bytes; and
- image magic `0xb007c0de`, format version 1.

Two complete wrapper runs produced the same 30,896-byte payload hash. The
wrapper refuses a dirty HSS checkout or a revision other than the audited one.

## Physical port

The host now opens an ordinary POSIX tty as raw 8N1 using only the Python
standard library and feeds it into the same framed GatePort decoder used for
QEMU. The backend must be listening before cold reset so it cannot miss the
one-shot `hello`. It does not advertise `reset`, because no physical reset line
is wired yet.

Six pseudo-terminal tests exercise byte-exact traffic in both directions,
timeouts, tty restoration, frame resynchronization through boot noise, the U54_1
boot-hart identity, backend selection, and the absence of fictional reset
control.

The first real connection can immediately run `bench/m6_preflight.py`. It
records a transcript and verdict while performing reads only: `hello`, all four
physical hart IDs and ISA reports, physical-time progress, CPU PMP visibility,
and all eight GEM0 IOPMP entries. Three instrument tests show that the expected
machine passes, a wrong hart identity fails, and an immutable GEM grant rejects
the substrate without a write.

If that verdict passes, `bench/m6_iopmp_roundtrip.py` is the deliberately narrow
first mutating experiment. It writes only the address field of a disabled,
unlocked GEM0 region, reads it back as one 64-bit access, restores the exact raw
value, and compares all eight regions with the starting snapshot. It refuses an
enabled or locked target and attempts restoration after bad readback. It neither
enables access nor starts DMA, so a passing synthetic test is preparation rather
than physical evidence.

## Pre-interface IOPMP probe

The pinned PolarFire HAL reduces each external-master MPU entry to one 64-bit
NAPOT register. An operator-side probe now reproduces that encoding for all ten
masters without adding a gate verb. Its GEM0 sequence preflights all eight
regions, refuses any locked access grant before mutation, revokes and reads back
every mutable region, stages the new range while disabled, and only then enables
it. A bad enabling readback triggers immediate revocation.

This is checked ordering, not physical protection evidence. Direct silicon must
still establish the register's access semantics, resolve whether the vendor's
failure indication is bit 42 or 43, and show that out-of-range DMA leaves guarded
bytes unchanged.

## Verification

- both platform feature sets compile;
- selecting both platform features, or neither, fails compilation;
- disassembly shows QEMU chooses boot hart 0 and BeagleV-Fire chooses boot hart
  1 at `_start`;
- 76 live QEMU gate tests pass with the shared transport changes;
- all 671 discovered tests pass in the host-only profile (158 QEMU-dependent
  cases skipped there), including the six physical-port, nine pre-interface
  IOPMP probe, six disabled-roundtrip, and twelve boot-media preparation
  tests; and
- current gate: **3116/4000**.

## Not yet evidence

No physical claim follows until a cold board boot establishes:

1. HSS really transfers all four U54s with writable M-mode CSRs and at least
   seven writable PMP entries;
2. MMUART0 is exclusive and the first `hello` is received;
3. the 1 MHz machine timer returns from a hostile S-mode spin;
4. the physical PLIC context mapping delivers a direct S-mode interrupt;
5. GEM DMA is stopped and confined by its per-master IOPMP; and
6. the retained E51 root is reduced and the entire suite repeats.

The next acceptance event is therefore not another QEMU showcase. It is the
first serial `hello` after a cold BeagleV-Fire boot.
