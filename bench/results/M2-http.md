# M2 HTTP transport checkpoint

Date: 2026-07-30

This is an intermediate M2 result, not the M2 exit claim. The end-to-end
operator ledger and inventory were subsequently completed in
`M2-service.md`; the latency/CPU comparison with Linux remains open.

## Claim

A separately installed S-mode workload can own ARP, IPv4, TCP, and static HTTP
policy while a different S-mode recipe solely owns the virtio-net device.
After installation, a peer completes ARP, a TCP handshake, and an HTTP request
without any gate or operator call on the packet path.

## Installed composition

```text
host peer ↔ virtio-net ↔ recipes/virtio-net (hart 1)
                              ↕ Ethernet ring v1
                         workloads/http (hart 2)
```

- `recipes/virtio-net`: 1,528-byte installed blob.
- `workloads/http`: 21,688-byte installed blob.
- HTTP includes pinned `smoltcp` 0.13.1 with default features disabled and only
  Ethernet, IPv4, TCP, and bounded storage selected.
- One 2,048-byte TCP RX buffer, one 2,048-byte TCP TX buffer, one 512-byte
  request buffer, one connection, and no allocator.
- Gate remains 1,801 lines against the 2,000-line Stage-I budget.

## Evidence

`tests/test_http.py` constructs the peer frames itself. Between its first ARP
request and final TCP acknowledgement it makes no Rig call. It asserts:

- the guest's ARP reply;
- TCP SYN/SYN-ACK/ACK;
- exact static HTTP status, headers, and body;
- driver RX/TX progress with no drops;
- one accepted connection, request, and response;
- no malformed ring observations or surfaced IRQ/trap events.

Build with `python3 tools/build.py virtio-net http` and run with
`python3 -m unittest -v tests.test_http`.

## Limits

Static IPv4, same-subnet peers, one TCP connection, no TLS, no DNS, no
application isolation, and busy polling. The point-to-point Ethernet rings make
this HTTP workload an alternative to another network consumer, not yet a
multi-service socket layer. Those are explicit composition choices for later
measurements, not hidden facilities in the gate.
