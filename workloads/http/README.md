# http — one heapless TCP service over Ethernet rings

This workload installs `smoltcp` as cargo, selecting only Ethernet, IPv4, and
one TCP socket. It listens on an operator-supplied address and port and returns:

```text
HTTP/1.1 200 OK

hello from positron
```

The NIC driver remains the only virtqueue/MMIO owner. `http` sees the same
bounded ring-v1 Ethernet interface as `ether-echo`; it supplies its own ARP,
IPv4, TCP, and HTTP policy. All socket, request, and response storage is fixed at
build time or on its assigned stack. There is no allocator.

The operator fills `CONFIG` with the two ring bases, MAC, IPv4 address/prefix,
port, monotonic counter address/frequency, and a per-boot TCP random seed, then
runs `_http_start` in S-mode with a stack. `STATS` reports readiness, failures,
Ethernet frames, malformed ring entries, completed requests/responses, and
accepted connections.

## Limits and assurance

One TCP connection at a time, static IPv4 configuration, no gateway, TLS, DNS,
or dynamic content. This is enough to measure the M2 transport boundary, not a
general web server and not yet a shell.

Assurance is **tested**. `smoltcp` 0.13.1 is pinned under its 0BSD license; its
TCP state machine is third-party reviewed cargo, not part of POSITRON's trusted
gate.
