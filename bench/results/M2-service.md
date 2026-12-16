# M2 auditable-service checkpoint

Date: 2026-07-30

This is the completed operator-flow, commit-discipline, and inventory portion
of M2. It is not the M2 exit claim: the Linux latency/CPU comparison remains
open.

## Follow-up on 17 December 2026

In a separate [pair of 100 Hz QEMU runs](m2-service/renewal-d1bf4fb/lease.json),
the silent window produced 1,007 exact replies before timing out. With
five counted host reads the same client completed all 1,500 in 14.99 s.
Run `python3 -m bench.m2_lease` after building. The sustained run consumed
44.42 QEMU CPU seconds. [Lease accounting](../../workloads/http/README.md#keep-a-long-client-run-alive)
does not solve busy polling or survival after host loss.

## Result

`bench/m2_service.py` built one machine through the real gate and left the
complete evidence in `bench/results/m2-service/` and
`notes/m2-service/ledger.json`.

| property | observed |
|---|---|
| service response | exact static HTTP 200 |
| operator commands during request | `0` |
| driver RX / TX frames | `5 / 4` |
| driver drops / malformed rings | `0 / 0` |
| HTTP requests / responses / connections | `1 / 1 / 1` |
| RX ring producer / consumer | `5 / 5` |
| TX ring producer / consumer | `4 / 4` |
| irreversible network commits | `0, 1, 2, 3` |
| driver / HTTP `satp` | `0 / 0` |
| surfaced traps or IRQs | none |
| ledger audit / transcript cross-check | clean / clean |
| abstraction inventory | `{ethernet-ring-v1, http-wiring, uart, virtio-net-reflex}` |
| inventory intent/history gap | none |

The measured request latency in this one-request evidence run was 44.324 ms.
It is recorded only to identify the run; it is not a performance result.

## What the transcript establishes

The operator:

1. received `hello` and read the DTB;
2. discovered the NIC from machine facts;
3. parsed and loaded the virtio-net and HTTP ELFs;
4. initialized every byte of both 16,448-byte Ethernet rings;
5. supplied all device, queue, buffer, ring, clock, address, and stack facts;
6. routed and narrowed the PLIC source to the sole NIC owner;
7. ran the HTTP and NIC cargo on separate S-mode harts;
8. issued no command while the raw peer performed ARP, TCP, and HTTP; and
9. read back ring, workload, and `satp` evidence after the window.

The transcript header ties the run to commit `c7828b3`.

## Commit discipline

`network` is declared irreversible. Its commit path is
`reflex:virtio-net/ethernet-ring-v1`: TX publication uses the ring producer
sequence as its unique marker, and the driver contains malformed entries before
DMA. The four observed egress frames have ledger commits `0..3`, exactly
matching the drained TX ring and driver count.

This is tested/guarded assurance, not proof. It assumes coherent memory honors
the Acquire/Release protocol and that the virtio model consumes each avail
sequence at most once.

## Inventory honesty

Semantic transcript notes do not name components by fiat.
`tools/inventory.py` accepts each name only after checking its successful
pokes, entered addresses, direct route, or session backend. Both independent
views produce:

```text
{ethernet-ring-v1, http-wiring, uart, virtio-net-reflex}
```

There are no rejected inventory notes and no intent/history gap.
