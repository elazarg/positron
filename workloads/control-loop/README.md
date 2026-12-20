# control-loop — simulated sensor and actuator

The RTC entry runs on a dedicated hart. Its alarm stays aligned to the original
period. The handler records scheduled release, observed IRQ entry, completion,
and skipped releases. The reversible actuator is a 64-entry RAM journal.
After the 64th sample, a late claim clears the RTC and completes the
interrupt without changing either the samples or the journal. To check
this boundary, run `./positron build gate control-loop` and
`python3 -m unittest tests.test_gate_boot.TestGateTransition -k rtc_sample`.
The test calls the guest handler with RAM standing in for the register
words, so it exercises the boundary independently of alarm timing.

A second entry exercises the same commit checks across a gate transition. The
planner has a private code cell and a shared proposal mailbox. Only the commit
hart receives the actuator journal as its I/O cell. The mailbox carries one
outstanding proposal. The journal owns the epoch, sequence, and last consumed
ticket. Each journal entry records sequence, epoch, and simulated output.

Run the experiment with `./positron bench control-loop --workdir run/control-1`.

The federation entry runs on two independent gates. A single pre-authorized
transfer binds the mission ID, both node IDs, resource epochs and last committed
sequence. The source permanently retires for this mission before publishing its
receipt. Losing the receipt leaves both nodes unable to commit. The source can
resend the same bytes, and the destination can accept them once. The trusted
host drives each virtio NIC through the operator port and controls frame loss.
Both endpoints make ownership decisions in guest code.

Run `./positron bench federate --workdir run/federate-1`. The transport model
allows loss, duplication and delay on a trusted link. Ownership state lasts
for the live machine session. Restart persistence and authentication against a
forging peer require additional mechanisms.
