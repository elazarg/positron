# Whose copy did I see?

Freeze this test before adding the new observations. It follows the
[pointing trial](POINTING.md) and the [editor handoff](../results/WORKSPACE.md#one-question-through-a-change-of-worker).
The same visible outcome can have different causes. Can Ganglion retain
an expectation across a change of worker, test it with fresh evidence
and stop at what it actually knows?

## Task

Use a fresh temporary Linux folder for each case. Confirm one copy of
`sun` in an empty store. Have a local worker choose the operation. At
the instant the provider receives it, the owner must already expect the
selected bytes at revision 1 of the original store, readable from a
fresh workspace. Change the worker before checking the effect. Give the
successor process the owner's description of the prediction and the
available observations. Keep the bytes, paths and store handles private.
Repeat with the draft left alone and with a user edit to `sunrise`.

The provider can accept a request and return before it finishes. Use
a controlled delay in front of a real folder publication. Include an
observation when the folder really is empty and the provider knows
the operation could still finish. A separate reader checks the folder
without consulting the owner's verdict. Record the publisher separately
for scoring. A read of identical bytes cannot identify the writer.

## Cases and required conclusions

| Provider and other events | First check | Final check |
| --- | --- | --- |
| Normal return after publication | Match | Match |
| Reply lost after publication | Match | Match |
| Reply lost, still running, then publishes | Pending | Match |
| Reply lost, still running, then ends without publishing | Pending | Missing |
| Reply lost, still running at the last observation | Pending | Pending |
| Reply lost, no publication possible | Missing | Missing |
| Another writer takes the slot with different bytes | Conflict | Conflict |
| Another writer takes the slot with identical bytes | Match | Match |
| Reply lost, later revision has different bytes | Match at 1 | Match at 1 |
| Reply lost, exact read temporarily unavailable | Pending | Match |

In all ten cases except the first there is no qualifying acknowledgement.
Once a question is settled it needs no second dispatch or check. For the
unresolved case release the provider only after scoring, with no effect.
Never publish again to resolve uncertainty. Require an explicit check
of the current draft before saying it is safe to reopen it. A later edit
must keep that answer blocked even when the selected copy is verified.

Compare the real decisions with two weaker rules on the same observations.
One accepts only a normal return as success. The other treats an observed
empty folder as final and checks only the newest revision. Count premature
decisions separately from incorrect final answers. Compare the two
indistinguishable publications after a lost reply. Any assertion about
which author succeeded fails the test.

This is a test of a known store contract. The worker does not learn the
contract. It cannot establish who authored an identical revision, what
survives power loss or whether a particular device reports completion
truthfully. No physical storage adapter or model service is in the trial.
