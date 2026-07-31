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
| **interactive-v0** (named four-hart world; resident transport-independent shell) | candidate, runnable |
| M7–M8 | not started |

Current gate: **3317/4000** lines of Rust and assembly.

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
  worlds/           reproducible compositions installed through ordinary verbs
gate/             the machine-side stub (Rust no_std + asm). Budgets: <2k Stage I, <4k Stage II
formal/           executable Lean mechanism models (`cd formal && lake build`)
recipes/          the operator's corpus: source + blob + sidecar + assurance note per recipe
workloads/        hello, shell, isolated cargo, and the Stage-II constructor
bench/            judgment/transition benchmarks, perf rigs, append-only results/
tools/            blobpack, build, kloc budget, inventory, ci
notes/            the operator's ledgers and assurance manifests
worlds/           named initial states and their negotiated contracts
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
- Optional, for the local-agent sovereignty experiment: a local `llama-cli`
  and GGUF model. They are external operator cargo, not project dependencies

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
./mx shell                # human operator shell on the real gate/QEMU backend
./mx console              # the same surface on the zero-gate puppet workshop
./mx world interactive    # install interactive-v0 and enter its resident shell
./mx world doom --iwad /path/to/freedoom1.wad
                          # run the Doom cargo with the operator-supplied IWAD
./mx world doom --iwad /path/to/freedoom1.wad --display /dev/fb0 --speaker
                          # opt into physical framebuffer + ALSA reflexes
./mx mcp                  # serve the verb set to an agent over MCP (stdio)
./mx bench local-agent experiment --workdir run/local-agent-trial \
  --llama-cli /path/to/llama-cli --model /path/to/model.gguf
                          # local model, real trap, restart, durable authority
./mx kloc                 # gate budget, red/green
```

Every one of those writes a transcript. Transcripts that back a claim in `bench/results/` are
committed with it; the rest are scratch.

### A resident shell you can use now

`./mx world interactive` boots a named four-hart initial world and connects
your terminal to an application running on the emulated machine. The path is:

```text
human ↔ raw Ethernet/TCP ↔ virtio-net reflex ↔ terminal-stream reflex
      ↔ bounded byte rings ↔ stream-shell application
```

The application does not contain a network stack or device driver. It receives
only two bounded stream rings and a monotonic clock; the TCP terminal and NIC
owner are independently replaceable cargo. The interaction continues with no
gate or operator verb on its data path. Type `help`, and press Ctrl-] to leave.
For a recorded non-interactive run:

```sh
./mx world interactive --workdir run/interactive-v0 \
  --command id --command uptime
```

For a Doom smoke acceptance (no interactive terminal required):

```sh
./mx world doom --iwad /path/to/freedoom1.wad --smoke-seconds 5 \
  --workdir run/doom-v0
```

The launcher writes `world.json`, `transcript.jsonl`, and `verdict.json` in the
work directory. The declared starting state and trust boundary are in
[`worlds/interactive-v0`](worlds/interactive-v0/); the concrete path to Doom is
in [`DOOM.md`](worlds/interactive-v0/DOOM.md), with the video/audio ABI in
[`media-v1`](protocols/media-v1.md). The first clean-source run and
its transcript are published in
[`INTERACTIVE-v0.md`](bench/results/INTERACTIVE-v0.md).

### The operator shell remains available

`./mx shell` is the POSITRON operator shell. It is intentionally outside the
machine: convenience does not become a hidden kernel ABI. `inspect`, `load`,
and `exec` parse ELF on the operator side, display the physical plan, and expand
into the same transcribed `poke`, `peek`, and `run` verbs available individually.
The gate still knows nothing about ELF, processes, commands, or files.

This is a complete live session:

```text
$ ./mx shell
positron> launch batch hart=1 entry=_batch_start a0=0x82000000 a1=1000 a2=1 sp=0x82100000
positron> events 0.4
positron> peek 0x82000000 16
positron> park 1
positron> quit
```

It builds ordinary freestanding Rust, verifies every loaded byte by reading it
back, enters the program in S-mode with the register contract you chose,
observes its changing progress record while it runs, and finally reclaims the
hart with its full register/CSR state. Use `inspect <path.elf>`, `symbols
<path.elf>`, and `exec <path.elf> ...` for your own statically linked RISC-V
ELF. An unrouted exception freezes rather than kills the program; `watch`,
`regs`, `peek`, `poke`, and `run` are the bare-metal debugger/recovery loop.

### A local agent can hold authority now

`./mx bench local-agent experiment ...` runs a model entirely from a local GGUF
through llama.cpp `--offline`. The model has no host shell and can issue only a
narrow set of POSITRON commands. A real workload fault wakes it; every selected
action is written to a hash-chained, fsynced journal before execution; a second
agent process resumes from that journal while the same QEMU machine remains
live. Result bytes, journal integrity, machine responsiveness, and the wire
transcript are independently verified.

This deliberately separates intelligence from sovereignty. Failing the repair
task says the model is not competent enough; successfully retaining bounded,
auditable machine authority says the control architecture works. The local
runtime and model are replaceable operator components, not a new gate service.
The first measured run did exactly that—task failure and sovereignty
`9/9`; see [`bench/results/LOCAL-AGENT-v0.md`](bench/results/LOCAL-AGENT-v0.md).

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
