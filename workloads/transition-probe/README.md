# transition-probe — on-machine M5 timing instrument

This position-independent S-mode loop exists only to measure transition
mechanism. It publishes `time` continuously into a descriptor-v3 shared cell.
On successor entry it records the gap since the predecessor's final
publication, then becomes the publisher for the next handoff.

The M5 benchmark copies the same flat image between two 64 KiB cells. No host
polling interval appears in the successful-handoff sample: it is a difference
between two guest `time` CSR reads around gate parking, hashing, PMP transfer,
and successor entry. The shared record also tracks the largest gap observed
when a failed candidate times out and the exact predecessor context resumes.
An arm/seen handshake lets the host reset that maximum before each measured
attempt without racing the publishing loop.
