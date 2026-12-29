# What survives a lost Bluetooth connection?

**30 December 2026.** The Predator verified a copy of `sun` on the
ThinkPad after a minute offline. The owner saw `sunrise` still open
and **Earlier revision verified** on the Predator. A second process on
the ThinkPad found exactly one file, containing the original three bytes.

## Predator to ThinkPad

One [physical session](keep-radio/3d2c7904/physical.json) used the
[paired procedure](../keep_radio/README.md#on-the-paired-laptops) and
one restart. The controller checked the confirmed v0.13.4 dashboard,
sent 57,049 changed bytes and verified all 57,856 bytes in slot A on
the enrolled SanDisk. The signed v0.13.20-link image matched the
[guest image](keep-radio/dfb3f863/trial.json) byte for byte by SHA-256.
The checkout was based on `3d2c7904` with concurrent study edits,
including extra input cues in the controller's shared receipt parser.

The owner started the radio on the scratchpad, typed `sun` and selected
and confirmed the offered folder. The service kept that ext4 directory
open, published revision 1, withheld its receipt and requested a
disconnect. The Bluetooth backend confirmed the close. The owner was
prompted to add `rise` during the pause.

| Seconds from the disconnect notice | Observation on the ThinkPad |
| ---: | --- |
| 0.000 | The service reported offline after publication and waited 60 seconds. |
| 61.484 | A new authenticated connection matched the signed trial. |
| 62.295 | The editor requested a check of revision 1. |
| 63.435 | The editor reported verification after a fresh read. |
| 66.018 | An independent process reopened the selected directory and found only `positron-00000001.txt` containing `sun`. |

Times come from a monotonic clock on the unbuffered controller output.
The interval includes discovery and authentication. It gives no precise
radio airtime. The [read worker](../readback/revision.py) ran in RV64
QEMU on the ThinkPad. Only a checked storage read could supply the
bytes for the editor to compare. This run retained no per-read counters.

The owner confirmed the final draft and status separately. The controller
cannot see the live text, the display or when the four keys were pressed.
After local exit, a fresh inspection found the original dashboard
digest, slot B at sequence 2, an empty A record and no pending boot.
The later edits were discarded on exit. The physical firmware's storage
traffic was not instrumented.

This was one scheduled outage with both processes alive, a short public
test word and an authenticated, unencrypted link. The public portable
kit still keeps its notes in RAM. Lost pages, failed storage reads,
replacement workers and repeated interruptions have separate guest
or native evidence below.

## A lost page and a lost receipt need different answers

At clean commit `dfb3f863` we repeated the [five signed trials](keep-radio/dfb3f863/trial.json)
and the [uninterrupted control](keep-radio/dfb3f863/plain.json)
on KVM and TCG. With `v0.13.20-link` both editors recovered when the
only page carrying `sun` went missing. The screen first showed **Result
unknown** with `sunrise` open. The same live service then answered
the first numbered read with `U`. It had never called the folder's
write operation. After another empty-slot check, the editor sent the
frozen three bytes again. Linux published once. Read 2 and a separate
process both found `sun`.

| [Before the check](keep-radio/dfb3f863/lost.png) | [After the second read](keep-radio/dfb3f863/recovered.png) |
| --- | --- |
| ![A lost page leaves the result unknown](keep-radio/dfb3f863/lost.png) | ![The earlier revision is verified with sunrise open](keep-radio/dfb3f863/recovered.png) |

After a lost receipt the service had already called the write operation.
The editor checked the copy with a new reader after 60.127 seconds
offline on KVM and 60.134 on TCG. It sent no second write. A different
file still produced a conflict. The editor occupied 40,960 bytes and
the parent 57,856 bytes, each 512 more than in the preceding trial.

In the dashboard case the Linux controller saw 14 consecutive failed
scans after a minute offline. On each accelerator it reconnected and
verified the only copy. The fixture raised a link error on each scan
and exercised the controller's real retry delay. It did not spend
14 physical scans on air. All twelve sessions returned to slot B,
sequence 2, with unchanged boot order and no internal writes or discards.

These results require the editor and service to stay alive. A new process
cannot make a claim about what its predecessor did. A write operation
that raised an error can have unknown effects. Its one attempt stays
spent. The [physical session](#predator-to-thinkpad) withheld a receipt
after publication. It did not drop a write page.

## When the first read fails

Can the editor verify a copy after both a missing receipt and an
unavailable read? At clean commit `1baf8af3` we tested **F5** on the
[signed guest](../keep_radio/PLAN.md#what-can-f5-settle-after-a-failed-read).
Each run started on the confirmed dashboard and used the same editor
image and RV64 read program as the earlier controls.

| Before the failed read | Connections | Result on KVM and TCG |
| --- | ---: | --- |
| [Receipt delivered](keep-radio/1baf8af3/connected.json) | 1 | F5 read `sun` on the original connection. |
| [Receipt withheld](keep-radio/1baf8af3/combined.json) | 2 | A minute offline and 14 simulated scan failures preceded reconnection. F5 read `sun` on that second connection. |

The resident chose a 512-byte read. The harness returned an I/O error
(`EIO`) in place of that transfer. No revision bytes reached the editor.
The service had already called `put`, so its reply was `N`. Only a new
read could settle the request.

After F5 the reader asked Linux about alignment again. It chose the
same program as before. This time its 512-byte request returned three
bytes and Linux charged the reader 512 bytes. The editor matched all
three against the confirmed text. A separate process found only that
copy in the selected folder.

The first failed scan came 60.417 s after the disconnect notice on KVM
and 60.422 s after it on TCG. This includes typing `rise`. The fixture
fails scans immediately and the controller waits a second between tries.

| [Before F5](keep-radio/1baf8af3/read-error.png) | [After F5](keep-radio/1baf8af3/after-f5.png) |
| --- | --- |
| ![The failed read leaves sunrise in the editor with F5 offered](keep-radio/1baf8af3/read-error.png) | ![The earlier sun is verified and sunrise remains in RAM](keep-radio/1baf8af3/after-f5.png) |

The two KVM runs gave identical pictures at each step. All four
sessions published once, kept `sunrise` open and returned to slot B,
sequence 2. The internal disk fixture saw no reads during editing and
no write or discard attempts. These were scripted keypresses and a
single injected error on a simulated link. A permanent storage failure
can still leave the outcome unknown.

## When closing the link fails

At clean commit `fa748f07` we kept the same signed image inputs as
`dfb3f863` and changed how the Linux controller handles a disconnect
error. There are two ways for the service to withhold the receipt
for a minute. They leave different evidence on each side.

| What happened after Linux published `sun` | What the user could see with `sunrise` open | How the controller resumed |
| --- | --- | --- |
| [Confirmed disconnect](keep-radio/fa748f07/controller.json) | Result unknown | Waited a minute, survived 14 simulated scan failures and reconnected. |
| [Disconnect refused](keep-radio/fa748f07/teardown.json) | Write unverified, edits in RAM | Reported the unconfirmed disconnect. Retried the close after 60.424 s on KVM and 60.378 s on TCG, then reconnected. |

In the second case the first link stayed up throughout the pause.
The controller lost confirmation of the final disconnect too, this
time after verification. The second warning left the result intact.
An unconfirmed disconnect gives no evidence of time offline.

All four sessions authenticated a second connection, published once,
read the slot once and verified the earlier revision with later edits
still in RAM. A separate Linux process reopened only `sun` on ext4.
All returned to the confirmed slot B, sequence 2. The writable internal
disk fixture saw no reads during editing and no writes or discards
at any point. These were injected faults on an emulated USB radio.

## One revision on screen and on disk

At clean commit `60f21e07` we booted the signed `v0.13.19-link` trial
under QEMU 10.2.1 with an emulated USB Bluetooth controller. The same
[five cases](keep-radio/60f21e07/trial.json) ran once under KVM and
once under TCG. The keyboard and the other end of the link were
scripted. Linux held a real temporary directory on ext4. A second
guest running the RV64 [read checker](READBACK.md#using-the-read-itself)
chose and checked each direct read.

1. A disconnect during a Bluetooth fragment left the keyboard live.
   We selected the ThinkPad folder and confirmed `sun`. Replacing the
   directory at that name and starting a new service produced
   [Folder changed](keep-radio/60f21e07/changed.png). Both directories
   were empty. After restoring the original, we cut the link again
   just before the first page. A fresh query allowed the write.
2. We withheld the receipt after publication. Offline, the editor
   showed `sunr`, `sunri`, `sunris` and `sunrise` over 60.123 seconds
   on each accelerator. We replaced its local decision worker.
3. On reconnect, 16 bytes of an 18-byte read answer reached the editor.
   We disconnected, retired the RV64 guest and tried delivering the
   old suffix during the next read. The editor refused it. Another
   connection completed a new read with a new guest. Its program
   could reuse the earlier choice of request size. The editor checked
   all three bytes against its own snapshot. A fresh Linux process
   reopened the single file and found `sun`.

| [After the lost receipt](keep-radio/60f21e07/offline.png) | [After the new read](keep-radio/60f21e07/verified.png) |
| --- | --- |
| ![sunrise open, sun confirmed, result unknown](keep-radio/60f21e07/offline.png) | ![sunrise open, earlier revision verified, current edits in RAM](keep-radio/60f21e07/verified.png) |

The two controls distinguish a missing answer from a wrong answer.

* **[Lost write page](keep-radio/60f21e07/lost.png).** Linux never
  received the one page carrying `sun`. Two checks returned no data.
  There was no write, disk read of the revision or second dispatch.
  The screen still said **Result unknown**.
* **[Conflicting contents](keep-radio/60f21e07/conflict.png).** After
  publication, an outside edit replaced `sun` with `sin`. The storage
  check succeeded. The editor showed **Conflict** and the independent
  process found `sin`.

In the [longer transfer](keep-radio/60f21e07/partial.png), the folder
service held the first 90 bytes of a 111-byte frame. The guest accepted
four more characters while disconnected. On reconnect the service
collected the final 21 bytes. The screen kept the 100-byte draft and a
fresh process reopened the original 96 bytes.

## From the confirmed dashboard and back

The fifth case started at the paired dashboard. We used disposable
keys to stage a 57,344-byte trial through the existing update protocol.
The controller sent 56,548 changed bytes to the slot. One guest restart
consumed the one-use selection. The [Linux controller](../keep_radio/controller.py)
withheld the receipt and waited a minute before reconnecting to verify
the earlier note. A [control without the outage](keep-radio/60f21e07/plain.json)
repeated this case on both accelerators over a single connection each.

Across all 12 editor sessions, local exit returned to the confirmed
slot B, sequence 2. The virtual USB changed during startup as the
selector cleared the trial and firmware dated its directory entry.
Its bytes stayed identical from editor entry through return. The
virtual internal drive recorded boot reads and no writes or discards.
The editing interval added no internal reads or USB write bytes.

These observations say nothing about internal disk access by physical
firmware. Sustained throughput, power loss and controller process
loss remain untested on the laptops. The lab link
is authenticated and unencrypted. Only invented text belongs on it.
The public portable release is unchanged.

## When can the editor keep sending?

We compiled the [EFI mailbox](../keep_radio/mailbox.c) and the
[portable owner](../../worlds/portable/keep.c) for Linux. We ran the
actual folder service in an empty temporary directory. First we counted
the application exchanges for an uninterrupted copy. Then we repeated
the copy twice for each exchange. In one run the command never reached
the editor. In the other, the editor processed the command but its answer
never reached Linux. We reconnected the same two parties after each cut.

| Policy and source | Note bytes | Exchanges | Cuts | Verified | Unknown | Unknown before any handoff |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Prepare header](keep-radio/f51864f5/cuts.json) · `f51864f5` | 3 | 13 | 26 | 21 | 5 | 4 |
| [First page](keep-radio/a14ef828/cuts.json) · `a14ef828` | 3 | 13 | 26 | 25 | 1 | 0 |
| [First page](keep-radio/a14ef828/long.json) · `a14ef828` | 4,096 | 313 | 626 | 535 | 91 | 0 |
| [Agreed prefix](keep-radio/60f21e07/cuts.json) · `60f21e07` | 3 | 13 | 26 | 25 | 1 | 0 |
| [Agreed prefix](keep-radio/60f21e07/long.json) · `60f21e07` | 4,096 | 313 | 626 | 580 | 46 | 0 |
| [Check for an attempt](keep-radio/dfb3f863/cuts.json) · `dfb3f863` | 3 | 13 | 26 | 26 | 0 | 0 |
| [Check for an attempt](keep-radio/dfb3f863/long.json) · `dfb3f863` | 4,096 | 313 | 626 | 626 | 0 | 0 |

The first four avoidable failures came after the editor had prepared
a write but before it handed out a single byte. It can still query the
selected folder again at that point. The editor now records a possible
write immediately before handing the first page to the radio. The radio
reads directly from the frozen revision. Removing the extra buffer
reduced the [editor image](keep-radio/f51864f5/build.json) from 44,544
to [40,448 bytes](keep-radio/a14ef828/build.json).

The longer note explains the gap at `60f21e07`. With its 15-byte
header the write occupies 46 pages. There are 45 places to disconnect
between pages with every byte accounted for. All 45 recovered once
the editor and the same live service could compare their positions
and a checksum of the prefix. In the other 46 cases a whole page was
missing. The editor had already handed it out. It left the result
unknown and never sent the page again.

At `dfb3f863`, all 46 of those cases and the single lost short page
required two frame starts. Every second start followed a fresh `U`.
Losing the final page of the long frame cost 8,222 bytes handed to
the link in all. Exactly one call reached the folder in each case.

Every verified cut produced one copy. Every unknown cut left the
directory empty. The harness could see that directory directly.
The editor could only ask for a fresh check. Repeating a read when
its answer was interrupted was safe for this particular folder.
The owner granted a single write throughout.

These are exhaustive positions in one fixed exchange sequence per
length. They give no estimate of how often a physical link fails.
The sweep bypasses USB, authentication and the RV64 reader. The
[checker](../keep_radio/score.py) derives the exchange order, writes,
reads and outcomes from frame lengths and the chosen policy. The
agreed-prefix version recorded the total write bytes handed out per cut.

At `505efbfb` the [regression test](../../tests/test_keep_radio.py) interrupted
the actual recovery path again and replaced the local worker at each
disconnect. It checked 476 pairs of cuts for three bytes, 1,026 for 96
and 1,962 for 180. These are test cases only. The archived sweeps
above each have a single cut.
At `dfb3f863` the additional recovery exchanges increased these
counts to 496, 1,090 and 2,100. All 3,686 pairs verified with one write.

## Reproduce

For the first read error use the [guest setup](../keep_radio/README.md#repeat-the-guest-trial)
at `1baf8af3` on a Linux filesystem supporting direct I/O.

```sh
./positron build gate reflex-lab
out=$(mktemp -d)
./positron bench keep-radio "$out/connected" --case read-error --seconds 0
./positron bench keep-radio "$out/combined" --case read-error
```

Each run writes `trial.json` and two KVM captures. The archive names
the reports after the output folders. Both reports give the same
digests for the two screens, so the archive holds one pair.

To compare closure outcomes, use the [guest prerequisites](../keep_radio/README.md#repeat-the-guest-trial)
at `fa748f07` with a home filesystem that supports direct I/O.

```sh
./positron build gate reflex-lab
out=$(mktemp -d)
./positron bench keep-radio "$out/teardown" --case teardown --disk "$HOME"
./positron bench keep-radio "$out/controller" --case controller --disk "$HOME"
```

Follow the [guest guide](../keep_radio/README.md#repeat-the-guest-trial)
at `dfb3f863`. For the preceding trial use `60f21e07` and add the
following control in a new directory.

```sh
./positron bench keep-radio "$out/plain" --case controller --seconds 0
```

To reproduce the earlier sweeps, run the short command at `f51864f5`
and both sizes at `a14ef828`. To rebuild an image manifest in either
checkout use the following.

```sh
python3 -c 'import json, bench.keep_radio.build as b; print(json.dumps(b.bundle()[1], indent=2))'
```

To replay the evidence at the current revision without guest boots,
run the following from the repository root.

```sh
python3 -m unittest tests.test_keep_radio_evidence
python3 -m bench.keep_radio.score --policy resume bench/results/keep-radio/60f21e07/long.json
python3 -m bench.keep_radio.score bench/results/keep-radio/dfb3f863/long.json
python3 -m unittest tests.test_keep_radio.Recovery
```

The last test needs Linux and a C compiler. The evidence tests
reconstruct read decisions, check screen hashes and compare the
recorded folder outcomes, boot state and drive counters.
The [study plan](../keep_radio/PLAN.md) describes the interventions.
The [paired procedure](../keep_radio/README.md#on-the-paired-laptops)
is a separate physical operation. The evidence test compares its summary
with the guest image, checks event order and confirms matching boot
records. It cannot reconstruct the owner's screen observation.
