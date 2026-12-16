# Record store

`record-store` replaces the shell on hart 3 of the
[`records` world](../../worlds/records/README.md). It keeps bounded, immutable
records on a virtio block device that it alone drives, and answers one client
over the same two [stream rings](../../recipes/terminal-stream/STREAM-RING.md)
the shell used. It knows nothing about Ethernet, TCP, interrupts or the gate.

## Requests

A frame is a 16-byte header, a body of at most 1,040 bytes and a CRC-32.
Frames are reassembled from the byte stream. A header that declares a longer
body is answered `too-large` and that many bytes are discarded.

| Request | Body | Answer |
|---|---|---|
| put | 16-byte id, 0 to 1,024 bytes | a receipt: id, sequence, store id, length, SHA-256 |
| get | 16-byte id | the receipt and the exact bytes |
| stat | none | store id, boot id, state flags, negotiated features, slots, tail, committed, anomalies |

A put of an id that is already stored returns the original receipt as
`duplicate` when the bytes match and `conflict` when they differ. Neither
writes to the disk.

## The write path

1. Write the record: header with checksum, SHA-256 of the bytes, the bytes.
2. Flush.
3. Write the commit marker, which names the same id, sequence, digest and the
   record header's checksum.
4. Flush.
5. Send the receipt.

Every request's completion status is checked. What the client is told depends
on where a failure fell:

| Failure | Answer | Why |
|---|---|---|
| step 1 or 2 | `failed` | no commit marker exists, so the record cannot appear committed |
| step 3 or 4 | `uncertain` | the marker may or may not be on the medium |
| no completion within the timeout | as above, by step | the device is reset once and the queue rebuilt; if that fails the device is lost |

After `uncertain` the record stays in RAM. The next put first writes it again,
once. Until that succeeds other new puts are answered `in-doubt`.

New puts are refused when the medium is full (`full`), when the device did
not offer flush (`no-flush`), when the device is read-only or history is
damaged (`read-only`), and when there is no valid superblock (`no-store`).

## Boot

The index and the set of stored ids are rebuilt from valid commits. A record
without a valid commit was never acknowledged and its slot is reused. The
following make the store read-only, and none is repaired: an uncommitted slot
below a later commit, a commit with the wrong sequence, a commit whose record
does not validate, and an id committed twice. Ids named by damaged history
are answered `quarantined`, and so is any id the store does not know: the
damage may have destroyed its commit, so the store cannot say it was never
stored.

A read that fails during this scan is not damage. The store then holds
nothing in its index, reports `device-lost`, and answers every request for
the rest of that boot with `io-error`, including a get of an id it would
otherwise call `not-found`. Recovery therefore waits for at most one request
to time out.

The guest contains no code that creates a store. A blank store is made on the
host by `harness.devices.record_format.mkfs`.

## Interface

`CONFIG` is eighteen words: the four of the application contract (input ring,
output ring, clock address, clock frequency), then the virtqueue address, a
five-page buffer region, the index region and its entry count, a boot id, the
device timeout in milliseconds, and the eight virtio-mmio slot addresses from
the device tree. The application probes those slots and requires exactly one
legacy block device. `STATS` is eighteen counters, listed in `src/service/mod.rs`.

## Trusted

The three S-mode components of the world share flat physical memory and are
one trusted world. The device writes wherever the driver's descriptors point,
and PMP does not constrain it.

Assurance: **tested** in QEMU. See
[the report](../../bench/results/OPERATOR-E2.md) for what was run.
