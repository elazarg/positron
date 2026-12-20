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

## Multi-frame writes

The gate splits pokes at 4,080 bytes. Each chunk gets its own record,
including the first one that failed. The shell and MCP report how many
bytes the gate already acknowledged. A lost reply leaves the last chunk
uncertain. Check the destination before retrying.

`python3 -m unittest tests.test_serial.TestPartialPoke` exercises a
12,240-byte write. In both cases 8,160 bytes are acknowledged. The third
chunk is refused in one case and applied without a reply in the other.
