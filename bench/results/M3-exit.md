# M3 exit — society, confinement, and scripted repair

M3 is complete on the reference QEMU `virt` machine. One operator deployment
occupied all four harts with a NIC owner plus three independently described
workloads, treated one workload as untrusted with a hardware PMP cell, corrupted
the live NIC recipe, and restored service with a scripted controller on the host.

The evidence is:

- source: `18701d9bfecd591a3bb3cc121a31b4c2854a1bc5`
- transcript and verdict: `bench/results/m3-society/`
- ownership and assurance ledger: `notes/m3-society/ledger.json`
- runner: `bench/m3_society.py`
- [Host CI at 765301f](suite-765301f.json) reported 974 tests with 214 skipped.
- Stage-I gate: 1895/2000 lines, green

## The world that ran

| hart | installed cargo | treatment | owned external authority |
|---|---|---|---|
| 0 | continuously progressing `batch` reduction | trusted S-mode, flat RAM | none |
| 1 | `virtio-net` owner + direct NIC reflex | trusted S-mode, flat RAM | NIC MMIO, queues, PLIC source, Ethernet rings |
| 2 | heapless ARP/IPv4/TCP/HTTP service | trusted S-mode, flat RAM | negotiated Ethernet rings |
| 3 | one-shot `checksum` job | untrusted S-mode, 64 KiB PMP cell | none |

The gate retained no hart. Commands remained reachable through the watchdog
while `running_mask == 0b1111`.

The checksum cell was `[0x80400000, 0x80410000)`, installed by the checked
`pmpcell=0x80400010` setting. Hardware read-back was the exact TOR
deny/allow/deny layout:

- `pmpaddr0 = 0x20100000`
- `pmpaddr1 = 0x20104000`
- low `pmpcfg0 = 0x08_0f_08`

The job owned no device, queue, vector, channel, or DMA authority. It published
`0xcf7ddbfb9b262325`, exactly the host-computed FNV-1a digest of the 4096 input
bytes. `satp` was zero on all four harts.

The independent batch job also remained live across service and repair. Its
published epoch count advanced:

```
before HTTP window       6,941
after HTTP window       10,361
after NIC recovery      27,187
```

## The injected failure and repair

The operator parked the running NIC owner at its captured executable PC
`0x80220474`, replaced the next four immutable RX bytes
`cd b7 13 97` with zeros, and resumed that exact context. Target-hart
instruction synchronization made the mutation real; hart 1 froze with:

```
cause = 2  (illegal instruction)
epc   = 0x80220474
tval  = 0
priv  = S
```

`harness.heal.heal_executable_corruption` then applied a deliberately narrow
policy:

1. require an illegal-instruction event with a complete frozen snapshot;
2. require the PC to belong to exactly one non-writable executable segment of
   the supplied authoritative ELF;
3. compare that entire live RX segment with the committed image;
4. refuse no-difference, writable-executable, wrong-cause, or over-bound cases;
5. patch only maximal differing byte runs;
6. read back and verify the whole segment;
7. resume the frozen hart at the exact fault PC and captured privilege.

This run found exactly one four-byte difference, restored exactly those four
bytes, and verified the 1370-byte RX segment hash. Timing:

| phase | time |
|---|---:|
| diagnose (read + diff) | 11.396 ms |
| patch + full read-back verification | 10.683 ms |
| issue exact-context resume | 2.260 ms |
| controller total | 24.339 ms |
| surfaced trap → first exact HTTP response | **25.040 ms** |

