# interactive-v0 — first resident person-usable world

Date: 2026-07-31

Source: `c571cf7a6cda0b43f617469708d55972248deff3` (clean tree)

Evidence: [`interactive-v0/`](interactive-v0/)

## Result

**Pass. A resident shell is runnable now.**

The operator installed the declared four-hart world through ordinary gate
verbs, then issued no gate command while a raw Ethernet/TCP peer used the
resident application:

```text
POSITRON interactive-v0
Type 'help' for commands.
positron> help
help  id  echo TEXT  uptime
positron> id
POSITRON stream application; terminal transport is a reflex
positron> echo stupid but in control
stupid but in control
positron> uptime
3 seconds
positron>
```

Reproduce:

```sh
./positron build
./positron world interactive \
  --workdir run/interactive-v0-evidence \
  --command help \
  --command id \
  --command "echo stupid but in control" \
  --command uptime
```

> **Correction, 2026-12-16.** "Issued no gate command" and "operator commands
> during the application interaction: **0**" count *transcript records*. The
> rig also sends untranscribed keepalive reads (`sysreg mhartid`) so that the
> gate does not take the operator for gone, and the verdict of this run did
> not count them. For this run the missing number can be recovered and is
> zero: [`port.bin`](interactive-v0/port.bin) holds 69 frames sent to the
> gate, the transcript holds 70 commands (`hello` sends no frame), and none of
> the three `sysreg` frames reads `mhartid`. The interaction lasted under
> 20 ms (13.6 ms between the transcript's install note and its first closing
> observation), far inside the gate's 10-second unreachable-operator window,
> so this run does **not** show the data path outliving a silent port. It does
> not outlive one: measured on 2026-12-16 in QEMU, after 12.5 silent seconds
> the shell answered when keepalive reads ran and stopped answering when they
> did not (`tests.test_interactive_world.InteractiveWorldLiveTests`). Read the
> result as "no operator intervention, and no keepalive needed in a window
> that short", not as "the world runs without the gate hearing from an
> operator".
> The check `no gate command during interaction` in the recorded
> [`verdict.json`](interactive-v0/verdict.json) is left as it was written;
> current runs report `no operator intervention during interaction` with both
> counts and a statement of the dependency. See
> [`worlds/interactive/README.md`](../../worlds/interactive/README.md#reading-the-verdict).
> The numbers and recordings below are unchanged.

## Installed world

| hart | cargo | role | flat image |
|---:|---|---|---:|
| 0 | gate | constitutional port, recovery, watchdog | 40,992 B |
| 1 | `virtio-net` | sole NIC/IRQ owner | 3,320 B |
| 2 | `terminal-stream` | ARP/IPv4/TCP and byte-ring translation | 21,736 B |
| 3 | `stream-shell` | transport-independent application | 1,896 B |

The application config is four words: input ring, output ring, monotonic
counter, and counter frequency. It contains no smoltcp dependency and knows no
MAC, IP, TCP, virtio, PLIC, or gate operation. That separation is the result:
the first usable application exercises POSITRON's negotiated-world design
instead of merely recreating a monolithic native shell.

## Observed state

- operator commands during the application interaction: **0**;
- application input: producer = consumer = **46 bytes**;
- application output: producer = consumer = **226 bytes**;
- Ethernet RX: producer = consumer = **15 frames**;
- Ethernet TX: producer = consumer = **10 frames**;
- accepted TCP connections: **1**;
- component errors and malformed entries: **0**;
- `satp`: **0** on harts 1, 2, and 3;
- surfaced IRQs/traps: **0**;
- transcript structural problems: **0**.

All nine checks in [`verdict.json`](interactive-v0/verdict.json) pass. The
resolved [`world.json`](interactive-v0/world.json) records every image hash,
physical address, discovered NIC/IRQ, and the clean source identity. The full
repository suite passed **696/696**, every image built, the two new crates
passed `clippy -D warnings` directly from their crate directories, and
`formal/lake build` passed.

## Trust boundary and Doom

This is a candidate initial world, not yet a secure multi-principal kernel.
All three S-mode cargo components share physical memory (`satp=0`), so their
protocol separation is architectural and replaceable but not an isolation
boundary. The M-mode gate remains protected and can reclaim every hart.

Doom is feasible but does **not** run in this result. The byte terminal already
provides keys and time; the honest missing piece is an efficient bounded
320×200 pixel/frame contract, plus an operator-supplied immutable WAD region
and a small C runtime/allocator linked into the application. Sound can follow.
The concrete port edge and acceptance conditions are in
[`worlds/interactive/DOOM.md`](../../worlds/interactive/DOOM.md).
