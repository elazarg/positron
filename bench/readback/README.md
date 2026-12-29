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
python3 -m unittest tests.test_readback tests.test_portable_keep
```

The default runs four fresh editor boots under KVM and four under TCG.
Use `--accel tcg` without KVM. The output directory must be new.
The trial expects the disk to support the extra observation and the RAM
store to lack it. Different host behavior can fail the experiment.
There is no raw disk access. Only the scripted text and test files are
used. The public kit and normal interactive preview are unchanged.

## What to look for

Each boot confirms `sun` once. Lose the receipt. Type `r` and replace the
decision worker. When the resident asks its first question, type `i`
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
KVM. The [runner](workspace.py) checks both virtual disks for writes
and discards. F4 expedites retry or expiry of the old request, just as
in the preview. F5 asks the same attachment to offer its current state.

## Boundaries

* The [service](../portable_keep/service.py) checks a live folder and
  allows one publication. Each accepted read invokes a new planner at
  its entry point in the same RV64 guest. The host folder object retains
  a nine-bit set of possible behaviors across checks. A failed read
  discards the shortcut. No knowledge transfers to a different folder.
* The [adapter](linux.py) writes one separate 4,096-byte calibration
  file and syncs it on the first probe. The planner gets a size and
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
