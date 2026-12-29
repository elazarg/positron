# A readback can succeed just before all the bytes disappear

**30 December 2026 · QEMU x86-64.** In both KVM and TCG the guest
read back `sun` and a checkpoint of `sunrise`. With the firmware block
driver and a volatile disk cache, **zero flushes reached the disk**.
Killing the guest and dropping that cache lost all six writes.
With POSITRON issuing SCSI cache synchronization on the same kind of
virtual USB device, a fresh guest recovered the draft, cursor and
confirmed revision.

[Try the two boots or reproduce all cases](../keep_media/README.md).
The [KVM](keep-media/kvm.json) and [TCG](keep-media/tcg.json) recordings
each cover 29 fresh VMs. Every boot uses new firmware variables, a
read-only boot image and no guest network or internal drive.

## Which evidence survived?

| Storage path in each accelerator | Write requests | Flush requests reaching the disk | Bytes lost from cache | Next boot |
| --- | ---: | ---: | ---: | --- |
| Firmware Block I/O, writeback | 6 | 0 | 26,112 | [Empty](keep-media/firmware-writeback-restart.png) |
| Firmware Block I/O, writethrough | 6 | 6 | 0 | Draft and revision recovered |
| POSITRON USB commands, writeback | 6 | 9 | 0 | [Draft and revision recovered](keep-media/direct-writeback-restart.png) |

The [first screen](keep-media/firmware-writeback.png) on the failing
path showed a readback and said to restart to check persistence.
The firmware returned success for its flush calls. The two firmware
cases differ in [QEMU cache policy](https://www.qemu.org/docs/master/system/invocation.html).
With writethrough the emulator flushes each write. POSITRON's direct
path synchronizes before changing a slot, after the 8 KiB prefix and
after the final 512 bytes. The three records were the initial journal,
the revision and a new journal checkpoint. This measures the boundary
at a particular emulated disk. We have no equivalent physical result.

[<img src="keep-media/direct-writeback-restart.png" width="640" alt="New boot showing sunrise, a cursor after sun, the earlier revision verified and a checked count of seven characters">](keep-media/direct-writeback-restart.png)

The last edit before power loss inserted a space. The previous
checkpoint alone restored `sunrise`, with the cursor after `sun`.
Inserting a space after boot yielded `sun rise`. Only `sun` occupied
the revision slot. The [screen and disk checks](../keep_media/witness.py)
decoded the boot labels, compared the visible text and cursor and
reconstructed the entire 1 MiB image from the inputs. The readback
on restart issued zero writes.

## A failed write, a lost reply and a failed read

The [harness](../keep_media/trial.py) asked the
[fault disk](../../harness/devices/faultdisk.py) to withhold a request
before applying it or withhold its reply afterward. Once the disk
reported that request held, the harness killed QEMU. Both accelerators
agreed on every case below.

| Interruption or change | What the workspace did |
| --- | --- |
| First checkpoint lost its final flush | Rejected the torn journal. The revision stayed empty. |
| Lost the first write of revision 1 | Recovered the request and showed a missing revision. |
| Lost the flush of the revision tail | Reported a [partial or damaged revision](keep-media/partial.png). |
| Lost the reply to that same flush after it applied | Rechecked `sun` under a new boot identity and verified it. |
| Interrupted the return of the revision read | A new boot verified the earlier publication without repeating it. |
| A revision read returned an I/O error | Accepted another typed character. **F5** read the ID sector and the revision again, with zero additional writes. |
| The final flush returned an I/O error | The [read still matched](keep-media/flush-error.png). Restart lost 512 bytes and revealed a partial revision. |
| Cut the third checkpoint before writing its tail | [Recovered the second](keep-media/fallback.png), waited for **F4**, then [restored the repair](keep-media/repair.png) with `sun rise` and the original `sun`. |
| A well-formed revision contained `sky` | Reported a conflict and issued no write. |
| Changed the volume ID before boot or between selection and confirmation | No writes. The replacement at boot received only sector-zero reads. |
| Moved the volume to another port or reported it as a fixed disk | No writes. Local typing still worked. |

## Independent local work

With the workspace volume absent, six [screen checks](../keep_media/worker/check.py)
covered an empty draft, a single character, a trailing newline, a second
line, insertion in the middle and deletion to empty. With storage
present, **F6** counted three characters, reused that result for the
extension to seven, then counted seven from scratch after reboot.
Each of these requests produced zero disk operations. The
[worker tests](../keep_media/worker/README.md) cover longer text,
misleading answers and stale replies.

## Reading the records

The test ran with the study sources still uncommitted on `3d2c7904`,
using QEMU 10.2.1, Clang 21.1.8 and LLD 22.1.6. Both application
variants measured 37,888 bytes and 1,773 counted source lines including
the editor, owner, worker and both adapters. The recordings include OVMF
and source digests, public fixture IDs, whole-volume digests and block
traces. Each `io` entry names the operation, sector, length in sectors
and any injected result. The arrays have been condensed in the archive.
The bootstrap and recovery labels vary by run.

The [native controls](../../tests/native/keep_media.c) also cut each of
three records at all 18 sector boundaries. The
[USB controls](../../tests/native/keep_media_usb.c) check busy and
withdrawn ownership, a marker changing mid-write, malformed replies
and a failed synchronization before writing. These fixtures cannot
establish behavior on a physical Predator, on its USB stick, or with a
device that acknowledges persistence before retaining the data.
