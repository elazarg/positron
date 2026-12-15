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

```sh
python3 -m bench.owner_access --verify bench/results/owner-access
python3 -m harness.worlds.unix.access contracts/owner-access.json bench/results/owner-access/parallel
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

## Evidence and limits

The client accepts a challenge response produced by guest code reading
the world boot ID and numeric rights. It stores a [receipt](owner-access/parallel/receipts/)
before acknowledging the response. The [supervisor](../../harness/worlds/unix/console.py)
checks the reply and the original filesystem object. The [verifier](../../harness/worlds/unix/access.py)
reconstructs the obligations, checks identity and event ordering, recomputes
timeouts, and cross-checks the receiver data, [session summary](owner-access/parallel/session.json),
transcript and contract. The trial separately checks the synthetic client
observations. The history omits command text and ordinary terminal output.
The trial's client file contains only its deliberately generated fixture.

Negative tests cover lost acknowledgement, removed and altered receipts,
an unexpected boot ID, an expired deadline and an unexercised world.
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
