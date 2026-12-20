# Simulated control and resource ownership

All three timing windows used a 5 ms period, 64 RTC interrupts, and the same
QEMU guest and gate. The RTC handler sampled a synthetic alternating input,
inverted it, and submitted the output to a bounded RAM journal. Its next alarm
was scheduled from the previous deadline. A late handler advanced to the next
future release.

| Watchdog period | Injected delay | Maximum IRQ entry lateness | Maximum time from scheduled release to commit decision | Missed deadlines | Skipped releases | Commits |
|---:|---|---:|---:|---:|---:|---:|
| 100 ms | none | 156 µs | 242 µs | 0 | 0 | 64 |
| 20 ms | none | 138 µs | 254 µs | 0 | 0 | 64 |
| 20 ms | sample 32 | 212 µs | 6,276 µs | 1 | 1 | 63 |

There were zero operator commands between launch and park in each window.
In the fault run the expired command left the journal unchanged and later
commands resumed. The maxima describe this run of QEMU on this host. Changing
the watchdog period exercises the loop at two settings. Scheduling noise is
included in both measurements. [Samples and program hashes](control-v0/verdict.json)

## Replacement and rollback

A separate machine ran a planner with a private code cell and a proposal
mailbox. The commit hart held the actuator journal in its gate-fenced I/O
cell. Both the owner epoch and next sequence were checked at the commit point.

1. Epoch 0 committed sequence 1. A duplicate and an expired proposal were refused.
2. The first successor withheld acknowledgement. Its I/O permission read back as zero. The journal remained byte-identical through its first entry. After the deadline the predecessor resumed and committed sequence 2.
3. The next successor acknowledged locally and continued from sequence 3. Proposals under the retired epoch and an already consumed sequence were refused. Only values 11, 22 and 33 entered the journal.

The gate requires direct IRQ routes to be released for a world transition.
The rejection cases above use a separate machine from the timing runs.
[Authority transcript](control-v0/authority/transcript.jsonl)

## One loop across both transitions

A further single-machine run joined the periodic planner and protected commit
hart. The planner received its own code/mailbox cell, the RTC page and its
PLIC claim page. Each 10 ms IRQ produced a proposal with a one-period expiry.
Two candidate code cells were filled before sampling. At each boundary the
operator drained the outstanding request, parked the IRQ hart, released its
route, staged the generation-specific capsule, and invoked the transition.
The gate checked the full candidate image hash at activation.

The same machine committed 36 consecutive effects in three bursts. The
predecessor owned the first 12, recovered from a forced 200 ms rollback to
own the next 12, and passed the final 12 to the acknowledged successor. The
operator issued zero commands in each sampling window. From the last pulse
before quiescence to the first after rearming, the guest clock measured
**301.186 ms across rollback** and **91.318 ms across successful replacement**.
Both intervals include the observation window, operator round trips and route
setup. The sensor was quiescent during the gaps. Continuous IRQ delivery across
replacement remains open. [Integrated handoff verdict](control-handoff-v0/verdict.json)

## Two-node transfer

Two independent QEMU machines each ran a gate, a commit endpoint and a
virtio NIC. A trusted host drove the NIC queues, connected the Ethernet
cables, and controlled packet delivery. The endpoints made the commit,
retirement, and acquisition decisions in guest code.

The source committed sequence 1, installed a successor with a real gate
transition, then committed sequence 2. It retired epoch 7 before emitting
the release frame. The host dropped that frame. Both nodes refused a commit
during the partition. Retrying produced a byte-identical receipt. The
destination rejected a receipt for a different mission, accepted the original,
and committed sequence 3 under epoch 8. Replaying the frame and resubmitting
sequence 3 produced no further journal entry. The source stayed retired.

The source and destination transcripts identify the same frame by its hash.
The destination receipt also identifies the source send record. This is a
one-way transfer with both machines alive and a trusted transport. Cold
restarts, forged receipts and physical actuator behavior remain open.
[Two-node verdict and causal record numbers](federate-v0/verdict.json)

### Keeping both gates attended

The original recordings above predate a change to the federation runner.
Booting a peer or staging a successor can keep the host busy on one node
for longer than the other gate's ten-second silence window. The unattended
gate then parks its commit hart. Further mailbox reads still succeed, but
the completion ticket stays at its previous value.

The [current runner](../federate.py) drains each ready node's UART and uses
the gate rig's read-only renewals while foreground commands are idle. A
`federation gate lease` note in each new transcript counts the reads and
answers. The gate's silence rule, the three-second ticket deadline and the
eleven transfer checks are unchanged. A busy gate can still refuse the
guest's local acknowledgement during source replacement, which fails the
trial. The single-machine RTC trials still run with renewals disabled.

The [live tests](../../tests/test_control_loop.py) include a separate
destination check. It uses a 20 ms watchdog for a two-second silence
window, leaves foreground commands idle beyond that window, then requires
an answered renewal and a second refusal from the waiting endpoint.

## Reproduce

Run from the repository root with the build prerequisites and QEMU installed.
Choose fresh work directories for each run.

```sh
./positron build
./positron bench control-loop --workdir run/control-1
./positron bench control-handoff --workdir run/handoff-1
./positron bench federate --workdir run/federate-1
python3 -m unittest tests.test_control_loop
```
