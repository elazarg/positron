# shell — a native command loop, not a kernel interface

This is POSITRON's first literal shell: connect to its operator-supplied TCP
port, receive `positron> `, type a line, and receive a result and another prompt.
It provides five deliberately bounded built-ins:

```text
help
id
echo <text>
uptime
exit
```

The shell owns no device. Like `http`, it contains a pinned, heapless `smoltcp`
configuration and consumes the two Ethernet rings supplied by
`recipes/virtio-net`. It has one connection, a 256-byte command line, fixed
socket buffers, and no allocator.

This first checkpoint is an **alternative** to `http` on the current
point-to-point ring pair. It proves that a human-facing interactive command
workload runs on the bare machine without making a shell, syscall table, or
console protocol part of the gate. Concurrent HTTP and shell will require an
explicit composition choice (a network-service recipe, Ethernet mux, or
additional NIC queue), not a hidden platform service.

It is also not BusyBox. BusyBox requires a useful Linux userspace ABI and
filesystem/device compatibility. Those can be carried later as replaceable
cargo or obtained immediately by running Linux as a guest; this shell is the
smaller native milestone.

The operator fills `CONFIG` with both ring bases, MAC, IPv4 address/prefix,
port, monotonic counter address/frequency, and a per-boot TCP seed, then runs
`_shell_start` in S-mode with a stack. `STATS` reports readiness, failures,
Ethernet traffic, malformed ring entries, commands, responses, and accepted
connections.
