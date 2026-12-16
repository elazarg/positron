# What survives a supervisor crash?

On 15 December 2026 four trials on one Linux host killed the Unix world
supervisor between two guest writes. In each trial a watcher reopened the
committed home with the same machine ID and a new boot ID. A client read
the first write exactly once. The second write never appeared. The previous
client lost its connection and received status 125.

These runs used three execution harts under QEMU, including one reserved
for owner recovery. The starting checkout was `5331b42` plus the accompanying
changes. The first run preceded a change to recheck backup contents before
publication. The first three preceded a change to reject hard links to
generated system files. A fourth trial exercised the final implementation.
The third trial includes the complete offline fixture.

## Reproduce

Use an unused directory. The [runner](../durable.py) creates its own
machine and kills its own supervisor through a Linux pidfd. It checks that
the process is a child of its watcher. No running user session is required.
Use the [Unix guide](../../worlds/unix/README.md#recover-a-durable-home)
for interactive recovery.

```sh
./positron build gate user-relay
python3 -m bench.durable --workdir run/durability-test
python3 -m bench.durable --verify run/durability-test
python3 -m unittest tests.test_durable
python3 -m bench.home_crash
python3 -m bench.durable_pressure --workdir run/pressure-test
```

Verify the full third recording offline, with no emulator or guest process.

```sh
python3 -m bench.durable --verify bench/results/durable
python3 -m harness.worlds.unix.durable bench/results/durable/machine
python3 -m harness.worlds.unix.durable bench/results/durable/spare
```

The published databases contain only the synthetic fixture and launch
metadata. Use the offline checker on these artifacts. Run fresh trials in
a separate work directory. Keep real home databases private.

## Observations

| Trial | Replacement ready, ms | File check finished, ms | Revision recovered | Original after rescue | Backup copy |
|---|---:|---:|---:|---:|---:|
| [1](durable/trial-1.json) | 1,061.969 | 1,558.654 | 7 | 9 | 8 |
| [2](durable/trial-2.json) | 1,068.734 | 1,602.208 | 7 | 9 | 8 |
| [3](durable/trial-3.json) | 1,068.123 | 1,545.905 | 7 | 9 | 8 |
| [4](durable/trial-4.json) | 1,048.805 | 1,594.531 | 7 | 9 | 8 |

The runner starts its host monotonic clock just before signaling the
supervisor. It checks the new descriptor every 20 ms. The first interval
ends when the runner sees that publication. The second includes launching
a client, verifying control, checking that the scratch file disappeared,
reading the symbolic link, appending through a hard link, reading the
renamed file and exiting. No latency guarantee follows from these samples.

1. The first client appended a marker, created a hard link, renamed the
   file into a directory, created a symbolic link and wrote a temporary
   file outside the home. It reported readiness and entered a long sleep.
   The runner then sent SIGKILL. The [first history](durable/machine/boot-000001/history.jsonl)
   lacks a close. No final verdict was synthesized.
2. The [replacement](durable/machine/boot-000002/session.json) rejected a
   client pinned to the old boot. A competing supervisor could not acquire
   the same directory. The [client](durable/client.json) confirmed that
   the scratch file was gone and the links still shared the original bytes.
   The runner took a consistent backup of the running home.
3. An ordinary shell and 18 children occupied all 19 ordinary task slots.
   The [provider receipt](durable/machine/boot-000002/transcript.jsonl)
   records occupancy at admission to the reserved console. That console
   read the committed value and appended a further change. After termination
   of the ordinary client and a clean shutdown, a [separate machine](durable/spare/boot-000001/session.json)
   recovered from the backup. Its home still had the earlier value and
   its machine ID differed from the source.

The [storage tests](../../tests/test_durable.py) also inject a transaction
abort between block writes and the manifest update, remove a committed
block, change a block, damage a namespace, cross block boundaries and
exercise a clean shutdown and reopen. They check that guest file links
and copies survive and generated system entries cannot be hard-linked
into the home or scratch space. An inconsistent home cannot be published
as an empty replacement.

As a separate transfer check, a new backup of trial 4 at revision 9
supplied just its `home.sqlite` to a clean checkout of the staged code
with the same BusyBox, gate and relay binaries. The rescue client read
all three lines through the symbolic link. The new boot closed at
revision 9 and passed verification. Transfer the backup before its first
boot. A machine with existing boots also needs their receipts for audit.

A restart limit check wrote a file on boot 1 and interrupted the
supervisor on each of boots 1 through 4. The watcher stopped with status
137 after three automatic restarts. A manual `--recover` pinned to the
original machine read the file on boot 5. The inspector reported four
`unclosed` histories followed by one `met` verdict.

### Crash during a storage transaction

The guest trial interrupts a command between committed system calls.
A [second experiment](../home_crash.py) targets a narrower interval
inside the storage implementation. It commits a 2 MiB file named
`before`, then renames it to `after` and replaces its bytes. It limits
the SQLite page cache to encourage dirty pages to spill. A statement
trace pauses the child just before the manifest update, after the block
updates in that same transaction. The parent checks for a rollback
journal, kills its own child and opens a new connection. In
[ten trials](durable/storage.json), the only name was `before`,
the revision was 1 and all 2,097,152 bytes matched the original file.
This exercise uses the guest inode implementation in a child process
without QEMU. It tests rollback at that chosen point on the local disk.

### No free guest blocks and an occupied hart

The [pressure trial](../durable_pressure.py) uses two execution harts.
An ordinary shell fills the virtual volume with scratch files, signals
readiness and enters a shell loop. The rescue console reads a free block
count of zero, attempts to allocate 16 KiB and observes a guest
`No space left on device` error. It removes one scratch file and writes
`rescued` to the home. The ordinary client is still present at this point.
After disconnecting it, the runner opens an ordinary shell, shuts down
cleanly and checks the file again on the next boot.

All [three trials](durable/pressure.json) reported 8,192 free 4 KiB blocks
after the repair and read back `rescued` after reboot. From host client
launch through rescue command completion took 548.007, 573.161 and
621.777 ms. These runs shared the host with the test suite. They measure
one BusyBox loop and virtual volume accounting. A full host disk, a
stalled shared provider or a task wedged inside the emulator could
still prevent access.

## Scope

The owner selected persistence for names reachable from the guest home.
Committed filesystem changes survive. CPU state, running jobs, open
descriptions, other directories and interrupted terminal requests do not.
There can be an interval with no supervisor available to record requests.
The experiment checks re-entry after the outage and leaves the old access
history incomplete. It does not establish uninterrupted access.

The live console still trusts the host account. The copied home could be
held separately. This experiment used the same host and account for both
machines. No independent host recovery, revocation policy, device failure,
host power loss or malicious alteration of all receipts was tested.
SQLite and the underlying filesystem supply the local transaction
guarantees. Digests detect inconsistent data under that trust model.
A full host disk or a wedged provider can affect both console paths.

## Note of 16 December 2026 on creation

The trials above start from a world whose first boot succeeded. They say
nothing about a first launch that fails. At that revision it could not be
repeated or recovered. The launcher created the database and its first
boot row, then saved the first home only when the provider mounted it. A
failure in between left tables with no committed home. `--durable` then
refused the existing directory and `--recover` reported a missing
manifest. A probe reproduced this with a session that stops before the
mount.

Creation now builds the database in a `creating-*` staging directory and
links it into place in one step. The published file holds the machine
profile and revision 1, the empty home. Every boot restores a committed
home, including the first. The numbers in the tables above are unaffected.
Revision 1 is still the empty home and later revisions count as before.
The published recordings still verify offline with the commands under
Reproduce.

```sh
python3 -m unittest tests.test_durable.CreationTests
python3 -m unittest tests.test_durable.LiveTests.test_launch_that_cannot_start_its_machine_is_recovered_with_its_identity
```

The first command needs no emulator. It stops a launch before publication
and before the first mount, repeats or recovers it, and checks that an
existing home is never replaced. A database with no committed home is
still refused, so a missing home is never replaced by an empty one. The
second command hides the emulator from a real launch, then recovers the
same machine twice and reads back a file. A directory left by the earlier
code in the failed state is not repaired. Power loss during creation and
a failure of the final directory sync are untested. The watcher still
stops when its first supervisor dies before publishing `current.json`.
Run `--recover` by hand in that case.
