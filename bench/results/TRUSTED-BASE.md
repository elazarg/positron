# What the gate's size does and does not cover

The counts below cover the gate. The rest of this report lists the
operator, deployed programs, emulator, firmware and compiler that each
claim also depends on. The workload, operator and historical experiment
counts below are a snapshot at `88c9df4` on 16 December 2026.

## The gate

Recounted 20 December for RV64 gate revision 5. The [counter](../../tools/kloc.py)
drops blank lines, comments and Rust test-only code.

| Build | Counted lines | Budget | How to recount |
|---|---:|---:|---|
| RV64, 16 files including `gate/link.ld` | 3,600 | 4,000 | `python3 -m tools.kloc --stage stage2` |
| x86 EFI self-test, display, link, BLE | 963, 1,061, 1,592, 1,990 | 2,000 each | `python3 -m tools.kloc --root gate/x86` |
| x86 touch base | 2,000 | 2,000 | same command |
| x86 touch with transitions | 2,368 | 4,000 | same command |

[The build coverage test](../../tests/test_x86_gate.py) compares source
sets and budgets per image. The separate [startup count](../../tools/touch_startup.py)
includes the preloaded dashboard. Historical gate counts of 3,307 RV64
and 1,388 x86 lines used an earlier source set and omitted the RV64
linker script. Retain those figures with the measurements they describe.

