# Operator connections

Opening a puppet or gate starts its machine and waits for a description.
If that fails, the rig closes its port and log and stops any QEMU it started.
An injected machine remains its caller's responsibility.
With no work directory supplied, scratch logs last until close or failed
startup. Supply `workdir` to keep the QEMU logs and gate's `port.bin`.
Normal shell sessions supply a directory under `run/`.

## Debugger transport

RSP command replies carry no request id. A lost acknowledgement or incomplete
reply ends that connection. The client drops the socket without sending a
detach or retrying the command on another stream. A write may already have
taken effect. Reconnect and check state before deciding what to do. A full
error or unsupported reply still leaves the stream usable.

A short asynchronous stop poll may time out while a hart runs. Poll again,
or interrupt it and wait for the stop reply. A timeout alone never establishes
that the hart stopped. A snapshot fails on partial or unavailable core
registers. CSRs missing from the target description are omitted.

Run `python3 -m unittest tests.test_rsp tests.test_operator_surface tests.test_serial tests.test_conformance`.
The socket tests cut commands at acknowledgement and reply boundaries and
check that no next command enters the stale stream. The startup tests fail
before the caller receives a rig. The QEMU tests use the normal emulator
transport and the gate image built by `python3 -m tools.build gate`.
These checks don't measure timing or loss on a physical UART.

## Gate frames

The gate can abandon a frame on a stalled UART. The host first gives
an incomplete body time to finish, including the transmission time of a
maximum frame at the configured baud rate. Later ticks do not extend this
deadline. On expiry it scans for a complete, CRC-valid successor and counts
the skipped prefix. Reply tags still have to match. No command is retried.

The deadline resolves a real ambiguity. Arbitrary payload bytes can contain
whole frames. On an unusually slow link an embedded frame in a delayed
body can look like a later frame. The offline decoder only takes this step
when its caller explicitly requests `recover()`.

Run `python3 -m unittest tests.test_protocol tests.test_serial` to check the
golden frames, fragmented data containing nested frames, and delivery after
a torn 4,080-byte reply on a quiet link and one carrying regular ticks.

### Waiting for the next event

A trap snapshot can fill the guest's serial socket before the next
heartbeat. While a QEMU session waits for user input or a worker, the
operator now pauses for at most 10 ms between reads. This leaves room
inside the gate's 50 ms stall limit. Renewal periods, command deadlines
and physical serial polling are unchanged. A longer host scheduling
pause can still lose a frame. Check `portdrops` on the gate.

Run `python3 -m unittest tests.test_local_agent.TestLiveExperiment tests.test_gate_boot.TestGateTransition`
with the current gate built. Check the first worker wake for the fault
PC and register snapshot. In the busy handoff, the first three harts
get long initial timer periods so the last hart handles PARK. Confirm
the running masks before testing rollback on a hash mismatch. A BUSY
reply fails the test. The provisional tests allow two guest seconds
to inspect the successor, then check the actual restored phase, authority
and cell. These are functional checks with scheduling margin. They
establish no upper bound on a physical machine's response time.

## Multi-frame writes

The gate splits pokes at 4,080 bytes. Each chunk gets its own record,
including the first one that failed. The shell and MCP report how many
bytes the gate already acknowledged. A lost reply leaves the last chunk
uncertain. Check the destination before retrying.

`python3 -m unittest tests.test_serial.TestPartialPoke` exercises a
12,240-byte write. In both cases 8,160 bytes are acknowledged. The third
chunk is refused in one case and applied without a reply in the other.

## Interrupted executable repair

`harness.heal.heal_executable_corruption` checks the frozen snapshot,
records the original damaged bytes and verifies the entire repaired
segment before resuming. The M3 controller records the plan before each
write, verification and resume, then marks completion. If an operation
fails, `HealInterrupted.progress` names the last phase, how many bytes
were confirmed and how many may have been applied. A failure before any
diagnosis leaves no plan.

With exclusive control of the same boot and the original trap, a replacement
can use the latest **Executable repair** note's state.

```python
from harness.heal import RepairProgress, heal_executable_corruption

pending = RepairProgress.from_json(note.args["state"])
repair = heal_executable_corruption(
    rig, trap, image, pending=pending,
    checkpoint=lambda p: transcript.note("Executable repair", state=p.to_json()),
)
```

The controller checks the original trap and image and reads the actual
context and segment. Only an ordered prefix of the offered corrections can
have landed. It writes only what is missing. A lost resume reply can be
retried if the exact original context is still stopped. A running hart,
different registers, unexpected bytes or a completed plan prevent a
second resume. Discard the plan on reset or a new trap. The port cannot
distinguish two separate traps with identical snapshots by itself.

Run `python3 -m unittest tests.test_heal` for before, partial and lost
write replies and lost resumes. Build `gate virtio-net http batch checksum`
with `python3 -m tools.build` and run `python3 -m unittest tests.test_m3_society`
for the normal repair and checkpoint order in QEMU. The interruption
tests use a deterministic memory rig.
