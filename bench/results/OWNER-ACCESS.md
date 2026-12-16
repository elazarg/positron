# Regaining control of the same running world

Two local trials ran the [owner access contract](../../contracts/owner-access.json)
on a single execution hart under QEMU. The working tree was based on
`f3223d7`. The supervisor, client and evidence checker are committed
with the trial. No model was involved.

## Reproduce

Start in a built checkout. The first Unix launch needs the pinned BusyBox
package. See the [console guide](../../worlds/unix/README.md#keep-a-machine-running-across-consoles)
to try the machine interactively.

```sh
./positron build gate user-relay
python3 -m bench.owner_access --workdir run/access-trial
python3 -m unittest tests.test_owner_access
```

Verify the published evidence without a running machine or cached ELF.
The first command checks the original recording. The second checks the
[measured recording](#correction-16-december-2026) made after the terms
of a control receipt stopped being constants.

```sh
python3 -m bench.owner_access --verify bench/results/owner-access
python3 -m bench.owner_access --verify bench/results/owner-access/measured
python3 -m harness.worlds.unix.access contracts/owner-access.json bench/results/owner-access/measured/parallel
```

The [trial runner](../owner_access.py) expects the short-budget trial to
violate its contract. The individual access verifier exits 1 for that
trial. A structural error is a separate failure.

## What survived

The [first client](owner-access/parallel/client.json) wrote a fresh marker,
held an open descriptor and waited for a signal file. A second shell
renamed the file, read the marker, removed the name and created a
replacement. The open descriptor still returned the original bytes.
A third client produced output into a pipe that the caller stopped
draining. A fourth shell read the replacement while that writer was
alive. The runner then killed the writer's host client. A fifth shell
read the replacement and reported the same boot ID, UID and GID.

The [history](owner-access/parallel/history.jsonl) confirmed five of five
requests under the 2,000 ms budget. The second machine had a deliberately
infeasible budget of 1 ms. Its [client](owner-access/late/client.json)
still printed `recovered`. The [violation](owner-access/late/history.jsonl)
remained visible on shutdown.

| Request | Client saw the guest response, ms | Supervisor received confirmation, ms |
|---|---:|---:|
| Original reader | 189.337 | 199.529 |
| Rename and replacement | 388.076 | 397.950 |
| Output producer | 211.247 | 213.001 |
| Concurrent reader | 232.954 | 235.375 |
| Fresh client after termination | 247.748 | 250.160 |
| Independent 1 ms trial | 189.634 | 199.591 |

Intervals start in the connecting client just before socket setup. Both
processes use the same host monotonic clock. The budget ends at supervisor
confirmation, including persistence of the receiver receipt. Shell startup
for the requested command, process startup before connecting and the time
to first useful output are outside that interval. These six observations
cannot establish a worst-case bound.

## Correction, 16 December 2026

The table above comes from the first recording. Its `control` events state
`authorized`, `fresh`, `state_preserved` and `rights_preserved` as `true`.
The supervisor wrote those four values as constants and the verifier
accepted no other value. A [review](../../REVIEW.md#3-make-each-claim-independently-testable)
found this. The numbers and files of that recording are unchanged.

What the first recording did measure is the digest of each guest answer.
That digest covers the request nonce, the boot ID and UID and GID 1000,
and the receiver stored the same answer. A different answer ended the
console with no record of which part differed. Authorization rested on a
credential check at connection that left no record. Preserved state rested
on comparing the provider's tree object with itself, which could not fail.
The "unauthorized access" rule could not fire. So `met` for that recording
means five matching answers arrived within the budget. It does not show
measured authorization or preserved state. `bench.owner_access --verify`
now labels its terms "stated as constants, not measured".

The supervisor now records one reading per witness in every control
receipt and derives each term from it. The [contract guide](../../contracts/README.md#what-if-i-rename-passwd)
lists the readings. A missing reading leaves its term out and names it in
`unknown`. The verifier recomputes every term and rejects a record that
states anything else. A second pair of trials ran on the same host with
this supervisor. The working tree was based on `88c9df4`.

| Request in the [measured recording](owner-access/measured/parallel/history.jsonl) | Client saw the guest response, ms | Supervisor received confirmation, ms |
|---|---:|---:|
| Original reader | 215.091 | 215.858 |
| Rename and replacement | 483.033 | 484.460 |
| Output producer | 249.249 | 250.142 |
| Concurrent reader | 294.323 | 295.350 |
| Fresh client after termination | 316.566 | 317.118 |
| Independent [1 ms trial](owner-access/measured/late/history.jsonl) | 229.825 | 230.668 |

All four terms were measured and held on five of five requests, and on
the one late request. The late trial is still `violated` by its missed
budget. Other agents were running emulators on the host during these
trials, so the intervals are not comparable with the first table.

What the measured terms do not show:

- `state_preserved` means the marker written at launch was read back with
  its original value, by guest code and by the supervisor through the
  answering process. It identifies the namespace. It does not compare the
  content of any other file. The trial's own [client check](owner-access/measured/parallel/client.json)
  of a marker file across consoles is the only content evidence, and it
  sits outside the access contract.
- The provider reports UID and GID 1000 to every guest process. The
  readback passes through guest code, but in this adapter it can differ
  only if the provider or the guest userland changes.
- The host account that ran the trial also has UID 1000. `peer_uid` and
  the guest `uid` are separate readings that happen to share a value.
- Each counterexample changes one reading at the supervisor's boundary in
  [tests](../../tests/test_owner_access.py), using a real socket and a real
  file tree. No booted world has produced a false or unknown term. The
  live tests check that a booted world records all seven readings.

## Evidence and limits

The client accepts a challenge response produced by guest code reading
the world boot ID and numeric rights. It stores a [receipt](owner-access/measured/parallel/receipts/)
before acknowledging the response. The [supervisor](../../harness/worlds/unix/console.py)
reads the socket's peer credential again, reads the launch marker through
the answering process and hands these readings to the journal with the
guest answer and the receiver's digest. It releases the command only when
every term was measured and held. The [verifier](../../harness/worlds/unix/access.py)
reconstructs the obligations, recomputes each term from its reading, checks
identity and event ordering, recomputes timeouts, and cross-checks the
receiver data, [session summary](owner-access/measured/parallel/session.json),
transcript and contract. The trial separately checks the synthetic client
observations. The history omits command text and ordinary terminal output.
The trial's client file contains only its deliberately generated fixture.

Negative tests cover lost acknowledgement, removed and altered receipts,
an unexpected boot ID, changed rights, another namespace, a foreign or
unreadable peer credential, a malformed answer, a stated term that
contradicts its reading, an expired deadline and an unexercised world.
An unconfirmed command is held until the acknowledgement. An admitted
command may have taken effect before a later disconnect. The caller
needs evidence before retrying it.

The trusted host account, supervisor and local clock are shared failure
domains. A host writer could change every record. A matching boot ID and
file tree cannot prove every file stayed correct. The experiment exercises
a stalled reader and client loss within one world. It does not simulate
an ordinary login outage, preserve a dead shell, guarantee progress under
unbounded guest computation, observe all connection attempts that never
reach the supervisor, or recover from host or supervisor failure.