The EFI totals include conditional source in shared files. Only x86-link
installs the two [user execution error handlers](X86-LINK.md#user-execution-errors).
The ordinary EFI self-test and display builds exclude them at compile time.

The two gates are separate binaries with different feature sets. The x86
gate is a single-processor EFI application and has none of the RV64 gate's
transition engine. Neither count is a size for "POSITRON".

**Later x86 split.** The historical count predates the
[direct Bluetooth experiment](X86-BLE.md). The size command now reports
the EFI variants separately.
The Bluetooth image includes its interpreter, display, HMAC implementation,
Intel startup and USB driver. It also trusts the controller, its external
firmware and firmware page tables left in place at handoff. The USB model
and host operator sit outside the [1,999 counted lines](x86-ble/rollback-manifest.json).
The [two-instance VM](X86-BLE.md#recoverable-ram-replacement) adds 53 lines
over the diagnostic build. The same privileged loader retains the timer,
keyboard, Bluetooth link and all xHCI DMA buffers across a trial.
The map runs as a
replaceable VM program on the existing interpreter.
The three builds now share [drawing primitives](../../gate/x86/draw.h).
The Bluetooth build no longer includes the unrelated self-test screen.
The count includes the optional PC speaker path. Audio pairing also
depends on keeping the provisioned key private on both computers and media.

## Code installed on the machine

The gate runs what the operator installs. A claim about a service also
trusts that cargo. Counted with the same rule:

| Tree | Counted lines | Largest members |
|---|---:|---|
| `recipes/` (8 crates) | 1,575 | `virtio-net` 691, `terminal-stream` 432 |
| `workloads/` (20 crates) | 3,857 | `adaptive-servo` 454, `shell` 433, `http` 354, `constructor-net` 335 |

## The operator on the host

The operator is standard-library Python. It decides what to load, where,
and when to repair; it owns the clock for most published timings; it
writes the transcript and it is also the program that replays and checks
the transcript.

| Package | Physical lines | Non-blank, non-comment lines |
|---|---:|---:|
| `harness/` top-level modules (CLI, ELF, device tree, notes, heal, `become`, x86 relay) | 5,554 | 4,585 |
| `harness/worlds/` (Unix, DOS, interactive, servo) | 9,127 | 8,009 |
| `harness/rig/` (QEMU and serial back ends) | 3,332 | 2,696 |
| `harness/transcript/` (writer, validator, replay) | 1,431 | 1,136 |
| `harness/protocol/` (port framing) | 1,238 | 907 |
| `harness/devices/` (virtio bring-up) | 785 | 640 |
| `harness/mcp/`, `verbs/`, `dashboard/`, `planner0/`, `platforms/` | 2,348 | 1,933 |
| **`harness/` total** | **23,815** | **19,906** |
| `bench/` (runners, clients, verifiers; excluding `results/`) | 14,561 | 12,799 |
| `tools/` (build, size count, inventory, media) | 2,955 | 2,449 |
| `tests/` | 16,997 | 14,312 |

Recount from the repository root:

```sh
python3 - <<'EOF'
import os, collections
total, code = collections.Counter(), collections.Counter()
for top in ("harness", "bench", "tools", "tests"):
    for folder, _, names in os.walk(top):
        if "results" in folder.split(os.sep):
            continue
        for name in names:
            if name.endswith(".py"):
                lines = open(os.path.join(folder, name), encoding="utf-8").read().splitlines()
                parts = os.path.join(folder, name).split(os.sep)
                key = "/".join(parts[:2]) if len(parts) > 2 else parts[0]
                total[key] += len(lines)
                code[key] += sum(1 for l in lines if l.strip() and not l.strip().startswith("#"))
for key in sorted(total):
    print(f"{key:24} {total[key]:6} {code[key]:6}")
EOF
```

Docstrings count as code in the right-hand column, so it overstates
executable lines. Neither column is comparable with the gate's count, which
also drops test code.

Below the operator sit things the repository does not contain:

- **Host OS and Python.** Linux, CPython 3.13 or 3.14, the host scheduler
  and its clocks. Host scheduling noise is inside every host-clocked
  timing.
- **QEMU.** Versions 10.1.0 and 10.2.1 appear in the recordings. Under
  QEMU the emulator implements the privileged architecture the gate relies
  on: PMP, the timer, interrupt delivery, the PLIC and virtio devices. A
  result "in emulation" is a result about the gate and QEMU together.
- **Firmware.** RV64 runs use `-bios none`, so no firmware is below the
  gate there. The Linux baseline uses pinned OpenSBI. x86 virtual boots use
  OVMF, whose hashes are in [`x86-boot/boots.json`](x86-boot/boots.json).
  The ThinkPad sessions ran under the laptop's own UEFI firmware, whose
  vendor and revision were not recorded. BeagleV-Fire would run under
  stock HSS on the monitor core, which the [M6 report](M6-progress.md)
  calls a provisional trusted dependency; no board has run.
- **Toolchain.** `rustc` 1.97.1 is pinned in `rust-toolchain.toml`, and
  rebuilt binaries are compared with tracked SHA-256 sidecars. The x86 gate
  is built with clang 21 and `rust-lld`. A pinned compiler makes the build
  repeatable. It does not make the compiler trusted output.
- **Third-party guests and tools** for particular experiments: a Debian
  kernel, BusyBox, DOSBox-X and MS-DOS, llama.cpp and a model file, and
  for M4 an external model service.

## What each headline claim depends on

"Independently checked" means checked by something other than the code
that produced the result. Where the same harness records and verifies, the
column says so.

| Claim | Machine-side trusted code | Operator-side software it depends on | What was independently checked |
|---|---|---|---|
| The gate takes control back from a hostile program ([M1](M1-exit.md)) | RV64 gate; the test workload | `harness/rig`, `protocol`, `transcript`; `bench/demo_m1.py`; QEMU 10.1.0 TCG, which supplies the timer interrupt | Replay re-executes the transcript, using the same harness that wrote it. Live tests by the same author. The [Lean model](../../formal/README.md) (791 lines) covers the protocol under a stated timer assumption and is not linked to the Rust code. |
| HTTP within 2× of Linux ([M2](M2-exit.md)) | Gate; `recipes/virtio-net` (691); `workloads/http` (354) | `bench/rawnet.py` (523), which is both the client and the latency clock; `bench/m2_compare.py`; `bench/linux/`; QEMU TCG for both guests; host `/proc` CPU accounting; OpenSBI and a Debian kernel for the baseline | Response bytes are hashed and equal for both guests. Baseline inputs are pinned by SHA-256. The measuring client is the project's own, and the run was not repeated. |
| NIC code repaired in 25.040 ms with no person ([M3](M3-exit.md)) | Gate; the NIC recipe and three workloads | `harness/heal.py` (160 lines) makes the decision, using the authoritative ELF and the clock on the host; `bench/m3_society.py` (844) injects the fault and judges the outcome | Nothing outside the harness. The runner compares responses with expected bytes, the repair routine checks its own segment hash, and `harness/notes.py` audits the ledger it wrote. |
| An untrusted job is confined to a 64 KiB cell ([M3](M3-exit.md)) | `gate/src/pmp.rs` (187) and QEMU's PMP model | The harness chooses and installs the cell | PMP registers were read back through the same gate. QEMU stands in for silicon. DMA is outside what PMP confines, as the report says. |
| A model ties a deterministic planner ([M4](M4-exit.md)) | Gate; batch, HTTP and probe workloads | `bench/judgment/` (1,648); the M4 runners; an external model reached through a command line that was not recorded | The runner scores its own rubric from machine measurements. There is no second scorer, and the model's identity cannot be checked from the data. |
| Handoff and rollback finish within one watchdog period ([M5](M5-transition.md)) | `gate/src/transition.rs` (776), `sha256.rs` (108); `workloads/transition-probe` (43) | `bench/m5_transition.py` (429); QEMU 10.1.0 TCG, which also supplies the guest clock being read | The gate and probe images are stored beside the verdict with their hashes. Percentiles were recomputed from the stored ticks on 2026-12-16. |
| Transcripts replay | None beyond the run being replayed | `harness/transcript/` (1,431) writes, validates and replays | None. The [robustness review](ROBUSTNESS.md#reproduced-failure-modes) showed a missing interior command passing strict replay at the reviewed revision. |
| The x86 gate recovers in twelve virtual boots ([X86-BOOT](X86-BOOT.md)) | x86 gate (1,388); OVMF; QEMU 10.2.1 with KVM or TCG; the host kernel under KVM | `harness/x86_boot.py` (268), `bench/x86_boot.py`; clang 21 and `rust-lld` | The verifier reads stored screen frames by hash and checks them against the build manifest. It is the project's own code. |
| The x86 gate recovers and replaces a function on a ThinkPad ([X86-LINK](X86-LINK.md#thinkpad-usb-run), [X86-LIVE](X86-LIVE.md#thinkpad-function-replacement)) | x86 gate, as some build that was not hashed; the laptop's UEFI firmware, unidentified | A person photographing the screen and an assistant computing each keyboard code | Nothing is archived. The transcribed values are arithmetically self-consistent. |
| Online learning lowers latency with no wrong reply ([OPTIMIZE](OPTIMIZE.md)) | Gate; `workloads/dos-drive` (281), `user-relay` (78) | The learner inside `harness/worlds/` (9,127); `bench/optimize.py` | A separate client process checks every reply. The verifier reruns the learner on recorded summaries and cannot reconstruct its timing samples. |
| A shell, MS-DOS or a servo keeps running through a change ([Unix](UNIX-EVOLUTION-v0.md), [DOS](DOS-EVOLVE.md), [servo](ADAPTIVE-SERVO-v0.md)) | Gate and the world's cargo | `harness/worlds/`, which holds dispatch and session state on the host; DOSBox-X and BusyBox where used | Per-report verifiers recheck recordings offline. They are the project's own. |
| A local model exercises machine authority ([LOCAL-AGENT](LOCAL-AGENT-v0.md)) | Gate; `workloads/probe-repair` (46) | `bench/operator/local_agent.py`; llama.cpp and a model file with a recorded hash | The model file is identified. The rubric is the runner's own. |

Two patterns recur. The harness that produces a result is usually the
program that verifies it, so agreement shows consistency and cannot show
that both are right. And under emulation QEMU is part of every trusted
base in the table.

## The comparison with seL4

[DESIGN.md §17](../../DESIGN.md) says the gate "is smaller and
abstraction-free" than seL4. The first half is true by line count: the
2009 seL4 verification covered about 8,700 lines of C and 600 of
assembly, against 3,307 counted lines at the earlier revision. The comparison stops there.

- seL4's lines come with machine-checked proofs that the kernel
  implements its specification and enforces isolation between components.
  The gate has no proof linked to its code.
- The gate enforces only what its operator configures. That operator is
  about 24,000 lines of unverified host Python, plus the host OS and, in
  every measured run so far, QEMU. For a seL4 system the comparable
  question is what user-level servers must be trusted, and the kernel's
  guarantees hold whether or not they are correct.

A fair one-line summary: the gate is smaller than seL4's kernel, and the
trusted base of a POSITRON claim is much larger than the gate and is
unverified.
