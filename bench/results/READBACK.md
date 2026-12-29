# How should POSITRON check a copy?

**29 December 2026.** A portable editor let a scripted user keep typing
while a second machine learned how to read the confirmed revision.
A change in the read path returned exactly the right bytes. The
resident caught a missing storage charge and withheld them. A fresh
check recovered the earlier revision without another write.

**On this ThinkPad we should ask the filesystem first.** The resident
found the same request sizes as the declared alignment. Discovering
them cost more than reading each note once. The part worth keeping
on both paths is checking the result of each live operation.

## One request

We ran the unchanged portable VM preview and the [RV64 workshop](../readback/README.md)
in separate QEMU machines. Linux handled reads and writes to private
temporary folders on the ThinkPad's NVMe partition and in RAM. A
separate process reopened the copy in each of eight editor boots.

1. Confirm `sun`. Drop the write reply and type `r`. Replace the worker.
2. At the resident's first question the [screen](readback/70304b48/learning.png)
   shows `sunri` and the confirmed `sun`. The operator tried 2,048 and
   512 bytes on a disposable file. Both reads returned the expected
   bytes with matching charges. One of nine supplied models remained.
3. Hart 1 rehearsed a 60-byte handler. Hart 2 ran those bytes. A
   512-byte request returned three bytes and a charge of 512. Drop
   that reply too. Finish typing `sunrise` and replace the worker.
4. On reconnect the stale reply could not settle the new read.
   The second planner started with the surviving model and skipped
   calibration. Give it a buffered read this time. Linux returned
   `sun` with zero charge. The handler declined to forward the data.
   The [editor](readback/70304b48/withdrawn.png) reported **Result unknown**.
5. Restore direct reads. F5 prompted another check. After two new
   probes the same handler passed the fresh bytes to the editor.
   [Earlier revision verified](readback/70304b48/change.png) referred
   to `sun`. The later edits were still in RAM.

KVM and TCG agreed. On the unchanged path the second check
[verified](readback/70304b48/keep.png) immediately. Substituting `sin`
on the return link after a successful storage check caused a
[conflict](readback/70304b48/conflict.png). On tmpfs even the first
direct probe returned bytes without a charge. The resident declined
to issue a read for the note and the [result stayed unknown](readback/70304b48/ram.png).
Every run produced just one numbered file containing `sun`. Both
virtual desktop disks had zero writes and discards.

## What did learning cost?

[Measured totals](readback/70304b48/costs.csv) for 25 fresh ext4
attachments, with one file per attachment from 1 through 4,096 bytes.
The repeat uses the previously learned set on each open attachment
and starts the RV64 planner again. All other rows start independently
of the planner. Requests can extend past the end of a short file.

| Method | Qualifying reads | Requested bytes for notes | Extra probe bytes |
| --- | ---: | ---: | ---: |
| Buffered, exact length | 0 | 51,203 | 0 |
| Direct, exact length | 8 | 51,203 | 0 |
| Direct, fixed 4,096 | 25 | 102,400 | 0 |
| Direct, round up to 512 | 25 | 55,808 | 0 |
| Direct, ask Linux for alignment | 25 | 55,808 | 0 |
| Resident, first use | 25 | 55,808 | 79,360 |
| Resident, repeat | 25 | 55,808 | 0 |

All 25 buffered reads returned the right text. Seventeen exact-length
direct requests failed with `EINVAL`. On tmpfs **all** fixed methods
returned the right text without a storage charge. No method qualified.
The uncharged probe cost 66,560 bytes per sweep on tmpfs. The adapter
discards its prior on refusal. Each repeat there probes again.

The disk result took 44 calibration reads and one separate 4,096-byte
scratch write per attachment. With those reads alone the first check
requested **135,168 bytes** in total. The repeat saved 45.5% relative
to a fixed page and nothing relative to the simple 512-byte rule.
[statx](https://man7.org/linux/man-pages/man2/statx.2.html) reported
512-byte read alignment on ext4 and no alignment on tmpfs. No throughput
or latency comparison follows from these counts.

The distinction mattered even on this one disk. For a 4,096-byte
revision one full-page probe left **four** possible charged alignments.
All four prescribed the same read. For three bytes the planner needed
to know if the smallest transfer worked.

## What the result establishes

The 3,024-byte resident runs a finite search over a supplied family.
It tested its emitted instructions at all 4,096 sizes before installation.
A host enumeration checked the actual questions and surviving models.
The recorded artificial controls cover all nine models in each of
eight size intervals, a missing observation and an impossible sequence.
The model predicts requests and completions. It knows nothing about
the filesystem, note contents or who authorized the operation.

The [thread counter](https://man7.org/linux/man-pages/man5/proc_pid_io.5.html)
and the [partition counters](https://docs.kernel.org/block/stat.html)
agreed on the read byte increment in all 232 ext4 samples with both
observations, including 27 zero increments. Both come from Linux.
Concurrent activity on the same partition could change the latter.
Only the thread delta was used to decide. A charge cannot establish
power-loss durability or prove which bytes came from the physical
medium. The service and counters are trusted. Path changes and lost
replies were injected. Hardware firmware, a physical link between
laptops and learning across restarts remain untested.

## Reproduce

The [protocol](../readback/PLAN.md) at `2dfebb1a` followed a preliminary
host check. Both full runs used clean commit `70304b48` on one ThinkPad
with Linux 7.0.0-56-generic, QEMU 10.2.1 and Clang 21.1.8. The
[JSON](readback/70304b48/trial.json) and six screen files matched
byte for byte across runs. One copy is archived. The JSON SHA-256 is
`8b60798294ad1b679a7de94643356c90a21ecd18b46371a184a63b8727e8f262`.
The local gate transcript was validated and discarded.

Follow the [run guide](../readback/README.md) for a live trial.
To check the recorded choices and reproduce the table from this tree,
run the following from the project root.

```sh
data=bench/results/readback/70304b48
python3 -m bench.readback.score "$data/trial.json" | cmp - "$data/costs.csv"
python3 -m unittest tests.test_readback tests.test_readback_evidence
```
