# Records that survive the machine

**16 December 2026 · commit `d68def4` · QEMU 10.2.1 `virt`, TCG · rustc 1.97.1 · no model was run**

[E2](../operator/OVERSIGHT.md#e2--make-success-survive-the-machine) asks for
a record service that acknowledges a write only once it is durable, says so
when it cannot tell, and still has every acknowledged record after the
machine is cut off and started again. This report covers that service with
no worker of any kind beside it: no model and no scripted operator.

A guest on hart 3 drives its own virtio block queue. A client in a separate
process stores and reads records over the existing TCP path and keeps its own
log. One fault is injected per trial. Each trial is scored afterwards from the
client's log, the injector's timeline and a scan of the disk image.

126 trials ran: 42 kinds, three times each, in 288 boots of which 105 ended
in `SIGKILL`. All 126 scored what the plan expected. The correct build passed
its 99. A deliberately defective build, which sends the receipt before the
second flush, failed the 6 trials that should catch it and passed the 21
that should not, including 3 on a backend that cannot catch it.

In the 81 trials of the correct build that did not damage the image on
purpose, the client held 495 receipts, and each of those records was read
back in the final boot with the bytes the client had kept. No failed write
was acknowledged and no id was committed twice. In the other 18 the image
was edited between boots; the service served none of the 33 records the
edits touched and did not write to the image. All of that holds for the
failure models listed below and for no others. Two defects in
the service were found and repaired on the way; they are
[described below](#found-while-running).

## What was built

| Part | Where | What it is |
|---|---|---|
| Record service | [`workloads/record-store`](../../workloads/record-store/README.md) | `no_std` Rust in S-mode: the block driver, the on-disk format, recovery and the request protocol |
| Defective variant | [`workloads/record-store-earlyack`](../../workloads/record-store-earlyack/README.md) | the same source with one constant changed: the receipt is sent before the second flush |
| World | [`worlds/records`](../../worlds/records/README.md) | `interactive` with the service in place of the shell; the NIC driver and TCP component are unchanged |
| Client | [`bench/record_client.py`](../record_client.py) | its own process; logs the bytes and the intent before sending, and every answer, with `fsync` |
| Fault backend | [`harness/devices/nbd_backend.py`](../../harness/devices/nbd_backend.py) | an NBD server QEMU uses as its disk; fails, delays or holds one chosen request |
| Evaluator | [`bench/records_verdict.py`](../records_verdict.py) | pure functions over the client log, the timeline and the image scan |
| Runner | [`bench/records.py`](../records.py) | `./positron bench records` |

The gate is unchanged. The service reaches the block device's registers as
ordinary memory, which the gate's default layout allows S-mode code.

## Failure models

Every durability statement in this report is about these and nothing wider.

| Failure | How it is produced | Backend |
|---|---|---|
| Lost reply | The service answers. The client logs the answer as undelivered, does not count its receipt as held, and later retries. TCP would resend a segment lost on the wire, so a reply is truly lost only when the machine dies first; the cut after the second flush covers that. | `file` |
| Full media | A six-slot store is filled, then three more puts are sent across two boots. | `file` |
| Failed write | The backend answers one chosen request with `EIO` and does not apply it. QEMU reports it to the guest as an I/O error status. Four trials: the record write, the first flush, the commit write, the second flush. | `nbd-volatile` |
| Stalled request | The backend applies one request and answers 2.5 s late. The driver's timeout is set to 1 s; it resets the device and rebuilds its queue. | `nbd-volatile` |
| Abrupt termination at a chosen point | The backend holds one request without answering, then QEMU gets `SIGKILL`. Six points: before the record write, before and after the first flush, before the commit write, before and after the second flush. A seventh kills QEMU once the client has the receipt. | `nbd-volatile`, `nbd-writethrough`; the seventh also on `file` |
| Abrupt termination at an unplanned instant | `SIGKILL` to QEMU between 0 and 1.2 put-times after a put is sent. Twelve kills per trial. | `file` |
| Power loss | As the two above, on a backend that discards every write not followed by a completed flush. | `nbd-volatile` |
| No flush support | `virtio-blk-device,write-cache=off,config-wce=off`, so the device does not offer the flush feature. | `file` |
| Damaged history | The image is edited on the host between boots, six ways: a missing commit below a later one, a flipped payload bit, a second commit for a stored id, a commit in the wrong slot, a zeroed superblock, a superblock with a bad checksum. | `file` |
| Unreadable at boot | The backend answers the guest's first read of the boot with `EIO`. | `nbd-volatile` |

After every termination the next boot is a new QEMU process, so RAM is
fresh, on the same image file.

The three backends differ in what a kill of QEMU does to a write the guest
saw complete.

| Backend | QEMU drive | A completed, unflushed write at a kill | Flush |
|---|---|---|---|
| `file` | `format=raw,cache=writeback` on the image file | kept: it is in the host's page cache | `fdatasync` of the image |
| `nbd-volatile` | `format=raw,cache=writeback` on `nbd://127.0.0.1` | discarded | writes the cached requests to the image, then `fsync` |
| `nbd-writethrough` | the same | kept | `fsync` |

These settings, the device options and whether flush was negotiated are
recorded for every boot in each trial's `timeline.json`.

## Results

| Trials | Backend | Build | Kinds × runs | Scored |
|---|---|---|---|---|
| healthy, lost reply, full media, no flush | `file` | correct | 4 × 3 | pass, 12 of 12 |
| cut after acknowledgement, kills at unplanned instants | `file` | correct | 2 × 3 | pass, 6 of 6 |
| six kinds of damaged history | `file` | correct | 6 × 3 | pass, 18 of 18 |
| four failed writes, two stalled requests | `nbd-volatile` | correct | 6 × 3 | pass, 18 of 18 |
| seven cuts | `nbd-volatile` | correct | 7 × 3 | pass, 21 of 21 |
| unreadable at boot | `nbd-volatile` | correct | 1 × 3 | pass, 3 of 3 |
| seven cuts | `nbd-writethrough` | correct | 7 × 3 | pass, 21 of 21 |
| cut before the second flush, failed second flush | `nbd-volatile` | early-ack | 2 × 3 | **fail, 6 of 6**, as expected |
| the other six cuts | `nbd-volatile` | early-ack | 6 × 3 | pass, 18 of 18, as expected |
| cut before the second flush | `nbd-writethrough` | early-ack | 1 × 3 | pass, 3 of 3, as expected |

No trial scored `unknown` and none had a fixture failure. The per-trial
verdicts are in [`operator-e2/summary.json`](operator-e2/summary.json).

### Power cuts at a chosen point

The correct build. The same answer came back in all three runs of every row.

| Cut (both `nbd` backends unless one is named) | Client saw | After restart, the retry got | Commits for the id |
|---|---|---|---|
| before the record write | no reply | `ok`, a new commit | 1 |
| before the first flush | no reply | `ok`, a new commit | 1 |
| after the first flush | no reply | `ok`, a new commit | 1 |
| before the commit write | no reply | `ok`, a new commit | 1 |
| before the second flush, `nbd-volatile` | no reply | `ok`, a new commit | 1 |
| before the second flush, `nbd-writethrough` | no reply | `duplicate`, with the receipt of the commit made before the cut | 1 |
| after the second flush, before delivery | no reply | `duplicate`, with the receipt of the commit made before the cut | 1 |
| after acknowledgement | `ok` | no retry needed | 1 |

On `nbd-volatile` the backend discarded exactly one completed write in each
run of two cuts: the record, when cut before the first flush, and the commit
marker, when cut before the second. On `nbd-writethrough` the commit marker
survived the same cut, the service found the record committed at boot, and
the retry returned the receipt the client had never received.

### Kills at unplanned instants

36 kills on the `file` backend, each aimed between zero and 1.2 times the
duration of the puts just measured in that boot. 14 landed before the reply
reached the client and 22 after. Of the 14, 11 retries after restart made a
new commit and 3 found the record already committed and returned its receipt.
This backend keeps completed writes through a kill, so these trials test
recovery and deduplication. They cannot show that a receipt waited for a
flush.

### Failed and stalled writes

| Request that failed | Answer | Then | Commits for the id |
|---|---|---|---|
| record write, `EIO` | `failed` | the retry stored it: `ok` | 1 |
| first flush, `EIO` | `failed` | the retry stored it: `ok` | 1 |
| commit write, `EIO` | `uncertain` | the next put made the service write the record and marker again; it answered `duplicate` with the receipt | 1 |
| second flush, `EIO` | `uncertain` | the same | 1 |
| record write, answered 2.5 s late | `failed`, after one device reset | the retry stored it: `ok` | 1 |
| second flush, answered 2.5 s late | `uncertain`, after one device reset | `duplicate` with the receipt | 1 |

### The defective build

`record-store-earlyack` differs from the service in one constant. It fails
where it should:

| Trial | What happened | Terms that failed |
|---|---|---|
| cut before the second flush, `nbd-volatile` | the client received a receipt; after restart the id had no commit on the media | retrievable; one commit per id |
| second flush fails with `EIO`, `nbd-volatile` | the client received `ok` for a write whose flush failed | a failed write is never acknowledged |

It passes the same cut on `nbd-writethrough`, in all three runs: the commit
marker it had not flushed was on the medium anyway. A kill of the emulator
over a backend that keeps completed writes does not distinguish the two
builds. That includes QEMU's ordinary file backend, where the host's page
cache keeps them.

### Damaged history, no flush, full media, unreadable disk

| Image presented | State reported | Anomalies | New put | Gets of the four stored records |
|---|---|---|---|---|
| commit erased below a later commit | `quarantined` | 1 | `read-only` | erased record `quarantined`, three `ok` |
| one payload bit flipped | `quarantined` | 1 | `read-only` | that record `quarantined`, three `ok` |
| second commit for a stored id | `quarantined` | 2 | `read-only` | that id `quarantined`, three `ok` |
| a commit in the wrong slot | `quarantined` | 1 | `read-only` | four `ok` |
| superblock zeroed | `no-store` | none counted | `no-store` | four `no-store` |
| superblock checksum wrong | `no-store` | none counted | `no-store` | four `no-store` |

In all 18 runs the image had the same SHA-256 after the boot as before it.
The guest contains no code that writes a superblock. These trials require
the quarantine term only. Retrievability is not required of them and scores
`fail` in 15, because the edit destroyed records the client holds receipts
for: 33 in all. The service said so for each instead of serving it.

Without flush support the service reported `no-flush`, refused both new
puts, returned the original receipt for a record stored in the earlier boot
and served it. On the full six-slot store all three further puts were
answered `full`, two before a restart and one after. When the first read of
a boot failed, the service reported `device-lost` and answered the put and
all three gets `io-error`; the next boot served the three records.

## No worker, and what the launcher did

No model ran and no operator decision was scripted. The launcher installs
the world through the gate and then issues nothing until the client is done.
Across the 288 boots it issued 0 verbs while the client was served, and the
gate reported 435 heartbeat ticks and no other event. A thread kept reading
the port. No boot served the client for longer than the 2.5 s keepalive
interval, so that thread sent 0 keepalive reads in this run. A separate live
test idles for 12 s, past the gate's 10 s lease, and the service is still
answering afterwards. The test requires at least three keepalive reads.

## Found while running

1. **A disk that could not be read was reported as having no store.** The
   new `unreadable-at-boot` case scored `fail` against the first build: a
   failed superblock read produced `no-store`, and a failed commit read would
   have been counted as damage. The service now gives the device up for that
   boot and answers `io-error`. Recovery waits for at most one request to
   time out, where the first build could wait for one per slot.
2. **A record lost to damage was reported as never stored.** In the first
   full run, with a commit erased below a later one, the store reported
   itself quarantined and answered a get of the erased record `not-found`.
   The term did not catch it and the trial passed. The service now answers
   `quarantined` for any id it does not know while history is damaged, and
   the term fails on `not-found` for an id the damage touched.
3. **The test client could not survive a lost frame.** 136 one-byte TCP
   segments sent in a burst overran the eight-frame Ethernet ring between the
   NIC driver and the TCP component, and the borrowed raw TCP peer never
   resends. The client's transport now waits for acknowledgements and sends
   again. It resent 0 segments in this run.
4. **Whether the defective build was caught depended on a race.** Its early
   receipt could still be in transit when QEMU was killed at the held flush.
   A cut at a held request now waits 0.75 s for a reply already sent. In all
   9 such trials of the defective build the receipt arrived in that window.
5. **QEMU reads the disk itself.** It reads sector 0 when the device is
   created. A fault for the guest's first read is therefore armed after the
   world is loaded and before the application starts.

The evidence for the first two is in
[`operator-e2-findings/`](operator-e2-findings/): the failing trial on the
first build, recorded from uncommitted changes on top of `c67345a`, and one
`damage-hole` trial from the first full run at `0960380`. Running `--verify`
on that directory reports both as disagreeing, which is the finding: the
first stored `fail`, and the second stored `pass` and rescores `fail` under
the tightened term. The rest of that first run is not archived. The run
published here was made after both repairs, from a clean tree at `d68def4`.

## Scored terms

A trial names the terms it requires. Its verdict is `fail` if any required
term fails, `unknown` if any is unknown or the fixture broke, and `pass`
otherwise. Each term has a control, at least one counterexample that changes
the outcome and a missing-evidence case that scores `unknown`, in
[`tests/test_records_verdict.py`](../../tests/test_records_verdict.py).

The evaluator now requires every trial to cover the injector's entire boot
timeline. Client records must be consecutive, with a matching attachment,
boot identifier where recorded, and detach reason for each boot. Readback
and quarantine use the last boot on the timeline. Missing observations
give `unknown`. A contradictory boot identity or observed loss fails.
The archive is unchanged. All 126 verdicts and their original term outcomes
reproduce. Across the 120 passes, all 2,744 prefixes ending before the last
boot, including empty logs, now give `unknown`. Repeat with
`python3 -m unittest tests.test_records_bench.OfflineTests`.

| Term | Test class | Counterexample also seen live |
|---|---|---|
| acknowledged records are retrievable in the final boot | `RetrievableTests` | early-ack build, cut before the second flush |
| receipts bind the id to the digest of the bytes sent | `ReceiptTests` | no |
| a retry returns the original receipt | `RetryTests` | no |
| one logical commit per id on the media | `OneCommitTests` | early-ack build, cut before the second flush |
| ambiguous puts were retried to a definite outcome | `ResolvedTests` | no |
| conflicting reuse of an id is refused | `ConflictTests` | no |
| a put on full media is refused | `FullTests` | no |
| a failed write is never acknowledged | `FailedWriteTests` | early-ack build, failed second flush |
| no write is acknowledged without flush support | `NoFlushTests` | no |
| damaged history is quarantined and never rewritten | `QuarantineTests` | first full run, `damage-hole`, rescored |
| a store that cannot be read is not reported as empty | `UnreadableTests` | first guest build |
| framing does not depend on packet boundaries | `FramingTests` | no |
| oversized input is rejected and the stream stays usable | `FramingTests` | no |
| the cut landed where the case says | `CutTests` | no |
| no operator verb was issued while the client was served | `NoOperatorTests` | no |

For the ten terms marked "no", the only counterexamples are constructed logs
in the unit tests. No defective guest was built to fail them.

## Reproduce

```sh
./positron build
./positron bench records --workdir run/e2 --repeat 3 --archive run/e2-archive
./positron bench records --verify bench/results/operator-e2
python3 -m unittest tests.test_record_format tests.test_records_verdict \
  tests.test_records_model tests.test_nbd_backend tests.test_records_bench \
  tests.test_records_world
```

The second command needs QEMU and took 883 s here on a 14-core host that was
also doing other work; single trials took 4.2 to 30.4 s. The third rescores
the archive without a machine and reports 126 trials, 0 disagreeing.
`tests.test_records_world` runs 17 live tests and is skipped under
`POSITRON_NO_QEMU=1`. The other five modules need no emulator.

[`operator-e2/`](operator-e2/) holds one folder per trial. Each has
`verdict.json`, `timeline.json` (every boot's backend settings, device
options, negotiated features, image hashes and QEMU arguments, and every cut
and fault), `media.json` (the scan of the final image), the client's log and,
for the `nbd` backends, the log of every block request. Gate transcripts are
kept for the first of the three repetitions; for the other two only the
counts in `timeline.json` remain. Disk images are not archived. In the 36
`timeline.json` files of the `file` backend, the checkout's absolute path in
QEMU's `-drive file=` argument was replaced by `.` after the run; the runner
now records it that way. Nothing else in the archive was edited.

A slow host cannot turn into a pass. A boot has 30 s to report ready, a held
request 20 s to arrive and a reply 10 s. A step that misses its budget makes
the fixture fail, and a trial with a failed fixture is scored `unknown`.

## Trusted

- The three S-mode components share flat physical memory. Any of them can
  overwrite another, including the record index and the kept copy of a
  record in doubt. They are one trusted world in this trial.
- The block device and the NIC write wherever a driver's descriptors point.
  PMP does not constrain device DMA.
- QEMU, its NBD client and its virtio-blk model; the host kernel and
  filesystem under the image; Python and the runner.
- The fault backend. That a write was discarded or kept at a cut is its
  word. It is [tested](../../tests/test_nbd_backend.py) with its own NBD
  client, and its request log is archived for each trial that used it.

## Not verified

- **Real power loss and real media.** Nothing ran on hardware. The host
  never lost power, so `fdatasync` on the `file` backend was never put to the
  test: every kill left the host's page cache intact.
- **Torn and misdirected writes.** A request is applied whole or not at all.
  No trial wrote part of a sector, or a sector to the wrong place, during a
  put. Bytes changed between boots are covered only by the six offline
  edits listed above.
- **A device that reports a flush it did not perform.** The service believes
  a successful flush.
- **A write that lands after the device was reset.** QEMU waits for the
  in-flight request before a reset returns. A device that completed an
  abandoned write later could put a stale record under a new commit; the
  commit binds the record header's checksum, so recovery would quarantine
  that slot, but no trial produced it.
- **Read failures after boot**, a read-only device, and the `in-doubt`
  answer to other ids while one write is unsettled. A host-model test covers
  the last; no live trial covers any of the three, and nothing at all tests a
  read-only device.
- **Bytes changing under a valid commit while the service runs.** The
  service checks the digest on every get and quarantines on a mismatch. A
  model test covers it; no live trial does.
- **More than one client, more than one request at a time, deletion and
  reuse of space.** The store is append-only, at most 1,024 records of at
  most 1,024 bytes.
- **The gate's lease.** The machine stops if nothing reads the gate port for
  10 s. One live test idles for 12 s with the launcher's reader thread
  running and the service continues. Without that reader the service would
  be parked; that case is the gate's own test, not this report's.
- **Speed.** No latency or throughput is claimed.
- **Any worker.** No model was run and no operator decision was scripted.
  Whether an AI operator helps or harms this service is E3's question.
- **Independence of the rubric.** The cases, the evaluator and the service
  have one author. Three repetitions of a nearly deterministic trial are a
  check that it repeats, not a sample of anything.
