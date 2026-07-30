# checksum — a device-free batch worker for a confined cell

`checksum` computes FNV-1a over a physical input buffer and publishes a
three-word `{digest, bytes, done}` result. Its entire negotiated interface is
four entry registers:

| register | meaning |
|---|---|
| `a0` | input address |
| `a1` | input length |
| `a2` | result address (24 writable bytes) |
| `sp` | stack top |

The worker has no syscall, gate call, device register, interrupt route, or
external channel. The M3 operator run loads the image, input, result, and stack
into one 64 KiB PMP cell and assigns one S-mode hart. This is ordinary batch
cargo rather than an isolation component: the same bytes could be run trusted
without a cell, while the deployment chooses to treat them as untrusted.

Assurance is deliberately split per obligation:

- Digest correctness is **tested**, using a host-computed digest over the exact
  input bytes. It is not proved.
- CPU memory confinement is **isolated** by the gate-installed PMP cell and its
  live in-range/out-of-range probe suite.
- Availability is not promised. Bad code or a hostile input length may make the
  job wait forever; the watchdog still lets the operator park it.
- PMP does not constrain DMA. The confined deployment assigns this job no
  device, queue, interrupt vector, or DMA-capable reflex.
