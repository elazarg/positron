# POSITRON

**Plastic Operating System Instantiating Total Raw Operational Nondependence**

*An operator-based operating system with no other built-in abstractions.*

> The kernel is a stub. The OS is the operator's evolving, evidenced world.
> Everything resident between them is optional cargo.

The implementation still uses **Maxwell** as its internal codename. Renaming
paths, protocol identities, formal namespaces, and historical evidence is a
separate migration; this README names the operating system POSITRON now without
rewriting recorded history.

`DESIGN.md` is the design and the authority. `PLAN.md` is the execution plan. This file is the
map of what exists in the tree today, and how to run it.

---

## Status

| Milestone | State |
|---|---|
| **M0 — Puppet** (zero machine-side code; QEMU's gdbstub stands in for the gate) | implemented |
| **M1 — Gate** (Stage-I gate froze at 1895/2000 lines) | implemented |
| **M2 — Service** (virtio-net transport + TCP/HTTP + native command shell; within 2× Linux p50/p99) | implemented |
| **M3 — Society** (three workloads; PMP cell; autonomous NIC repair in 25.040 ms) | implemented |
| **M4 — Judgment** (two live adaptive benchmarks; LLM clause falsified) | implemented |
| **M5 — Become** (transactional replacement + fenced sequence-continuous NIC handoff) | implemented |
| **M6 — Metal** (BeagleV-Fire selected; physical port and per-master DMA confinement) | in progress |
| M7–M8 | not started |

Current gate: **3116/4000** lines of Rust and assembly.

See `bench/results/` for what was actually measured, and `notes/` for the operator's own account of
each machine it built.

## Layout

```
harness/          the operator side of the port — Python, standard library only
  protocol/         frame schema + codec + golden frames (shared truth with gate/)
  rig/              QEMU workshop and physical tty backends for the same gate port
  verbs/            the backend-agnostic verb API, and the transcribing wrapper
  transcript/       writer, replayer, differ
  mcp/              MCP server exposing exactly the verb set to an agent
  planner0/         the scripted control arm for the judgment benchmark
  dtb.py elf.py     operator-side device-tree and ELF parsers (DESIGN §3, §8)
  notes.py          the operator's durable ledger: ownership, channels, jobs, obligations
gate/             the machine-side stub (Rust no_std + asm). Budgets: <2k Stage I, <4k Stage II
formal/           executable Lean mechanism models (`cd formal && lake build`)
recipes/          the operator's corpus: source + blob + sidecar + assurance note per recipe
workloads/        hello, shell, isolated cargo, and the Stage-II constructor
bench/            judgment/transition benchmarks, perf rigs, append-only results/
tools/            blobpack, build, kloc budget, inventory, ci
notes/            the operator's ledgers and assurance manifests
tests/            unittest suite (no third-party dependencies)
```

`harness/verbs/` is backend-agnostic on purpose: the same core eight verbs drive
QEMU's gdbstub at M0 and the real gate from M1 on; the four Stage-II transition
verbs advertise themselves only on capable backends. The M0 rig is never thrown
away — it is the permanent workshop (DESIGN §5.3).

## Prerequisites

- Python 3.13+ (standard library only — there is nothing to `pip install`)
- `qemu-system-riscv64` ≥ 8 (`-M virt`)
- For building the gate, recipes and workloads: `rustup target add riscv64imac-unknown-none-elf`
  and `cargo install cargo-binutils`
- For checking the M5 mechanism proofs: Lean 4 via `elan` (`lake build` in
  `formal/`; the exact toolchain is pinned)
- For rebuilding the M2 Linux baseline: Clang with RISC-V code generation,
  `rust-lld`, and `dpkg-deb`; its kernel inputs are pinned and fetched on demand

If you have no root, QEMU can be installed under `~/.local` without touching the system —
see `tools/install-qemu.sh`.

## Running

```sh
./mx test                 # the whole suite
./mx build                # gate + recipes + workloads -> build/
(cd formal && lake build) # executable M5 mechanism model and proofs
./mx demo m0              # M0 exit criterion: poke and run `hello` purely through verbs
./mx demo m1              # M1 exit criterion: real gate, uart-echo reflex, watchdog comeback
./mx bench judgment       # planner0 control arm vs. the mind, per DESIGN §14 M0
./mx bench transition --workdir /tmp/m5  # on-machine handoff/rollback timing
python3 tools/prepare_beaglev_fire_image.py --base /path/to/sdcard.img \
  --output run/beaglev-fire-maxwell.img
                          # validate GPT + payload, create a flashable regular file
./mx bench metal-preflight --backend serial:path=/dev/ttyUSB0,baud=115200 \
  --workdir run/beaglev-preflight
                          # read-only first physical acceptance, start before reset
./mx bench metal-iopmp --backend serial:path=/dev/ttyUSB0,baud=115200 \
  --workdir run/beaglev-iopmp
                          # first mutating probe: disabled write/read/restore only
python3 -m bench.m2_compare --workdir /tmp/m2 --ledger /tmp/m2-ledger.json
                          # controlled Maxwell/Linux M2 comparison
./mx replay <transcript>  # re-execute a transcript and diff the results
./mx verb peek 0x80000000 32     # drive the machine by hand: the degenerate operator
./mx mcp                  # serve the verb set to an agent over MCP (stdio)
./mx kloc                 # gate budget, red/green
```

Every one of those writes a transcript. Transcripts that back a claim in `bench/results/` are
committed with it; the rest are scratch.

The image preparer writes neither the base image nor a block device. It validates
both GPT CRCs, requires exactly one HSS boot partition, verifies the pinned HSS
payload manifest and header CRC, replaces only that partition in a new image,
zeroes its unused tail, and emits hashes in a preparation manifest. See the
[target dossier](gate/targets/beaglev-fire.md#boot-media-and-cold-boot) before
flashing.

For a first physical BeagleV-Fire boot, start the listener before cold-resetting
the board so it cannot miss the one-shot `HELLO`:

```sh
./mx hello --backend serial:path=/dev/ttyUSB0,baud=115200,timeout=30 \
  --workdir run/beaglev-first
```

The physical backend intentionally does not advertise `reset`: until a reset
line is wired, power control remains an explicit operator action rather than a
fiction in the harness.

## The one thing to understand

There is no kernel here to read. `gate/` is an actuator: it executes verbs and forwards events, and
it never chooses among alternatives. Everything that a normal OS would decide — scheduling, memory
layout, what a file is, whether this program may talk to that device — is decided by an operator
holding a transcript and a ledger, and installed as ordinary code. If you find a policy inside
`gate/`, that is a bug against `DESIGN.md` §9, and it is the most interesting kind of bug this
project can have.
