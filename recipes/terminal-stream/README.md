# terminal-stream — TCP terminal bytes as bounded application rings

`terminal-stream` is the second reflex in the `interactive-v0` world. It owns no
device. It consumes the Ethernet rings provided by `virtio-net`, terminates one
heapless TCP connection, and exposes two bounded byte streams to one
application:

```text
human TCP ⇄ terminal-stream ⇄ {input byte ring, output byte ring} ⇄ app
```

The application knows no MAC address, IP address, TCP state, virtio descriptor,
interrupt, or gate verb. Its negotiated interface is exactly two
[`STREAM-RING-v1`](STREAM-RING.md) regions plus a monotonic clock address chosen
by the operator. The terminal reflex busy-polls because the current shared
memory contract has no wake primitive; this is explicit cargo behavior, not a
scheduler hidden in the gate.

The operator supplies both Ethernet rings, both stream rings, MAC, IPv4 prefix,
TCP port, monotonic counter address/frequency, and per-world TCP seed through
`CONFIG`. `STATS` reports readiness, failure, Ethernet RX/TX, malformed
Ethernet entries, bytes delivered in each direction, accepted connections, and
malformed stream state.

Limits: one IPv4 address, one TCP listener, one live connection, no TLS, no
authentication, no terminal interpretation, no reconnect semantics for
application state, and no sound/display protocol. A remote deployment must add
an authenticated transport or keep this endpoint behind a trusted local wire.

Assurance: **tested**. Bounds and SPSC sequencing are checked at runtime; the
implementation remains sovereign-recoverable, not proved.
