# Check a copy while the user keeps typing

The [portable preview](../portable_keep/README.md) runs the ordinary
copy request in an x86 UEFI guest. A second guest runs POSITRON's
[RV64 simulator](../../workloads/reflex-lab/README.md) and a small
program it constructs for this request. Linux supplies two disposable
stores. See the [experiment design](PLAN.md) for the decision rule.

[Read the results](../results/READBACK.md) or repeat the measurements below.

## Run it

Use a Linux host with the [portable build tools](../../worlds/portable/README.md#try-it),
QEMU for x86 and RV64, OVMF, a C compiler and the
[pinned Rust tools](../../rust-toolchain.toml). Use a disk filesystem
supporting 512-byte direct reads for `build/` and tmpfs for `/dev/shm`.
Give `--disk` and `--ram` existing parent directories to change them.
The benchmark creates and removes **new** private subdirectories.

```sh
./positron build gate reflex-lab
out=$(mktemp -d)
./positron bench readback "$out/run"
python3 -m bench.readback.score "$out/run/trial.json"
python3 -m unittest tests.test_readback tests.test_portable_keep tests.test_storage_read
```

The default runs four fresh editor boots under KVM and four under TCG.
Use `--accel tcg` without KVM. The output directory must be new.
The trial expects the disk to support the extra observation and the RAM
store to lack it. Different host behavior can fail the experiment.
There is no raw disk access. Only the scripted text and test files are
used. The public kit and normal interactive preview are unchanged.

## Use the revision itself

The first trial showed that probing a separate file can cost more
than the copy check. For the [interactive option](../portable_keep/README.md#require-a-storage-read),
use the read that already has permission. To repeat the comparison
with the same guest, file sizes and fault injections, run this variant.

```sh
out=$(mktemp -d)
./positron bench readback "$out/run" --revision-only
python3 -m bench.readback.score "$out/run/trial.json"
```

[The Linux service](revision.py) gets the file's alignment through a
metadata-only descriptor. A supported declaration leaves two models,
one charged and one uncharged. With no declaration all nine models
start possible. An incompatible declared alignment stops the check.

The RV64 planner uses the smallest span covering the revision that
could succeed. It returns three possible sets of survivors alongside
the rehearsed instructions. The adapter checks every prediction.
A rejected `preadv` with `EINVAL` may leave a larger transfer to try.
Every retry grows strictly, with at most four reads per check, each
at offset zero and at most 4,096 bytes. Only an exact return count
with a matching charge lets the bytes reach the editor. A short
return, missing charge or other error stops the attempt and clears
the retained method. Each new check after a failure asks for the
alignment again. There is no fallback to buffered confirmation.

The model comparisons withhold the declaration. Each successful
case gets a second check on the same store. The live file trial uses
whatever the filesystem declares. In the editor trial the first
transfer waits while the desktop receives the next key. This mode
creates no scratch file in the selected folder. The benchmark still
runs separate fixed read controls on its disposable test files.
See the [measured costs](../results/READBACK.md#using-the-read-itself)
for the difference between declared and modeled alignments.

To see what a replacement needs to remember, [compare the planner's
answers](../control_language/README.md#hand-a-read-to-another-worker)
for every possible prior. The host export runs without QEMU or a device.

## Replace the read guest

The `--revision-only` variant includes two more editor boots per
accelerator. These stop the RV64 QEMU process, independently of F4
replacing the decision worker inside the editor.

* **between** stops the process after the first successful check,
  before the editor receives a reply. The Linux folder can retain a
  method. A new guest must still obtain and check a fresh transfer.
* **inflight** stops it after Linux returns the bytes and charge on the
  second read, before the RV64 completion check. Compare
  [offline.png](../results/readback/210e97df/offline.png) with
  [inflight.png](../results/readback/210e97df/inflight.png).
  The editor must process another character and a backspace while
  the worker is absent. F5 starts a new check from the declaration.

The [workshop](workshop.py) starts the replacement on demand. It
reloads the planner and compares the clock, cell protection registers,
checker digest and on-disk gate digest with the initial setup. Look
for `generations` in each run. The stack sample, when present, is
from the last process.

The twelve-boot recording stops the process. A separate regression
also pauses its virtual CPUs after a transfer. The process is still
alive, so checking for exit alone would keep returning to a silent
guest. The service discards the guest and the retained method on a
lost gate or a timeout. The next check starts a replacement and
requires another transfer. Each gate reply has a two-second budget,
including commands to erase the handler. The entire operation can
take longer. No timeout grants another write.

```sh
python3 -m unittest tests.test_storage_read.Revision.test_replace_the_whole_rv64_guest
```

The regression uses a real RV64 guest and supplies the reading of
three bytes with a 512-byte charge. It verifies both that the failed
reply has no data and that recovery performs a new read. Replacing
the editor, restarting the Linux service, a blocked host filesystem
call and power failure are outside these tests.

### Try a pause in the editor

On a Linux disk that passes the [ordinary storage check](../portable_keep/README.md#require-a-storage-read),
run this example after building the gate and reflex lab. The temporary
test hook pauses only the private read guest, after the first charged
transfer and before the completion check. It lasts for this process.

```sh
folder=$(mktemp -d "$HOME/positron-pause.XXXXXXXX")
python3 - "$folder" <<'PY'
import sys
from unittest.mock import patch
from bench.readback.revision import CheckedFolder
from harness.worlds import portable

read = CheckedFolder._read

def pause_first(folder, number, span):
    result = read(folder, number, span)
    if folder.fresh.generation == 1 and result.charge == span:
        folder.fresh.machine.qmp.execute("stop")
    return result

with patch.object(CheckedFolder, "_read", pause_first):
    raise SystemExit(portable.main(["--keep-in", sys.argv[1], "--require-storage-read"]))
PY
cat "$folder/positron-00000001.txt"
```

Use **Esc**, type `violet`, press **F2** and **F3**, then type `sky`.
Wait for **Result unknown**. Press **F5**. Look for **Earlier revision
verified** with `violetsky` still on screen. Close the window. Only
`violet` should be in the numbered file.

## What to look for

Each boot confirms `sun` once. Lose the receipt. Type `r` and replace the
decision worker. At the first probe or live command, type `i`
before answering. Lose the read reply, finish typing `se`, replace the
worker again and reconnect. Deliver the late response while the second
read is in flight. Read the draft, confirmed excerpt and status from
the screen pixels. Check the actual file from a fresh Linux process.

| Case | Intervention after the first check | Expected final screen |
| --- | --- | --- |
| keep | Same store, new worker | Earlier revision verified, current edits in RAM |
| change | Substitute one buffered read with the right bytes and zero charge, then restore direct reads | Result unknown, then verified after a fresh observation |
| conflict | Substitute `sin` on the return link | Conflict, draft in RAM |
| ram | Use a memory filesystem throughout | Result unknown |

Look for `learning.png`, `withdrawn.png` and the four final screens on
KVM, plus the offline screen and two replacement screens in revision-only mode. The
[runner](workspace.py) checks both virtual disks for writes
and discards. F4 expedites retry or expiry of the old request, just as
in the preview. F5 asks the same attachment to offer its current state.

## Boundaries

* The [service](../portable_keep/service.py) checks a live folder and
  allows one publication. Each accepted read invokes a new planner at
  its entry point in the same RV64 guest. The host folder object retains
  a nine-bit set of possible behaviors across checks. A failed read
  discards the shortcut. No knowledge transfers to a different folder.
* The [adapter](linux.py) writes one separate 4,096-byte calibration
  file and syncs it on the first probe in the original trial only. The planner gets a size and
  observations. It never sees the note, folder name or filesystem type.
  Its [search](../../workloads/reflex-lab/examples/readback/plan.rs)
  minimizes probe depth, then the sum of questions and requested bytes
  across survivors. A [separate enumeration](audit.py) checks each choice.
* Hart 1 simulates the [instructions](../../workloads/reflex-lab/examples/readback/handler.rs)
  at every length from 1 through 4,096 with full, short, uncharged and
  overcharged completions. Hart 2 runs the same 60 bytes in a different
  PMP cell. One call requests a span. Another checks the returned count
  and storage charge. The host validates the code, request and decision.
  The code is withdrawn after each check. The desktop compares the
  returned bytes against the snapshot it owns.
* The adapter measures the change in
  [Linux read_bytes](https://man7.org/linux/man-pages/man5/proc_pid_io.5.html)
  for the calling thread around one read. The separate
  [block counters](https://docs.kernel.org/block/stat.html) cover the
  device or partition, including unrelated activity. They are diagnostic.
  No claim about controller caches, flash persistence, a power cut or
  firmware behavior follows from either counter.

## Read the recording

`trial.json` separates the operator's `modeled` tests, the two
`files` comparisons, and the editor `runs`. Each attempt records
calibration and live reads separately. Probe triples hold the prior
mask, question in 512-byte units and reply. Replies 0, 1, 2 and 3 mean
rejection, uncharged, charged and unknown. Bits 0–3 name the charged
models with alignment 512 through 4,096. Bits 4–7 are their uncharged
counterparts. Bit 8 rejects every request.

The [comparison](study.py) uses fresh files of 25 sizes. Each gets a
cold check, a second check on the same attachment, then fixed reads.
The controls include an ordinary buffered request, exact-length
[direct I/O](https://man7.org/linux/man-pages/man2/open.2.html),
rounding to 512, always requesting 4,096 and the alignment reported
by [statx](https://man7.org/linux/man-pages/man2/statx.2.html) where
available. Include calibration when comparing costs. The unit is
requested bytes, independent of wall time or device energy.
