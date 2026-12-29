# How should POSITRON check a copy?

**29 December 2026.** The editor kept the draft and the confirmed
revision. The open folder remembered a way to read that revision.
We stopped the entire RV64 guest that had learned it. A replacement
could use the method, but still had to check a fresh read.

**On this ThinkPad we should ask the filesystem first.** The resident
found the same request sizes as the declared alignment. Discovering
them cost more than reading each note once. The part worth keeping
on both paths is checking the result of each live operation.
The [interactive option](../portable_keep/README.md#require-a-storage-read)
uses the revision itself for that check.

## When the reader disappears

The original trial [below](#one-request) used a separate file to
learn how to read. The follow-up dropped that file and tested what
survives the loss of the machine running the planner. We ran the
same x86 desktop binary under KVM and TCG. The editor and Linux
service kept running throughout each interruption.

* **Between checks.** Linux had published `sun` once. We dropped the
  first successful read reply and stopped the RV64 guest. The Linux
  service passed the surviving set of possible behaviors to a new
  guest. It rehearsed and installed the 60-byte program, requested
  another read and checked it. The [editor](readback/210e97df/between.png)
  verified `sun` while the draft said `sunrise`.
* **During a check.** This time we stopped the guest just after Linux
  returned all three bytes and charged 512 bytes on the second read.
  The resident never checked that completion. The service withheld
  the data and discarded its prior. The editor displayed **Result
  unknown**. The script could still [type another letter](readback/210e97df/offline.png)
  and erase it. F5 obtained the alignment again and a replacement
  guest checked a third read. Only then did the editor
  [verify the earlier revision](readback/210e97df/inflight.png).

The [recording](readback/210e97df/trial.json) covers twelve editor
boots, including both interruptions on KVM and TCG. The four stops
produced five successive RV64 guest processes. Across all twelve
boots a separate process reopened the single file and found `sun`.
Neither virtual desktop disk recorded any writes or discards.

## When the reader stays alive but goes silent

Checking only for a process exit missed a failure. We paused the
virtual CPUs after Linux returned the bytes. The QEMU process was
still alive. In development the next request went to that same paused
machine and failed again. The service now retires the private guest
when it loses the gate or times out. The next request can start over.

We ran the [interactive pause example](../readback/README.md#try-a-pause-in-the-editor)
at clean commit `a504bc17` once each under KVM and TCG on the same
ThinkPad. A script confirmed `violet`, typed `sky` after publication,
waited for **Result unknown** and pressed **F5**. Each run left a
single file containing `violet`. The two pairs of screenshots matched
byte for byte. One pair is archived here.

| [Before F5](readback/a504bc17/unknown.png) | [After F5](readback/a504bc17/recovered.png) |
| --- | --- |
| ![Result unknown with violetsky open](readback/a504bc17/unknown.png) | ![Earlier revision verified with violetsky still open](readback/a504bc17/recovered.png) |

The screens show the draft and the result. A separate
[regression test](../../tests/test_storage_read.py) checks process
replacement and the number of reads using a supplied transfer result.
Pausing the virtual CPUs leaves QEMU's management interface and the
Linux service running. A blocked host filesystem call remains untested.

## Using the read itself

The follow-up's 3,384-byte resident predicts what it would learn from
a rejection, a read without a charge or a read with a matching charge.
Only a rejected size can lead directly to a larger request. A correct
count and charge allow the editor to compare the bytes with its own
confirmed snapshot. These are separate decisions. Substituting `sin`
after a successful check still caused a [conflict](readback/210e97df/conflict.png).

On ext4 the first and second sweeps each took **25 reads and 55,808
requested bytes**, with no calibration files or probes. All 25
lengths qualified on both sweeps. [The totals](readback/210e97df/costs.csv)
tie both the declared alignment and fixed 512-byte rounding. On tmpfs
the resident received the right counts with zero charge on both
sweeps and withheld every result. The thread and partition counters
agreed for all 182 ext4 observations with both counters, including
27 zeros. These results give no evidence of a speed advantage.

**What did remembering buy?** We withheld the declaration in a
separate, modeled comparison. Of nine behaviors at eight lengths,
32 cases allowed a charged read and 40 did not. For the 32 successful
cases, the first sweep issued 56 requests including 24 rejections.
The second sweep on the same attachments issued 32. Requested bytes
fell from 145,408 to 96,256. Both sweeps charged 96,256 bytes.
This saving occurred in the supplied models. On the ThinkPad the
declaration already gave the right size on the first try.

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

The original 3,024-byte resident runs a finite search over a supplied family.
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
laptops and retaining a method across a Linux service restart remain
untested. All replacement tests keep the desktop running.

## Reproduce

The [protocol](../readback/PLAN.md) at `2dfebb1a` followed a preliminary
host check. Both original runs used clean commit `70304b48` on one ThinkPad
with Linux 7.0.0-56-generic, QEMU 10.2.1 and Clang 21.1.8. The
[JSON](readback/70304b48/trial.json) and six screen files matched
byte for byte across runs. One copy is archived. The JSON SHA-256 is
`8b60798294ad1b679a7de94643356c90a21ecd18b46371a184a63b8727e8f262`.

The follow-up was designed after seeing those results. Both runs at
clean commit `210e97df` on the same ThinkPad produced identical JSON,
CSV and nine screens. The [JSON](readback/210e97df/trial.json) SHA-256 is
`dd19798a3f59976148610994e4cd9baeb239d4257a4e3efc548034cd0bbb618c`.
The runner validated and discarded local gate transcripts.

Follow the [run guide](../readback/README.md) for a live trial. Use
[`--revision-only`](../readback/README.md#use-the-revision-itself) for
the follow-up. To check the recorded choices and reproduce both
tables from this tree, run the following from the project root.

```sh
for run in 70304b48 210e97df
do
    data=bench/results/readback/$run
    python3 -m bench.readback.score "$data/trial.json" | cmp - "$data/costs.csv" || exit 1
done
python3 -m unittest tests.test_readback tests.test_readback_evidence
```
