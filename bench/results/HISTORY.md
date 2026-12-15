# Checking the source of guest instructions

The [owner](../../contracts/busybox.json) chose one static RV64 BusyBox
executable. The launch must reach a shell, dispatch each admitted image and
account for the executable pages of every loaded or inherited instance.
There is no duty to make every command work. This is the first live
adapter for [history/v1](../../contracts/README.md).

## Reproduce

From the repository root, build once and supply an unused work directory.
The [commands](../../contracts/busybox.commands) run inside the guest.

```sh
./positron build
./positron world unix --contract contracts/busybox.json --workdir run/pinned \
  --command "$(cat contracts/busybox.commands)"
python3 -m harness.worlds.unix.identity contracts/busybox.json run/pinned
```

Check the [published session](history/busybox/session.json) without QEMU,
a cached BusyBox executable or a network connection.

```sh
python3 -m harness.worlds.unix.identity contracts/busybox.json bench/results/history/busybox
python3 -m unittest tests.test_history
```

The verifier checks the supplied owner contract against the saved copy,
validates the [transcript](history/busybox/transcript.jsonl) and relay
blob, and compares every [event](history/busybox/history.jsonl) to its
transcript receipt. It reconstructs image lifetimes, checks the identities,
fork count, dispatch references and integrity comparisons, then recomputes
the verdict and checks the session summary. A missing close or inconsistent
receipt prevents certification. The transcript header identifies the base
revision of the working tree during the trial. The adapter and receipts
are committed together.

## Observations

| Guest operation | Observed result |
|---|---|
| Pipeline over 500 lines | Printed 500, 499 and 498. |
| Copy BusyBox into the home directory and execute it | Printed `copy`. |
| Change one byte of that copy without changing its length | Image refused on digest mismatch. The shell reported 126. |
| Execute a script directly | Image refused on size. The shell reported 126. |
| Use the shell to read the script | Printed `script`, then the parent printed `done`. |

The 40-event recording contains four image loads and four first dispatches,
twelve forks, sixteen matching executable page measurements, two admission
refusals and the opening and closing observations. The shell exited 0. The
contract was `met`. No model or provider substitution was involved. Counts
describe this recording. Scheduling and placement can change on a rerun.
The terminal assertions live in the [test](../../tests/test_history.py).
The transcript deliberately omits terminal contents and shared RAM.

Additional QEMU tests exercise a missing initial grant, a background wait
and a nonzero exit under two different owner rules. A guest rename of
`passwd` to `passwd1` fails in `/etc` under ordinary directory permissions.
It succeeds in the guest's writable home. The [access example](../../contracts/owner-access.jsonl)
models a successful rename followed by loss of ordinary login. It is a
hypothetical trace, with no claim of live recovery.

To see the distinction at a terminal, start the pinned world without
`--command`, enter `guest`, run `echo state > marker` and disconnect with
Ctrl-]. In an interactive trial the launcher returned 130, the history
remained pending and there was no final session receipt. A second launch
had no marker. Exiting that new shell normally produced a closed, met
history for the **second** machine. The first machine was never recovered.

In a separate memory fixture, a single changed bit in one private bank
changes its executable page digest. A simulated mismatch in the Unix
receipts produces `outside`. This exercise did not introduce a hardware
fault in QEMU. A change that disappears before measurement can go unseen.
The verifier trusts local observers. Someone able to rewrite all the
records can fabricate a consistent history. See the [Unix guide](../../worlds/unix/README.md#pin-the-userspace-image)
for the exact boundaries and limitations.

## Short owner access histories

An independent count of outstanding requests agreed with the evaluator
on all 7,776 length-five sequences over three event kinds and two worlds.
292 closed histories met the rules and 7,484 violated them. This checks
matching, repetition, ordering and the expiry of authority in a small
model. It assumes truthful facts and exercises no real login service.
Run this from the repository root to reproduce it.

```sh
python3 - <<'PY'
from collections import Counter
from itertools import product
import json
from pathlib import Path
from harness.history import History

owner = json.loads(Path('contracts/owner-access.json').read_text())
events = [json.loads(line) for line in Path('contracts/owner-access.jsonl').read_text().splitlines()]
ask, offer, proof = events[3], events[5], events[6]
worlds = ('w1', 'w2')
alphabet = [dict(e, world=w) for e, w in product((ask, proof, offer), worlds)]
counts = Counter()
for sequence in product(alphabet, repeat=5):
    h = History(owner)
    h.record(dict(kind='open'))
    pending = Counter()
    invalid = False
    for event in sequence:
        world = event['world']
        if event['kind'] == 'owner_request':
            pending[world] += 1
        if event['kind'] == 'control' and pending[world]:
            pending[world] -= 1
        if event['kind'] == 'offer_console' and not pending[world]:
            invalid = True
        h.record(event)
        for w in worlds:
            assert (h.decide(dict(offer, world=w)) == 'permitted') == bool(pending[w])
    h.record(dict(kind='close'))
    verdict = h.summary()['status']
    assert (verdict == 'met') == (not invalid and not sum(pending.values()))
    counts[verdict] += 1
print(counts)
PY
```
