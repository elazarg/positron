# Can a workspace learn how to check its copy?

**29 December 2026 · Protocol before the integrated trial.** Join the
[portable copy preview](../portable_keep/README.md) and the
[resident simulator](../../workloads/reflex-lab/README.md). The live
peripheral is a storage device behind a Linux filesystem. The operator
gets a narrow read interface. The desktop and the operator still run
in separate QEMU machines.

## One extra condition

Keep a confirmed revision while the user edits the draft. For this
experiment ask for a stronger observation than matching file contents.
Require Linux to charge the thread for the requested span of a fresh
direct read. Preserve **result unknown** if that observation is missing.
The workspace still checks the attachment, read number and every byte.
Only the workspace can confirm a write. There is no second publication.

A preliminary check on the ThinkPad informed this choice. A tiny regular
file could return the same bytes from both a disk filesystem and a memory
filesystem. Even opening with `O_DIRECT` did not distinguish them. We
could see different increments in `/proc/thread-self/io` under
`read_bytes`. A short direct request could also fail with `EINVAL`.
This is a Linux accounting experiment. The counter gives no guarantee
about drive caches, power loss or the contents of physical cells.

## What the operator can learn

Use one private 4,096-byte calibration file on the same filesystem,
separate from the revision. Grant the planner up to four read-only
questions at offset zero with a page-aligned buffer. Allow spans of
1, 2, 4 or 8 units of 512 bytes. Each question returns one observation.

* The direct request was rejected.
* The expected bytes arrived with zero storage charge.
* The expected bytes arrived with a charge equal to the span.
* Anything else ends calibration without a proposal.

Supply nine possible behaviors. One rejects every span. The others
require a multiple of 1, 2, 4 or 8 units and either charge every accepted
span or return bytes without a charge. Keep all behaviors consistent
with observed answers. Probe only until all survivors agree on the
smallest charged request covering **this** revision, or all say it is
unavailable. Minimize worst-case probe count, then total probes across
equally weighted survivors, then total requested probe bytes. Break
remaining ties in favor of the smaller question.

Generate RV64 instructions rounding a length up to the strictest
surviving alignment. Rehearse them with the resident simulator, including
the decision to forward a completion. Execute the same bytes in a second
isolated cell. The adapter must check the command and the live result
independently. Never forward calibration data. Retain learning only for
the same live attachment. A fresh worker may use it, but must get a fresh
read. Withdraw the assumption after an unexpected outcome.

## How to challenge it

* Exercise the nine supplied behaviors and invalid replies. Check the
  questions independently and test all revision lengths from 1 to 4,096.
  A larger revision can need less knowledge about small transfers.
* Compare real held-out files at and around alignment boundaries. Count
  calibration separately. Include rounding to 512, always requesting
  4,096 and an ordinary buffered read. A fixed rule may win.
* Run the unmodified VM preview under KVM and TCG. Confirm `sun`, lose
  the write reply, keep typing `sunrise` during the check, replace the
  worker and lose a read reply. Check the displayed text, the exact file
  reopened by a fresh process, and both guest disks for writes.
* Repeat with a RAM store. After a successful calibration on disk, also
  switch a live read to buffered I/O without telling the planner. Record
  what Linux actually charged. Check for refusal, fresh calibration and
  recovery on the original path. A correct byte string alone must never
  satisfy the extra condition.

Use synthetic text in disposable folders. Keep the public kit, removable
media, raw devices, other user files and physical input outside the trial.
No result here establishes a link between two physical computers.
