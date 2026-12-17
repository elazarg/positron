# A common language for monitoring

A person moving from an editor to a machine trace should be able to
answer three questions at a glance. **Where am I? What happened? What
can I do next?** POSITRON's own displays give those answers a familiar
place. The work itself can look entirely different.

| [Linux workspace](../../worlds/native/README.md) | [Browser workspace](../../worlds/tab/README.md) | [Machine inspector](../dashboard/README.md) |
|---|---|---|
| ![Tk shows a verified revision from the RV64 guest](../../worlds/native/workspace.png) | ![The tab shows a verified browser revision](../../worlds/tab/workspace.png) | ![The inspector shows the recorded handoff](../dashboard/inspector.png) |

## Reading the display

- **Source.** The tilted orbit, minus and plus identify the operator's
  view. The header names the environment or session. The inspector also
  puts the selected record number and viewing mode beside the report.
  Recorded evidence stays dated to the selected record.
- **Now.** Lead with the observation. Put its evidence immediately
  underneath. A stored revision, a measured byte count or a trap address
  lets the reader check the claim. The current draft can change while
  an earlier revision is being saved.
- **Next.** Give an available action or a reason to wait. **Next save**
  names the proposed destination. It may differ from the last verified
  copy. An unconfirmed write takes precedence over the earlier success.
  In replay, **Next** offers inspection of evidence. It cannot issue
  a machine command.

The [Predator's observer](../cockpit/scene.py) supplies the reference
palette and the original arrangement of Now, detail and Next. The
[Ganglion progress protocol](../../protocols/progress.md) uses those
meanings for public updates. A local report stays local. Neither editor
publishes notes, paths or progress to the Predator.

| Cue on a dark background | Meaning | Examples |
|---|---|---|
| Cyan | Activity or an available action | Saving, checking, next step |
| Mint | Confirmed observation | Revision read back, buffer reassigned |
| Amber | Needs attention or remains uncertain | In memory, save unverified |
| Coral | Observed fault | Trap, refusal |

Keep the words visible without color. Use the same order when a narrow
display puts the readings side by side. The application chooses its own
type, content area, density, shortcuts and controls. A text console can
give the same answers in lines. A guest application can own every pixel.

## Implementation

The [workspace report](workspace.py) is shared by Tk and Python running
in WebAssembly. The editor decides whether its current text still matches
a readback. The report uses the byte count, the last result and the
operator's plan. It never sends a command or probes storage. The inspector
uses its own trace reducer.

The [web assets](__init__.py) and [stylesheet](monitor.css) are shared
by both loopback servers. Tk draws the orbit with the cockpit's drawing
routine. None of these files is required by the gate or the save policy.
The marks and colors convey familiarity. They provide no proof of identity
or authority.

See the [checks and screenshot commands](../../bench/results/WORKSPACE.md#monitoring).
