# workloads — programs the operator chose to run

A **workload** is a program that exists on a POSITRON machine because the mind
decided to put it there. That is the entire definition. There is no process, no
address space, no loader, no entry ABI, no manifest the machine checks — a
workload is bytes at a physical address plus a pc the operator started a hart
on, and the platform imposes nothing else (DESIGN.md §9.9: no mandatory
admission ontology).

These workloads exist to make the milestones falsifiable:

| workload | what it proves | milestone |
|---|---|---|
| [`hello`](hello/) | the control loop closes: poke, run, observe | M0 exit |
| [`crash`](crash/) | a fault is a conversation: diagnose from `mcause`/`mtval`/`mepc`, repair, resume | M0 judgment task T2 |
| [`hostile-spin`](hostile-spin/) | the operator can always take the machine back | M1 exit |
| [`ether-echo`](ether-echo/) | device ownership and Ethernet policy can live on different harts behind a bounded ring | M2 |
| [`http`](http/) | ARP, IPv4, TCP, and static HTTP can be ordinary heapless cargo with no steady-state mind calls | M2 |
| [`shell`](shell/) | a host can receive a prompt and execute native commands without turning the gate into a syscall layer | M2 |
| [`stream-shell`](stream-shell/) | an interactive program can be independent of its TCP and NIC reflexes, using only bounded byte rings and a clock | interactive |
| [`checksum`](checksum/) | an ordinary batch job can run with one hardware-confined RAM cell and no device authority | M3 |
| [`batch`](batch/) | independent CPU work keeps making observable progress while the rest of the machine remains live | M3/M4 |
| [`probe-repair`](probe-repair/) | two plausible repairs can be tried against revocable RAM behavior before one is committed | M4 |
| [`reflex-lab`](reflex-lab/) | an operator on a confined hart can learn an interrupt model, rehearse and repair RV64I code, then submit the tested bytes for an independent trial | experiment |
| [`constructor0`](constructor0/) | ordinary S-mode cargo can build, seal, and enter a successor world through the one non-returning transition aperture | M5 |

## What a workload may assume

Almost nothing, and deliberately so.

* **No service syscalls.** Stage-I workloads never call into the gate. A
  workload that wants a service talks to a reflex or a shared-memory ring the
  operator wired for it, or it drives a device itself. The M0 workloads drive
  the 16550 directly; `ether-echo`, `http`, and `shell` instead use the exact
  two-ring contract the operator wired. `stream-shell` is narrower still: TCP
  lives in a separate terminal reflex and its only live contracts are two byte
  rings and a clock. Stage II adds exactly one exception:
  `constructor0` may consume a prepared capability through the non-returning
  local `become` entry. It offers no operation except whole-world replacement;
  every ordinary `ecall` still freezes.
* **No loader on the machine.** For direct M0 boot, a workload initializes its
  own state. Under the gate, the mind's ELF load plan explicitly writes `.bss`,
  chooses a stack, and sets the entry registers.
* **No boot protocol.** Direct-boot workloads read `mhartid` rather than trusting
  `a0`/`a1`; later workloads document the register and memory wiring they expect.
* **Only the harts it was given.** Direct-boot images park unwanted reset harts;
  gate-loaded images start only on the hart named by the operator.

## Anatomy

```
workloads/<name>/
├── Cargo.toml           # a standalone crate: no deps, no build script, no runtime
├── Cargo.lock           # cargo writes it; it lists exactly one package — itself
├── .cargo/config.toml   # target triple + `-Tlink.ld`, so `cargo build` alone works
├── link.ld              # fixed, operator-visible physical layout and entry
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

Each workload is its own crate rather than one crate with several binaries or a
shared runtime library. Small helpers and negotiated protocol constants may be
duplicated; the benefit is that every workload can be read, rebuilt, diffed and
handed to someone in isolation, with no mandatory layer in the middle. Live
tests guard shared contracts such as `virtio-net/RING.md` against drift.

## What the operator checks at load time

`ElfImage.from_file` checks project ELFs in `build/gate/`,
`build/workloads/` and `build/recipes/` against the JSON beside their
source. The check covers target identity, both ELF and flat SHA-256
digests, flat size, load address and linked entry. QEMU launch also
checks a project kernel, including a flat binary's size and digest. A
missing or stale manifest stops the load. Rebuild the named target
before retrying. These checks detect stale artifacts in a trusted
checkout. They do not authenticate files or lock a path while QEMU opens it.

Several workloads intentionally link to the same addresses for use in
different worlds. For one deployment, use the complete set of images.

```python
from harness.elf import ElfImage

driver = ElfImage.from_file("build/recipes/virtio-net.elf")
service = ElfImage.from_file("build/workloads/http.elf")
for address, data in ElfImage.combined_load_plan(driver, service):
    rig.poke_chunked(address, data)
```

The combined plan checks all physical `PT_LOAD` spans, including zeroed
`.bss`, before emitting a single write. The caller still places relocation
destinations, stacks and shared buffers. Subsequent replacements are
separate deployments. Run `python3 -m unittest tests.test_elf` for the
stale-image, overlap and adjacency cases.

## The sidecar belongs to the operator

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
  neither the `entry` nor the `priv` its sidecar records. The operator chooses
  the launch state after checking that the build matches the manifest.
* **External workloads can omit it.** A workload may arrive as a binary and a sentence of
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
