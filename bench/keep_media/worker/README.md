# Count the current draft offline

Press **F6** in the [USB study](../README.md). Count `sun`, add `rise`
and count again. The first report disappears on the first edit. The
next should say **7 characters / 1 line** and **Checked locally (extended)**.
Move the caret and the count stays visible. Edit the middle of the word
and the next count starts over. A confirmed copy of `sun` stays separate.

The keyboard shortcut makes the request explicit. The [worker](worker.c)
gets a turn number and one fact about the available counters. It can
ask to count the whole draft, or extend a previous checked total when
the old nonempty draft is an exact prefix of the new one. The owner
checks eligibility and accepts one proposal for the turn. The counter
counts logical line starts. The owner compares the live bytes with the
snapshot and independently counts line endings plus a possible final
unterminated line. A wrong answer spends the turn. A late reply cannot
consume a newer request.

The [hosted count](../../../harness/workspace.py) includes newlines in
the character count. The portable editor allows printable ASCII and LF
and expands tabs into spaces. Screen wrapping adds no lines. Checking
still reads the whole draft, so the extension experiment establishes
which prior work can be reused. Any speed benefit needs measurement.

## Check the result

From the repository root with Python and a C compiler, run

```sh
python3 -m unittest tests.test_media_worker
```

The [host test](../../../tests/test_media_worker.py) compares 4,103 answers
against the [hosted report](../../../harness/counts.py), including every
placement of LF among up to ten characters and five 4,096-byte drafts.
It checks 2,054 full counts and 2,049 extensions. The [C controls](../../../tests/native/media_worker.c)
exercise stale replies, wrong totals, an unoffered method, missed edits,
invalid input and a count while a confirmed copy awaits verification.

With the [guest prerequisites](../README.md), compare both accelerators
with the [recorded trials](../../results/KEEP-MEDIA.md).

```sh
out=$(mktemp -d)
python3 -m bench.keep_media "$out/kvm" --accel kvm
python3 -m bench.keep_media "$out/tcg" --accel tcg
```

The [guest check](check.py) reads pixels in an x86 UEFI guest with no
workspace volume attached. It checks the empty draft, a one-character
draft, a trailing LF, another line, an insertion before the last
character and deletion back to empty. The second line and the status
are checked together. The integrated study also runs with storage.

This synchronous worker, its cached draft and its report live in RAM.
It has no storage or radio interface. The guest uses a fixed rule on
the boot CPU and relies on firmware services for input and display.
The physical Predator and independent execution of untrusted workers
remain untested here.
