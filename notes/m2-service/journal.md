# M2 service decisions

The deployed world is intentionally narrower than the DESIGN.md day-in-the-life
example: one HTTP network consumer, not concurrent HTTP and shell. The M2 exit
question is whether the resident data path is competitive; adding a service
multiplexer before that measurement would obscure the answer.

Hart 0 remains the gate. Hart 1 owns the virtio-net device, its queues and
buffers, both Ethernet rings, and the driver stack. Hart 2 owns the HTTP image
and stack. Hart 3 remains unclaimed. All cargo runs in S-mode with flat physical
addresses; the run reads `satp=0` on harts 1 and 2.

Network egress is irreversible. Ethernet ring v1 is the chosen commit path:
the workload publishes one TX sequence and the sole device owner validates and
consumes it before DMA. The evidence request emitted four frames, recorded as
commits 0 through 3. This guards uniqueness operationally but is not a proof of
the memory-ordering or virtio assumptions.

The network workload and driver are trusted cargo at M2. They are recoverable
by the gate but not isolated from one another. Isolation is deliberately
deferred to M3, where it is chosen per threat model rather than retrofitted
silently here.