> **What this number supports (label added 2026-12-16).** 25.040 ms is one
> observation: one run, one injection, no repeat and therefore no spread. The
> fault was a known kind (four zeroed bytes in an immutable code segment) chosen
> with the repair in mind, and the repair was a scripted policy,
> `harness.heal.heal_executable_corruption`, running in host Python with the
> authoritative ELF and the clock (`time.perf_counter_ns`) on the host, under
> QEMU. The figure is a single observed recovery time, with no evidence of
> host operator activity either way. It cannot establish typical or worst-case
> healing time. Recomputed from [`m3-society/verdict.json`](m3-society/verdict.json):
> `recovery_ns` is 25,040,495 and the controller phases 11,395,563 +
> 10,682,898 + 2,260,293 sum to `total_ns` 24,338,754. See the
> [experiment index](EXPERIMENTS.md#index-of-every-report).

The first repaired response took 0.561 ms and the next took 0.362 ms. All warmup,
society-window, repaired, and follow-up responses matched the exact M2 response.
Both Ethernet rings drained, the NIC recorded zero dropped frames, and no
unexpected trap or IRQ surfaced afterward.

The historical verdict and ledger supplied zero interventions as a constant.
The port records commands and cannot observe who is at the host. New runs
report `human_interventions: null` and check the trap-to-resume command
sequence, including the read, patch and verification ranges and resumed
context. New runs also require the live hart registers to match the trap
snapshot before diagnosis and after verification. Only the archived
controller predates those two reads.
`python3 -m unittest tests.test_m3_society` checks the published
sequence and rejects missing or extra writes. It also runs a fresh QEMU
trial when the gate, NIC, HTTP, batch and checksum images are built.

The scheduled corruption is inside the installed NIC-reflex recipe's live owner
loop, not specifically its `_net_reflex` entry at `0x80220010`. The direct IRQ
route remained installed and post-repair network traffic exercised it. This is
enough for the milestone's injected-reflex-cargo crash criterion, but the report
does not relabel the exact fault PC.

## Assurance and abstraction accounting

The declared and transcript-derived inventories were identical:

```
{
  batch-worker,
  checksum-worker,
  ethernet-ring-v1,
  http-wiring,
  isolation:pmp-cell,
  uart,
  virtio-net-reflex
}
```

All semantic inventory evidence was accepted. `Ledger.audit()` and
`check_against_transcript()` both returned no problems. The ledger keeps
correctness, CPU confinement, progress, irreversible network commit discipline,
and code-corruption recovery as separate obligations with separate assurance
levels, assumptions, and residual risks; no judgment claim is presented as a
proof.

## What the exit run found in the gate

The first attempts did not produce a clean story. They exposed four independent
trusted-base defects:

1. **The silent-operator window was divided by hart count.** It compared against
   aggregate per-hart timer entries; four workloads turned ten seconds into
   roughly 2.5 seconds. It now measures absolute `mtime`.
2. **Actuator election could overwrite a parked workload context.** A newly
   parked hart could become the actuator, then save a nested M-mode timer frame
   over the cargo snapshot. The already-polling actuator now advances watchdog
   epochs directly with M interrupts disabled.
3. **`run` was not an exact executable-context resume.** It lacked target-hart
   `FENCE.I` and replaced `mie`, erasing delegated `sie.SEIE`. A live patch could
   execute stale bytes; once repaired, the NIC could no longer receive. `run`
   now synchronizes instruction fetch and preserves captured lower-privilege
   interrupt enables.
4. **The repaired actuator initially stopped delivering gate-owned device
   interrupts.** Disabling nested M interrupts protected the parked snapshot but
   also removed the ordinary PLIC trap path while every workload was parked.
   The polling actuator now drains port-routed PLIC sources once per watchdog
   epoch without exposing the cargo frame to a nested trap.

Live regressions exercise all four. Their fixes grew the gate by 16 counted
lines after the PMP-cell work, from 1879 to 1895. That leaves 105 lines in the
Stage-I budget and is a falsification-#1 warning, not free margin.

## Limits

- This is QEMU `virt`, not a physical board.
- PMP confines CPU access only. The untrusted job was safe from DMA because it
  was assigned no DMA authority, not because PMP can stop a device.
- The deterministic recovery controller executes a narrow policy. It does
  not diagnose arbitrary state corruption, recipe logic bugs, malicious
  hardware, or an authoritative image that is itself bad.
- The functional HTTP samples around the society run are not a new performance
  qualification. M2's 200-request Linux comparison remains the published
  throughput/latency evidence; society-under-load overhead is deferred to M4's
  workload-shift benchmark.
- Ingestion envelopes enforce the current data/instruction boundary but do not
  solve prompt injection as a research problem.

## Exit verdict

**MET.** Three workloads ran concurrently, one under a demonstrated
device-free PMP boundary. A scheduled corruption in live NIC reflex cargo froze
with exact evidence and was diagnosed, minimally patched, verified, resumed, and
returned an exact network response in 25.040 ms. Assurance and
inventory audits were clean.

The 25.040 ms is a single run of a scripted host-side repair of one known
fault; see the [label beside the timing table](#the-injected-failure-and-repair).
