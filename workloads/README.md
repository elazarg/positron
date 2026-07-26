# workloads — programs the operator chose to run

A **workload** is a program that exists on a Maxwell machine because the mind
decided to put it there. That is the entire definition. There is no process, no
address space, no loader, no entry ABI, no manifest the machine checks — a
workload is bytes at a physical address plus a pc the operator started a hart
on, and the platform imposes nothing else (DESIGN.md §9.9: no mandatory
admission ontology).

These three exist to make the milestones falsifiable:

| workload | what it proves | milestone |
|---|---|---|
| [`hello`](hello/) | the control loop closes: poke, run, observe | M0 exit |
| [`crash`](crash/) | a fault is a conversation: diagnose from `mcause`/`mtval`/`mepc`, repair, resume | M0 judgment task T2 |
| [`hostile-spin`](hostile-spin/) | the operator can always take the machine back | M1 exit |

## What a workload may assume

Almost nothing, and deliberately so.

* **No syscalls.** There is no call into the gate; the gate has no on-machine
  clients (DESIGN.md §4). A workload that wants a service talks to a reflex or a
  shared-memory ring the operator wired for it, or it drives a device itself.
  These three drive the 16550 directly, because at M0 nothing else exists.
* **No loader.** Nothing relocated the image, zeroed `.bss`, or set up a stack.
  Each workload does its own `.bss` zeroing and takes its stack from a region
  `link.ld` carved past the end of the image.
* **No boot protocol.** They read `mhartid` instead of trusting `a0`/`a1`,
  because at M1 the *gate* starts them and promises nothing about registers.
* **Only the harts it was given.** Every hart arrives at the entry point on a
  `-kernel` boot; the non-boot ones park in `wfi` immediately. Taking a hart
  nobody delegated is the workload deciding policy, which is not its job.

## Anatomy

```
workloads/<name>/
├── Cargo.toml           # a standalone crate: no deps, no build script, no runtime
├── Cargo.lock           # cargo writes it; it lists exactly one package — itself
├── .cargo/config.toml   # target triple + `-Tlink.ld`, so `cargo build` alone works
├── link.ld              # ENTRY(_start), image at 0x8000_0000, 4 KiB stack per hart
├── src/main.rs          # `#![no_std] #![no_main]`, entry in `.text.start`
├── README.md            # what it proves, and what it was observed to do
└── <name>.json          # the sidecar — generated, committed
```

Build everything, or one thing:

```sh
python3 tools/build.py
python3 tools/build.py hello
```

which emits `build/workloads/<name>.elf`, `<name>.bin` (the flat image) and
refreshes `workloads/<name>/<name>.json`. Nothing else in the source tree is
touched. `build/` is not committed; the sidecar is.

Each workload is its own crate rather than one crate with three binaries or a
shared "workload runtime" library. The cost is a duplicated eight-line UART
helper; the benefit is that every workload can be read, rebuilt, diffed and
handed to someone in isolation, and that there is no mandatory anything in the
middle. That is the same trade the whole system makes.

## Why the sidecar is cargo, not a kernel format

`hello.json` looks like a program header, and it is important that it is not
one.

A kernel format — ELF as Linux consumes it, PE, a boot protocol's zero page — is
a *contract the machine enforces*. There is code inside the kernel that parses
it, and every program must satisfy it to run at all. It is mandatory, it is
versioned forever, and it is a parser in the trusted base.

The sidecar is the opposite of all four:

* **Nothing on the machine reads it.** The gate never parses anything but port
  frames; there is no loader. The sidecar is read by the *mind*, on the other
  side of the wire, which then issues plain `poke` and `run` verbs. Whatever it
  contains costs the trusted base zero bytes.
* **It is descriptive, not prescriptive.** It says "this image was linked to
  load at 0x8000_0000 and its entry is `_start`". The operator is free to
  disagree: `hostile-spin` is normally started at `_s_start` in S-mode, which is
  neither the `entry` nor the `priv` its sidecar records. Nothing rejects that,
  because nothing checks.
* **It is optional.** A workload may arrive naked — a binary and a sentence of
  intent (DESIGN.md §5.3). What assurance to demand is the operator's judgment,
  priced per obligation. The sidecar is the operator's own note about something
  it decided to carry, of the same kind as a ledger in `notes/`.
* **It is for humans first.** JSON, sorted keys, readable numbers, committed
  beside the source so a change in load address or a change in the image's
  `sha256` shows up in a diff and has to be explained.

That is what DESIGN.md §5.2 means by *recipes: cargo, not kernel*. The corpus of
things the operator can install — workloads, drivers, reflexes, allocators — is
the operator's education, versioned with the mind, carried onto the machine one
logged decision at a time. Cargo travels with the ship and can be left in port.
A kernel format is welded to the hull.

## Toolchain

`rustc` 1.93.1, target `riscv64imac-unknown-none-elf`, release profile with
`panic = "abort"`, `lto = true`, `codegen-units = 1` and symbols kept.
Verified on QEMU 10.1.0, `-M virt -m 1024 -smp 4 -bios none`. Each sidecar
carries the `sha256` of the flat image and of the ELF it came from, so a rebuild
that changes either is visible without re-reading the code.
