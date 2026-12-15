# MS-DOS improvisation and follow-through

Two trials ran on fresh MS-DOS 4.00 disks with DOSBox-X on private Xvfb
displays. QEMU ran the POSITRON drive service on hart 1. Input came from
scripts acting on the disposable PCs. Only these synthetic sessions are
published. The revision in each transcript identifies the checkout before
the changes under test were committed.

Start `./positron dashboard` and open **MS-DOS · Improvisation** or
**MS-DOS · Sentry repair**. The dashboard replays the drive and controller
events. The private journals below add observations normally omitted from
the dashboard. The recordings contain no video or copies of the PC disk.

## The first worker establishes a fact

[Replay the handoff](http://127.0.0.1:8787/#bench%2Fresults%2Fdos-improvisation)
or inspect the [transcript](dos-improvisation/transcript.jsonl),
[journal](dos-improvisation/interventions.jsonl) and
[files read from C: after OFF](dos-improvisation/guest.json).

| Records | Observation |
|---|---|
| 21–24 | A missing command received a temporary page. The first worker printed a line naming Dock 17. DOS requested the next packet 36 ms after the hold began. |
| 26–28 | The second worker extracted the number from the opening, waited 1.5 seconds deliberately, generated DOCK.BAT and let the original command run. Release took 1,570 ms from the hold. DOS returned to the prompt 20 ms later. |
| 32–37 | After TYPE BERTH showed 17, a different missing command received a 2,065-byte COM file. The pre-EXEC hash matched the accepted file and an independent checker recognized the board. |
| 50–56 | The observer counted a descent through the cut tile and no crossing. On a second invocation the same binary matched and the observer reattached without another delivery. |

The batch file and BERTH contents are independently readable on the
stopped disk. The first response used a piped decision. The second used
the worker's local decision callback. The callback extracted the number
with `observation["event"]["first"]["text"].split()[1]`. No model service
was called. The intervals measure protocol progress in one run. They do
not measure display latency, model latency, reasoning quality or the
user's perception of delay.

## A failure survives the repair

[Replay the repair](http://127.0.0.1:8787/#bench%2Fresults%2Fdos-repair)
or inspect the [transcript](dos-repair/transcript.jsonl),
[journal](dos-repair/interventions.jsonl) and
[disk verification](dos-repair/guest.json).

| Records | Observation |
|---|---|
| 22–27 | The player typed DEEP. The operator supplied an earlier 1,984-byte build, SHA-256 prefix `ca395c1d`. DOS requested that revision through EXEC. |
| 36–42 | At sample 104 a sentry remained at (7,11) over a hole at (7,12). The checker reported failure. The end banner then obscured the board. The last failure stayed attached to that launch. |
| 44–51 | A scripted operator reacted to the failure by reserving the next DEEP. It supplied a batch file and corrected executable. DOS preserved the first revision as DEEP.OLD and ran FALL.COM, prefix `23b3c2a3`. |
| 64–65 | On the same cut, 148 samples included one descent, zero crossings and a final lower sentry position of (9,14). |
| 67–72 | A third DEEP used the corrected revision through its batch file without intervention. The checker recognized it again. The dashboard still reports the earlier fault. |

An earlier checker misread the red lettering and hidden floors under the
end banner. The checker in the repair recording treats a board with both
fixed ladder markers covered as unrecognized. This check applies only to
Deep Relay at the expected scale and palette. The operator had a prepared
repair. The experiment exercises detection, a targeted follow-up and
reobservation. It does not establish automatic diagnosis, generation of
the fix or state migration inside a running game.

## Repeat

1. Use the [live guide](../../worlds/dos/LIVE.md) to start the PC, attach
   the workers and try DOCK. Use a new number. Read it back through
   `TYPE BERTH` and again after reboot.
2. On a fresh trial type `CD GAMES` and `DEEP`. Supply the game with the
   checker as shown in the guide. Press D five times, W three times and X
   once. The cut is just to the right of the ladder. Wait about ten
   seconds for the sentry. Inspect `watch.json`. Escape and relaunch.
3. To inject a regression without shipping the obsolete executable, copy
   `worlds/dos/deep.asm` to a scratch location. In `advance` replace
   `call unsupported` with `jmp .patrol`. Assemble that copy as DEEP.COM
   on another disposable drive. Observe the same cut. This recreates the
   missing gravity rule with different bytes. The published old hash
   identifies the historical build.
4. In the operator's follow-up, promise `["deep"]` and exit the game.
   Use the next hold to supply a corrected version with a new name and
   retain the old one. The recorded wrapper is in the disk verification
   above. Inspect both revisions and the saved failure. The direct
   operator can package a wrapper and one checked executable together via
   `respond(folder, ticket, delivery(source, "GAMES", "DEEP.BAT"), checker=checker)`
   in [the host interface](../../harness/worlds/dos/assist.py).
5. Run `python3 -m unittest -v tests.test_dos_live` for deadline, stale
   decision, changed binary, transfer failure, observer and real boot
   regression checks. These include two launches through one batch file.
