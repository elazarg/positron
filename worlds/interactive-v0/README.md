# interactive-v0

`interactive-v0` is POSITRON's candidate initial working state. It boots into a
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
  --workdir run/interactive-v0
```

Each run writes a transcript, resolved deployment manifest, and verdict in its
work directory.

## What is trusted

This candidate has no process isolation. The three S-mode cargo components
share flat physical RAM and therefore must be treated as one trusted world.
The gate remains protected in M-mode and can reclaim the harts. The separation
between components is a protocol/design boundary today, ready to become a PMP
or hardware cell boundary later; it is not yet a security boundary.

## Why this is a candidate kernel

It is a useful set of installed reflexes, but not a conventional kernel:

- device interrupts continue without operator decisions;
- TCP progress and application I/O continue without gate commands;
- buffers are bounded and their ownership is inspectable;
- a person can use the machine;
- every part above the gate is replaceable cargo.

The next serious graphical application target is described in
[`DOOM.md`](DOOM.md).
