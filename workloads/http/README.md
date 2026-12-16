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

## Keep a long client run alive

The gate parks every hart after 100 watchdog ticks without an operator
frame. At the default period that is ten seconds. Ethernet requests
from clients do not renew that lease. By default
[`bench.m2_service`](../../bench/m2_service.py) stays silent throughout the
measured window, as required for the original specialization comparison.
Use `--sustain` for longer sessions or pass `sustain=True` to `run`.

```sh
./positron build
python3 -m bench.m2_service --workdir build/http-renew/run --ledger build/http-renew/ledger.json --requests 2000 --sustain
python3 -m bench.m2_lease
python3 -m unittest tests.test_m2_service
```

Choose a fresh work directory. During the measured window only, the
[gate port](../../harness/rig/gateport.py) polls independently of the client
and renews with a read of `mhartid` about every 2.5 seconds. A short run
may finish before the first renewal. Each read counts as an operator
command. The transcript records one summary note. The verdict includes
sent, answered, unanswered and outstanding reads under `lease`. An
unanswered or outstanding read fails the sustained verdict. Warmup still
runs without renewals. Losing the host still triggers the gate's backstop.

The [paired check](../../bench/m2_lease.py) starts two fresh QEMU guests
with the same images, 20 warmups and 1,500 requests scheduled 10 ms apart.
In [one unscored pair](../../bench/results/m2-service/renewal-d1bf4fb/lease.json), the silent
client got 1,007 exact replies before the next request timed out. With
renewals, all 1,500 replies matched and the ledger and transcript checks
passed. The gate answered all five reads. QEMU consumed 44.42 CPU seconds
in 14.99 seconds of elapsed time. These are unpinned emulator runs, separate
from the [scored comparison](../../bench/results/SPECIALIZATION-v1.md).

The lease experiment leaves the guest's CPU cost open. Both the HTTP hart
and NIC owner poll [shared rings](../../recipes/virtio-net/RING.md). A
published ring entry does not itself raise an interrupt. Sleeping on an
empty ring would need wakeups in both directions, a check against lost
wakeups during handoff and a deadline for TCP timers.

## Limits and assurance

One TCP connection at a time, static IPv4 configuration, no gateway, TLS, DNS,
or dynamic content. This is enough to measure the M2 transport boundary, not a
general web server and not yet a shell.

Assurance is **tested**. `smoltcp` 0.13.1 is pinned under its 0BSD license; its
TCP state machine is third-party reviewed cargo, not part of POSITRON's trusted
gate.
