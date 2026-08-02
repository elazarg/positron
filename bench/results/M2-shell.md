# M2 native-shell checkpoint

Date: 2026-07-30

This checkpoint means “shell runnable” literally but narrowly. It does not
claim BusyBox/POSIX compatibility or complete the M2 performance exit.

## Claim

A host can connect to a command interpreter running as an ordinary S-mode
workload, receive a prompt, execute more than one command on the same TCP
connection, and receive the results. No packet or command crosses the gate or
requires an operator call after installation.

The observed session is:

```text
POSITRON native shell
Type 'help' for commands.
positron> id
positron native shell; no kernel ABI
positron> echo embodied and awake
embodied and awake
positron>
```

## Installed composition

```text
raw host peer ↔ virtio-net ↔ recipes/virtio-net (hart 1)
                                 ↕ Ethernet ring v1
                            workloads/shell (hart 2)
```

- `recipes/virtio-net`: 1,528-byte installed blob.
- `workloads/shell`: 22,696-byte installed blob.
- Pinned `smoltcp` 0.13.1; Ethernet, IPv4, one TCP socket, bounded storage.
- One 256-byte command line and five built-ins: `help`, `id`, `echo`, `uptime`,
  and `exit`.
- No allocator, syscall, page table, on-machine loader, or gate change.
- Gate remains 1,801 lines against its 2,000-line Stage-I budget.

## Evidence

`tests/test_shell.py` performs ARP and the TCP handshake, asserts the greeting
and prompt, executes `id`, then executes `echo embodied and awake` on the same
connection. Between its first ARP request and the second command result it
makes no Rig call. Driver and shell counters must agree on progress, with no
driver drop, malformed ring entry, or surfaced trap.

Build and run the live checkpoint:

```sh
python3 tools/build.py virtio-net shell
python3 -m unittest -v tests.test_shell
```

## What “not BusyBox” means

This shell dispatches a bounded native vocabulary; it does not launch ELF
programs and offers no Linux process, file, pipe, signal, or device ABI.
BusyBox becomes useful when POSITRON can either:

1. install a per-workload Linux-ABI compatibility recipe around selected
   applets (planned after isolation in M3); or
2. run a complete Linux guest as legacy cargo (planned with virtualization in
   M5–M6).

The current shell is the proof that interactive bare-metal control need not
wait for either compatibility layer.

## Limits

The shell is a raw-wire acceptance target today, not yet exposed by a
user-friendly `nc` demo. It is an alternative to HTTP on the current
point-to-point ring pair, has one connection, trusts its flat physical address
space, and busy-polls. Concurrent services and a human-facing launcher are the
next composition/operator-flow work, not hidden gate facilities.
