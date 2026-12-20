# POSITRON machine inspector

From the project root, run `./positron dashboard --open`. The server binds to
[127.0.0.1 on port 8787](http://127.0.0.1:8787/). Use `--port 0` for a free
port or `--read-only` to disable all browser commands. It uses the Python
standard library and serves all assets locally. Replay needs Python 3.13
or later, a browser and the project checkout. When the server is already
running, open the printed address in another tab.

![Replay of an Exchange handoff showing three active harts, physical grants and 106,569 verified frames](inspector.png)

The [monitor](../monitor/README.md) in **Controller** shows the source
and record number, the observation at the cursor and a next action.
At a trap, refusal or unknown outcome the selected event takes precedence
over an earlier successful stage. **Refused** means the machine or backend
gave a reason. **Unknown outcome** means that a command may have landed,
for example when a reply was lost. Inspect the affected state before
retrying. Replay reports such a record before issuing commands. Diff cannot
establish agreement from two missing replies. **Paused** refers to the view
of a live session.

Check the classification with `python3 -m unittest tests.test_dashboard.RecordingTests tests.test_transcript.TestUnknownOutcomes`.

## A short demonstration

1. Under **Sessions**, choose `bench/results/exchange-v0/adapt`. The first
   view shows the last working state recorded before shutdown. Enable
   **Pause on fault** and press **Play** to replay from the beginning.
2. Watch the replacement start on hart 3. At record 170, the original worker
   on hart 2 tries a write after losing its grant. Select the trapped hart,
   then **Last trap**, to inspect the fault address and saved registers.
3. Step forward to record 172. Hart 2 now runs a new job on the spare
   buffer. The producer and replacement still have access to the frame.
   Click the chart to jump to a counter sample.
4. Switch to the **HTTP service** recording and open **Drivers & I/O**.
   Compare the network device at `0x10008000`, its interrupt on PLIC 8 and
   the driver's entry addresses. A listed bus slot can be empty. A named
   driver comes from an inventory note. Click through to the evidence.

On the default port, jump directly to [the protection fault](http://127.0.0.1:8787/#bench%2Fresults%2Fexchange-v0%2Fadapt?record=170)
or [the HTTP interrupt route](http://127.0.0.1:8787/#bench%2Fresults%2Fm2-exit%2Fpositron?record=61).
Record numbers are local to one transcript. A link to a private run works
only on a server with that same recording.

The slider advances by record. Playback uses recorded elapsed time, with
speed controls from 0.25× to 10×. Left and right step through records and
Space toggles playback when the page has focus. Selecting a record pauses
the view. **Follow live** returns to the newest record. Pausing, including
on a trap or refusal, always leaves the running machine alone.

**Trace** searches commands, events, messages and their decoded fields.
Choose **Faults & refusals** to include rejected controller actions. Select
a row and use **Copy record link** to reopen the same evidence on this
server. **Save trace** downloads the loaded records as decoded JSONL. It
includes derived fields and represents large integers in hex to preserve
all 64 bits. Keep the original transcript and adjacent blob directory for
machine replay.

## Run and operate a guest

With the project toolchain and QEMU installed, build the four images once.

```sh
./positron build gate exchange exchange-planner exchange-lanes
./positron dashboard --open
```

Select **New demo** and **Tangled layouts**. Try **Plan**, **Replace**,
then **Watch**. In a mixed workload, try **Plan** then **Reclaim**.
**Auto** uses the built-in local controller. No AI service is connected.
**End demo** drains the workload, checks the final frame and retains the
run under `run/demo-*`. Closing a browser tab leaves the guest running.
Use **Current demo** to return or stop the server with Ctrl-C to finish it.

The browser can also join a [live Exchange console](../../workloads/exchange/README.md)
started in a terminal. Each new trial is a separate recording. The browser
can send six predefined commands to the active console, and can only end
the demo its own server started. Use the terminal for custom code, changes
of workload and quitting an independently launched guest.

```sh
./positron bench exchange --live --workdir run/example
# From a second terminal, use the actual directory printed by the first.
./positron bench exchange --send run/example say 'Testing a candidate in private memory.'
```

To follow a [Unix session](../../worlds/unix/README.md), start
`./positron world unix`, log in and select the session in the browser.
Use **Controller** for the latest dispatch counts, process list, service
revision and fulfillment activity. These sessions are observation-only.
The same viewer can read other port transcripts under `run/` and
`bench/results/`. Paths are relative to the project root.

Start [MS-DOS](../../worlds/dos/README.md) with `./positron world dos`
and select the printed `run/dos-*` directory in **Sessions**. The screen
and input belong to the separate DOSBox-X window. The inspector observes
hart 1, its mailbox and cache, cumulative bytes read and written, write
grants, cache hits and misses. **Controller** marks queued imports,
`LOAD` and shutdown. The [sample recording](../../bench/results/DOS-v0.md)
contains the drive trace across a reboot.

## DOS interventions

Open **MS-DOS · Improvisation** or a live DOS session. The controller
counts accepted files, launches with matching digests and faults. History
shows the ticket, issuing role, revision prefix and timing where available.
Select **Faults & refusals** for observer failures, missing observers,
timeouts and changed revisions. A new successful launch keeps earlier
failures visible. Only the local operator gets the full [private
journal](../../worlds/dos/LIVE.md#supervision-and-recovery).

For [program decisions](../../worlds/dos/EVOLVE.md), open **MS-DOS · Live
decisions** or **MS-DOS · External operator**. Hart 1 still serves C:.
Hart 3 runs native decisions for a cooperating program. **Program decisions**
in the controller history groups the observations by launch. Select an
acknowledgment or retention time to inspect its record. The changed count
covers the last rule generation at the cursor. It counts acknowledged
nonlocal actions. The maximum duration includes loading and evaluating the
code, including probes. The figures update at transitions and once per
second during active play. Independent screen observations remain separate
from these counts.

Open **MS-DOS · Control discovery** and select the controller history.
The **Control discovery · BIOS** table lists the polling site, input
probe count, movement step and two discovered word offsets for each
launch. Select a row to jump to its discovery record. Screen matches
compare visible positions against a short history of reported state.
Two-word polls count reports after the DOS extension stopped sending
the full program image. See the [experiment](../../bench/results/DOS-DISCOVERY.md).

## Publish state from a controller

A controller that owns a `Transcript` can publish plain text and a JSON
snapshot with the existing note API. Use the writer that already records
the session so messages stay ordered with their supporting evidence.

```python
log.note("Testing a new worker on separate input", source="controller",
         state={"phase": "validation", "accepted": 7, "required": 10})
```

**Machine** shows the latest message and **Controller** shows the latest
published state at the cursor. The history lists up to 150 recent entries
per panel. Older messages can be found under **Trace**. A state object
replaces the previous snapshot. A text-only note leaves it intact. The
dashboard renders messages as text. It does not execute content from notes.

## Reading the evidence

- The browser polls the selected workspace transcript for complete new lines
  about every 700 ms. A live Exchange console has a control socket. Other
  workspaces are considered active while their open log has recent writes
  (within six seconds). A quiet machine can temporarily appear as a replay.
- Each live Exchange console reads the device tree once at startup and samples
  stream counters on its two-second idle check. After handoff it also samples
  the new job's counter. Viewing a session adds no gate commands.
- The Unix provider records process names, IDs, scheduling state and counters
  at dispatch boundaries about once per second. Short processes can fall
  between samples. These samples omit terminal text, arguments and environment.
- The map reconstructs the last observed launches, tick masks, grants, routes,
  traps and inventory. Role labels use the recorded entry points, launch
  arguments and known workload conventions. Lines denote access or wiring.
  Animation indicates playback or live tracking, without measuring traffic.
  The PC is the last recorded launch or snapshot. Grant labels describe
  observed CPU permissions and make no claim about DMA.
- Device discovery and workload counters depend on recorded reads and their
  content-addressed blobs. Missing evidence stays unavailable. Earlier
  recordings may lack controller messages or process samples.
- A local user who can reach the server can read the transcripts. They can
  contain memory data, paths and operator notes. Keep the listener local,
  avoid putting secrets in messages, and use read-only mode for observation.

## How the inspector works

[Discovery and decoding](data.py) find regular `transcript.jsonl` files
under the two recording roots. A directory named `machine` usually takes
its parent trial's name in the picker. The server checks adjacent blob
lengths and hashes when decoding payloads. It needs a complete captured
device-tree read to list hardware. The browser reconstructs the map up to
the selected record, including the last observed running mask, hart
launches, traps, PMP settings and interrupt routes. This works with an
unchanged gate and existing port logs.

[The loopback server](server.py) exposes a small local HTTP interface to
[the browser](static/app.js). The two read endpoints return JSON.

| Request | Response |
|---|---|
| `GET /api/sessions` | Available recording IDs, session metadata, command availability, server-owned demo ID and a per-server command token. Refresh this list to discover a new run. |
| `GET /api/trace?id=ID&offset=N` | Complete rows, next byte offset, whether to reset accumulated rows, whether more batches are ready, device-tree evidence when decoded, and any warnings. URL-encode the session ID and start at offset zero. |

Read batches until `more` is false, then use the returned `offset` on the
next poll. An incomplete last line is retried at its original byte offset.
If a file shrinks behind the cursor, `reset` tells the client to discard its
old rows. A byte offset and a transcript sequence number are different.

Browser writes use same-origin JSON requests with the server's
`X-Positron` token header. `POST /api/start` takes a `kind` of `mixed` or
`tangled`. `POST /api/command` takes the live session `id` and an `action`
of `plan`, `watch`, `auto`, `replace`, `tune` or `reclaim`. The server
forwards one action at a time to the console's Unix socket.
`POST /api/stop` takes the server-owned session `id`. Read-only mode
refuses all three. The token and origin check guard browser requests.
Other local clients can read the token. Use this service on a trusted host.

## Troubleshooting and checks

| Symptom | Check |
|---|---|
| The page opens an old recording | Choose **Sessions** after the guest has started. A Unix session begins recording after login. Use the actual path printed by the launcher. |
| The guest keeps running while the display is still | Look for **Follow live**, switch back to the visible tab and check for new complete lines in the transcript. The browser suspends polling in a hidden tab. |
| Controls are missing | Confirm the session is a live Exchange console, the server allows writes and the view follows live activity. A batch exits after saving its result. |
| A grant, device or counter is missing | Step past the relevant read or write, check warnings and validate the original recording with `./positron replay PATH --rig none`. Keep the blob directory next to the file. |
| A command link opens the wrong recording | Check that the host, port, session path and sequence number match. Workspace recordings stay local to the checkout. |

Run `python3 -m unittest -v tests.test_dashboard` from the repository root.
The tests cover partial writes, corrupt blobs, precision of 64-bit values,
routes and device discovery, local access checks and the live demo lifecycle.
The lifecycle check needs QEMU and the four images listed above. For a
browser check, repeat the recorded example, then launch a live demo, publish
a message and verify it survives pause, rewind and return to live view.

## Live optimization

Choose **Live optimization · Continuous** or **Live optimization · External
advisor** and open **Controller**. Each strip shows up to 96 eight-call
windows for one layer. Height is median latency on a log scale. Green
marks the cheapest estimate for the observed context, amber another
profile and violet an external proposal. Click a bar to seek and inspect
the measurements, estimated costs and next choice. A proposed next choice
at the end of a recording may never have run. [Try it live](../../worlds/dos/OPTIMIZE.md).

Open **Live synthesis · 21 strategies** and choose **Controller**. The
generated code table shows each installation, its pass, the number of
completed calls in that pass, XOR shifts, decision location and code
size. Select a digest to inspect the typed description and emitted bytes.
[The benchmark](../../bench/results/SYNTHESIS.md) explains the controls.

## Controller replacement and rehearsal

Open **Operator replacement · All replies** in Sessions. The controller
panel distinguishes the active generation from earlier failed and
unresolved ones. In Controller, inspect **Change prepared**, **Worker
killed** and **Mission evidence**. Compare **Operator replacement ·
Sampled replies** and **Diagnostics · No change needed**. The two
**Rehearsal** sessions show the verdict from each disposable PC.
The [measurements](../../bench/results/CONTINUITY.md) include the
checks that can be reproduced independently of this display.
