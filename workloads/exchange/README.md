# Exchange — in-place processing of shared frames

[Results and limitations](../../bench/results/EXCHANGE-v0.md) ·
[Controller](../../bench/exchange.py) · [Automatic trials](../../bench/exchange_trials.py)

## Try a handoff

Run from the project root with the usual Rust toolchain and QEMU.

```sh
./positron build gate exchange exchange-planner exchange-lanes
./positron bench exchange --live --tangled
```

In another terminal, run `./positron dashboard --open` to follow the
[machine map and controller history](../../harness/dashboard/README.md).
Type `say Checking the new worker` at the Exchange prompt to publish a
message to the browser. Messages remain in the recording.

The guest is already producing and checking frames when the prompt
appears. The challenge is to free one spare 16 KiB buffer while keeping
the results correct. Type a command at `exchange>` and read the response
before moving on. Press Enter at any point to see the current frame count.

| Type | What to look for |
|---|---|
| `watch` | The stream runs while the local controller stays quiet for half a second. |
| `reclaim` | The controller refuses to take a buffer the stream still needs. |
| `plan` | A guest planner tries changing the order of writes. Shuffled inputs normally still need a full copy. |
| `replace` | A different worker is checked in separate memory. It saves one 256-byte column at a time. The old worker loses access to the stream and another job takes the spare buffer. |
| `watch` | Both counters increase. The second job rewrites the entire former buffer on every pass. |
| `tune` | The controller tests two stack placements and keeps the faster one. |
| `new mixed` | Start a fresh machine without leaving the console. Try `plan` and then `reclaim`. This time a new order should suffice. |
| `new easy` | This machine should be able to grant `reclaim` immediately. |
| `quit` | Check the final frame on the host, save the result and stop. |

Use `auto` at any point before the handoff to let the deterministic local
controller finish the job. It can trade throughput for memory. The
default controller waits a bounded time for plans, so a timeout could
cause an unnecessary replacement. Use `help` for all commands and `show`
to see the actual input pairs.

## Join a live session

The launcher starts no AI. The console accepts local commands through a
Unix socket in its private run directory. From another terminal, use the
exact command printed at startup, for example

```sh
./positron bench exchange --send run/exchange status
./positron bench exchange --send run/exchange plan
```

An external operator with workspace access can join this way during an
active chat turn. Keep the console running and share the printed path.
A paused chat cannot monitor the socket. Both terminals see the response.
Only the original terminal can start another trial or quit. The connection
path stays the same across `new` commands.

For custom guest code use `install ELF` to supply a planner or `replace ELF`
to supply a consumer. Use trusted replacement code. The shadow trial
checks one arbitrary frame per layout without access to live data.
A promoted consumer can write the live payload and control page. There is
no automatic rollback after promotion.

## Run or review a batch

The ordinary command narrates its decisions and exits. Add `--json` for
the previous machine-readable summary. Each run prints its recording
directory. It defaults to `run/exchange`. Repeating a command allocates
a numbered sibling such as `run/exchange-2` and preserves prior runs,
including interrupted ones. In a live session each `new` trial gets a
subdirectory. Use the actual printed directory for review or reuse.

```sh
./positron bench exchange --tangled --workdir run/new-worker --seed 887123
./positron bench exchange --explain run/new-worker
./positron bench exchange --reuse run/new-worker --tangled --seed 947631
./positron bench exchange --controls --seed 778
```

`--explain` reads a recording without starting a machine. In a saved JSON
summary the two numbers in each `quiet` field are readings before and
after a short hands-off interval. Subtract to get the number of controller
commands (`sequence`), complete buffer rewrites (`tenant`) and verified
frames (`stream`).

`--controls` exercises exclusive transfer, invalid schedules, a forbidden
write, recovery, a guest-only batch and a second batch using the resulting
orders. `--reuse` takes a completed live or automatic run. A cached order
must match the requested graph by content and pass the scratch check
again. The replacement can run new layouts when its recorded ELF hash
matches the local build. No executable path comes from the recording.
Reused batches finish at 2,048 frames.

## Supply new work

`--layouts FILE` accepts JSON containing one to eight layouts. Each layout
is an array of 32 pairs of input tile indices from 0 through 31. Entry
`d` describes the two inputs to output tile `d`. A tile is 64 little-endian
64-bit words. All reads refer to the initial input. The operator may change
how to achieve this relation without changing the output contract.

```text
out[d,j] = rotate_left(in[left,j], 11) XOR ((in[right,j] + d) mod 2^64)
```

The consumer first tries increasing and decreasing orders. The
[checker](src/plan.rs) counts remaining uses of original inputs. A write
to a tile that still has readers needs a saved copy. Each step reads both
operands of a word before saving or replacing the corresponding word, so
a slot can be recycled at its last read. A duplicate, out-of-range index,
third live slot or schedule with no improvement leaves the current plan
unchanged. The guest never uses the planner's memory as an executable plan.

## Native interfaces

Both extensions are static RV64 ELFs linked at `0x80420000`. The initial
producer and consumer execute the same position-independent image from
separate 64 KiB cells. Each has a stack at its cell's upper edge.

| Region | Address | Access |
|---|---|---|
| Producer | `0x80400000` | Private to CPU 1 |
| Consumer | `0x80410000` | CPU 2, except the mailbox page |
| Mailbox | `0x80414000` | CPU 2 and an installed planner |
| Extension | `0x80420000` | CPU 3, 64 KiB for planning or 8 KiB for a replacement |
| Control | `0x80800000` | Producer and consumer |
| Frame | `0x80804000` | Producer and consumer, 16 KiB |
| Snapshot | `0x80900000` | Original consumer until reassigned, 16 KiB |
| Shadow control and frame | `0x80a00000`, `0x80a04000` | Candidate only during qualification |

A [planner](../../recipes/exchange-planner/src/main.rs) receives the mailbox
in `a0`, layout count in `a1` and revision in `a2`. It runs in supervisor mode
and receives no frame grant. Each layout starts at byte `64*k`, as 32 pairs
of bytes. To propose a permutation, write its 32 bytes at `1024 + 40*k + 8`
and release-store the 64-bit revision at `1024 + 40*k`. The reader validates
a private copy even if the writer changes the mailbox again.

A [replacement](../../recipes/exchange-lanes/src/main.rs) runs in user mode
with translation disabled. Its code must fit below byte 3072 for both stack
placements. It receives the control page in `a0` and frame in `a1`. Byte
offsets 0, 8 and 40 hold the 64-bit request, completed ticket and layout
count. The catalog starts at byte 80. Start from the current completion
ticket. Acquire the next request, process layout `(ticket - 1) % count`,
and release-store that ticket to the completion word. No other control
fields may change. The endpoints cooperate during ordinary streaming.
The exclusive control exercises physical revocation for every change of
owner. These jobs have no device grants.
