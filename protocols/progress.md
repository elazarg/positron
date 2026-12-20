# Ganglion progress, version 1

Use one stream to tell the person at the machine what is happening,
what the controller observed and what comes next. Report a start,
a change of plan or blocker, and a result. Give a concrete observation
such as a measured count or a failure stage. A running task can report
a new measurement when it changes the decision. Avoid flooding the
four-row history with polls.

The [writer](../bench/operator/progress.py) runs on the ThinkPad today.
It accepts the same public records for radio work, input, tests or
other jobs. A producer needs no Bluetooth credentials. Only the writer
handles the session. The receiver stays in place. The generation 13 dashboard adds a
retained Wi-Fi report. The writer still needs an explicit producer
and a live connection to publish to the Predator.

On the [V13.1 USB dashboard](../gate/x86/touch/README.md#dashboard-boot),
the boot scene omits `NEXT` to show guidance for the selected device
and view. Every progress record supplies a next step. It takes precedence
until the next record or a fresh scene. The first log entry replaces
the shortcut list. A third status
message takes the place of the view buttons and disables their hit
targets. Tab still switches views. Input devices update their own
cards locally. Keep their counters out of the activity stream unless
they are the result of the task.

The [monitoring guide](../harness/monitor/README.md) shows how the
same reading order works in the Linux window, the tab and the inspector.
Those local displays require no writer or connection. The public wire
format and field limits below remain unchanged.

## Try a stream

From the repository root, run the example in monitor mode. Each output
line contains the event, UTC publication time, encoded byte count and
delivery result. This mode makes no hardware connection.

```sh
python3 -m bench.operator.progress <<'EOF_PROGRESS'
{"v":1,"seq":1,"source":"Input","state":"running","now":"Checking mouse","evidence":"No USB reports yet","next":"Read port state"}
{"v":1,"seq":2,"source":"Input","state":"blocked","now":"Mouse absent","evidence":"No device on port","next":"Use touchpad"}
EOF_PROGRESS
```

To post **actual** observations to the confirmed generation 12 or 13
dashboard, pipe the same format to the writer below. Use a dedicated
stream of displayable messages. Keep private data, raw command output,
session information and local input out of the stream.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.operator.progress \
  --session "$XDG_RUNTIME_DIR/positron-touch.key" < run/progress.jsonl
```

The command locks and connects for each event. It releases the session
before waiting for another line. When the job already owns Bluetooth,
share its operator instead. A single writer serializes events from
different sources. Report only at boundaries where the dashboard is
active. Finish device cleanup before reporting an error.

```python
from bench.operator.progress import Progress

progress = Progress(op)
started = await progress.report("Input", "running", "Checking mouse",
                                "No USB reports yet", "Read port state")
```

The [Wi-Fi loader](../bench/wifi_load.py) implements this pattern with
`--progress`. It publishes before the cycle and after cleanup. A
[resident station](../bench/WIFI.md#resident-station) can also report its
first verified round trip while the connection stays open. Its operator
uses `Progress(op, companion=(version, digest))` with the version and
body digest of the exact release it activated. Both status reads must
see that companion in state 2 on the service receiver, with the
generation 13 dashboard still in the foreground. The owner of the
existing connection sends the edit. A separate process cannot attach
to a running station to publish. The
monitor receives records on standard error and the ordinary trial
result stays on standard output. A missing final update leaves the
previous observation on screen. The UTC time dates the report. A
running label can outlive the task if the writer disappears.

### Repeated edits with a companion

The companion writer reads the immutable receiver ID and the `PAD1`
marker together on diagnostics page 1. It uses that ID for one writer
on one continuous connection. A changed client, transport or retry count
stops the writer. Start a fresh writer only after checking the station
and dashboard again.

Each edit still takes two fresh snapshots. Each reads the active release
record, the program's own version, keyboard focus and dashboard status.
The writer checks the companion digest, sequence and receipt, verifies
the retained Wi-Fi text and requires one new edit on the same frame.
The compact snapshots omit media status and pointer statistics. These
remain available in the full supervisor reports. The writer does not
cache the card or the state of the active program.

The [Wi-Fi comparison](../bench/WIFI.md#timing-the-dashboard-checks)
includes the separate keyboard check that lets a guide arrive while
local typing has focus. On the first visible card it takes 12 calls,
then 11 for each subsequent card. The standalone progress command
continues to take full snapshots.

### Notebook guest

The [generation 17 experiment](../bench/results/WORKSPACE.md#sharing-the-notebook-with-a-background-service)
uses the same Wi-Fi edit and receipt check. Its [guest writer](../bench/operator/note_companion.py)
retains one observation at its original UTC time. It checks keyboard
focus first. If a note or the private pad is open, it waits without
sending a text action. When the dashboard returns, the writer checks
the connection and the exact signed service, issues the edit once and
checks the card, sequence, receipt and edit count. A changed connection
or an uncertain result ends the attempt. The normal progress command's
supported physical builds are unchanged.

## Contract

Each input is a UTF-8 JSON object on one line of at most 1,024 bytes
including its newline. Use exactly these fields, once each.

| Field | Meaning |
|---|---|
| `v` | Integer 1 |
| `seq` | Consecutive positive 32-bit integer starting at 1 per writer stream |
| `source` | Short public component or job name |
| `state` | `running`, `passed`, `blocked`, `failed`, `unknown` or `paused` |
| `now` | Current activity or outcome |
| `evidence` | Why the controller thinks so, including scope such as guest or hardware |
| `next` | Next check, recovery action or reason to wait |

Use `blocked` for a known prerequisite, `paused` for a deliberate
stop and `unknown` when the effect could not be established. Text
must be nonempty printable ASCII with no outer whitespace. The
writer rejects unsupported fields, duplicate keys, missing sequence
numbers, old messages and overflow. It never truncates the evidence.

The writer sends one authenticated text action using operation 12.
The default offset is 9. Wi-Fi on generation 13 uses offset 17. For the second example, the payload with a sample UTC time
is the following four uppercase lines, separated by LF with no final LF.

```text
NOW MOUSE ABSENT
NEXT USE TOUCHPAD
DETAIL NO DEVICE ON PORT
LOG 12:00:00 INPUT BLOCKED / MOUSE ABSENT
```

The whole edit must fit in 128 bytes. NOW and NEXT each allow 88
characters, DETAIL allows 44, and the log after its timestamp allows
52. The log combines source, state and NOW. The [receiver](../gate/x86/touch/fields.h)
validates all fields before applying any. A future resident can
produce these same four lines through its local display owner.
The protocol grants no control over input, views, layout or releases.

The [QEMU Ganglion prototype](../bench/results/GANGLION.md) writes
`NOW`, `NEXT` and `DETAIL` directly through the local dashboard's text
validator when a decision changes. It leaves the UTC log and retained
Wi-Fi observation alone. It has no verified UTC source while detached.
This tests local display ownership for one job. Combining a live remote
writer and a local writer remains open.

## Wi-Fi card and pin

Use `Wi-Fi` as the source, ignoring case. Its `now` must fit the
20-character card. For example, this historical event fits in 127 bytes.
Use monitor mode for replaying examples.

```json
{"v":1,"seq":1,"source":"Wi-Fi","state":"paused","now":"Offline / INIT OK","evidence":"ALIVE 0xCAFE twice. Radio reset.","next":"Check DMA stop"}
```

On generation 13 the [dashboard](../gate/x86/touch/workspace.c)
accepts only the four lines in the order above on offset 17. The log
must identify WI-FI and repeat NOW after the state and slash. A valid
edit also replaces the Wi-Fi record. The map shows the title, UTC
time and state. Press **6** for the evidence in either view. Another
source updates the main fields and leaves this report intact. Redrawing
the map and returning from local typing retain it. A new runtime starts
empty. This is the last published observation and can go stale.

Report page 23 returns 83 bytes. The four NUL-terminated, zero-padded
ASCII fields are NOW (21), DETAIL (45), UTC time (9) and state (8).
All zeros means no report. The writer compares every field with the
event before acknowledging delivery and includes `wifi_card` in the
output. A generation 12 writer updates the narrative and log only.
See the [upgrade and screen measurements](../bench/results/X86-BLE.md#wi-fi-card-and-pin).

## What an acknowledgement means

`monitor_only` means the event validated locally. For `applied`, the
writer checks the pinned receiver and dashboard before and after the
edit. It requires one sequence advance, the exact authenticated
receipt, one additional edit and the same frame count. Local typing,
a pending layout, an exclusive trial or an unexpected companion blocks
publication.
Changing views locally remains possible. The writer uses the existing
transport's identical-packet retry rule. If delivery is uncertain,
the stream stops. Inspect the last receipt before starting another
stream. Sequence numbers here belong to one process. They provide no
durable replay protection across restarts. The [supervisor experiment](../bench/operator/RESIDENT.md#3-interrupt-the-real-supervisor-on-the-current-dashboard)
covers journal recovery separately.

An applied event proves acceptance. It cannot establish visible pixels,
the truth of the producer's claim or whether a person saw the update.
See the [screen checks and physical evidence](../bench/results/X86-BLE.md#ganglion-progress).
