# interactive

`interactive` is POSITRON's candidate initial working state. It boots into a
usable command connection while keeping the machine's roles explicit:

```text
hart 0  gate             recovery, audit port, watchdog
hart 1  virtio-net       sole NIC owner and IRQ reflex
hart 2  terminal-stream  TCP state and bounded byte-stream reflex
hart 3  application      stream-shell by default
```

The shell is not the kernel. It is the first replaceable application satisfying
the four-word application config contract in [`world.json`](world.json). The
gate knows none of this composition, and the app knows neither TCP nor virtio.
That makes the world a useful base for an agent: it can replace its command
surface or a reflex without first having to recreate connectivity from raw
device registers.

Run it:

```sh
./positron build
./positron world interactive
```

The command starts QEMU, installs the world through transcribed gate verbs, and
connects the current terminal to TCP port 2323 on the guest's raw emulated
Ethernet cable. Type `help`; press Ctrl-] to return to the host. For a
non-interactive acceptance run:

```sh
./positron world interactive --command id --command uptime \
  --workdir run/interactive
```

Each run writes a transcript, resolved deployment manifest, and verdict in its
work directory.

## Reading the verdict

`verdict.json` scores each claim as a *term* with an outcome and the evidence
it was scored from. The scoring is `harness/worlds/interactive_verdict.py`:
pure functions over recorded data, tested in
`tests/test_interactive_world.py` without a machine.

| outcome | meaning |
|---|---|
| `pass` | the recorded evidence shows the claim |
| `fail` | the recorded evidence contradicts it |
| `unknown` | the evidence needed to decide is missing; never counted as a pass |
| `no fault induced` | the repair term only: nothing was broken, so nothing was repaired |

`ok` is true only when every required term is `pass`. `checks` keeps the older
`name -> bool` shape and is true only for `pass`; `unknown` lists the terms
that could not be measured. Each term has a passing control, a counterexample
that flips it and a missing-evidence case in the test suite.

### What "no operator intervention" covers

The term `no operator intervention during interaction` reports two numbers,
because the port is never silent:

- **interventions**: records written to the transcript while the session was
  using the world. A verb the operator issued, or an event the gate surfaced
  to it, is a record.
- **keepalive reads**: `sysreg mhartid` reads the rig sends below the
  transcript so that the gate does not take the operator for gone. They are
  observations of a read-only register and are deliberately left out of the
  transcript, so they are counted from the rig's own counter. A rig with no
  counter is reported as `unknown`, not as zero.

The claim is therefore "zero interventions, N keepalive reads", and N matters.
The gate parks every hart when the operator is silent for its
unreachable-operator window: 100 watchdog ticks, 10 seconds at the default
period. **A session that is silent on the port for longer than that window
depends on keepalive reads for its data path**, NIC and TCP reflexes included.
Measured on 2026-12-16 in QEMU: after 12.5 silent seconds the shell answered
when the keepalive ran, and stopped answering when it did not
(`InteractiveWorldLiveTests` keeps both cases). The verdict states which
situation a run was in under `interaction.keepalive_dependency`:

| status | meaning |
|---|---|
| `required` | no transcribed traffic for longer than the window; the keepalive reads kept the world alive |
| `not exercised` | the interaction was shorter than the window, so the run does not show the data path outliving a silent port |
| `not isolated` | transcribed traffic also kept the port alive |
| `unknown` | the interaction's length or the window was not recorded |

So the interrupt and TCP paths need no operator *decision*. They do need an
operator that is still there.

## What is trusted

This candidate has no process isolation. The three S-mode cargo components
share flat physical RAM and therefore must be treated as one trusted world.
The gate remains protected in M-mode and can reclaim the harts. The separation
between components is a protocol/design boundary today, ready to become a PMP
or hardware cell boundary later; it is not yet a security boundary.

## Why this is a candidate kernel

It is a useful set of installed reflexes, but not a conventional kernel:

- device interrupts continue without operator decisions;
- TCP progress and application I/O continue without operator intervention,
  for as long as the gate still hears from the operator (see
  [Reading the verdict](#reading-the-verdict));
- buffers are bounded and their ownership is inspectable;
- a person can use the machine;
- every part above the gate is replaceable cargo.

The next serious graphical application target is described in
[`DOOM.md`](DOOM.md).
