# batch — a device-free CPU load with observable progress

`batch` repeatedly reduces a deterministic integer stream and publishes a
two-word `{epochs, reduction}` progress record after every epoch. Its entire
negotiated interface is four entry registers:

| register | meaning |
|---|---|
| `a0` | progress address (16 writable bytes) |
| `a1` | iterations per epoch; zero selects 100,000 |
| `a2` | initial 64-bit state |
| `sp` | stack top |

The stream is deliberately unimportant; sustained independent work and a
machine-readable progress boundary are the useful properties. The M3 society
run uses it to prove that a trusted batch job continues advancing while HTTP,
a NIC reflex, and a separate PMP-confined job occupy the other harts. M4 can
reuse the same cargo when a batch job arrives during a service workload.

It owns no device, interrupt, external channel, page table, or gate call. Its
progress stores are the only effect. Arithmetic correctness is not an
assurance claim; liveness is tested by observing two increasing epoch values.
