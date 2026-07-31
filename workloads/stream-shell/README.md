# Stream shell

`stream-shell` is the first application for the `interactive-v0` world. It
knows nothing about Ethernet, TCP, UART, virtio, interrupts, or the gate. Its
entire machine interface is:

- one bounded input byte ring;
- one bounded output byte ring;
- one read-only monotonic clock.

The terminal transport is a replaceable reflex in
[`recipes/terminal-stream`](../../recipes/terminal-stream/README.md). This
separation is the point of the workload: the program exercises a world
contract without inheriting a conventional kernel's device or socket API.

Commands are deliberately small: `help`, `id`, `echo`, and `uptime`. This is a
usable control surface and a porting foothold, not a claim that POSITRON needs
its own command language.
