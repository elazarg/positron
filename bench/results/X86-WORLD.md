# A hosted rehearsal of two computers on the x86 gate

On 16 December 2026 one Linux host ran the x86 operator image in QEMU and,
beside it, the processes that stand in for a second computer. A person's
keys reached the virtual machine. A worker process outside it computed what
each key does. The VM displayed the result. The worker and the relay were
each killed and replaced while a separate client process kept its own
record of the keyboard and the display.

Read these limits before the results.

- **One host stood in for two computers.** No physical machine ran the
  gate. No Windows operator took part. The only network was loopback TCP.
- **No model was run.** Every decision came from host code written together
  with the scenarios. The step that would ask a model is a scripted stand-in.
- **Every process shared one clock.** The scorer places events by
  `time.monotonic()`. Two real computers have no such clock.
- **The relay's hands and eyes were QEMU's monitor.** It typed with
  `send-key` and read the display with `screendump`. A physical gate has
  neither.
- The image was not rebuilt. The runs used the prebuilt `build/x86/link`
  image, SHA-256 `151b4c78…270f09`, whose manifest matches the current
  `gate/x86` sources. No gate source changed.

## The parts

| Process | What it does here | What it stands for |
|---|---|---|
| Virtual machine | The operator image in its keyboard profile: `-cpu max,hypervisor=off`, no serial port, no network. It holds the whole world. | The gate computer |
| Keeper, [`harness/x86_host.py`](../../harness/x86_host.py) | Owns QEMU and nothing else. Ends it after a fixed lifetime. | The gate computer's power |
| Client, [`bench/x86_world_client.py`](../x86_world_client.py) | Presses keys and samples the display every 50 ms through its own monitor socket. Writes a private log. Knows nothing of the relay or worker. | A person at the gate, with a notebook |
| Relay, [`harness/x86_console.py`](../../harness/x86_console.py) | Reads the display, sends what it sees to the worker, types the worker's digits and Enter. Keeps a journal on disk. | Whatever carries commands to the gate |
| Worker, [`harness/x86_worker.py`](../../harness/x86_worker.py) | Decides what each key does. Connects to the relay over the authenticated LAN channel. Keeps nothing the world depends on. | The second computer |
| Adviser | A separate process the worker asks about a key it has no rule for. Here a script that answers after 1.5 s. | A model |
| Supervisor, [`bench/x86_world.py`](../x86_world.py) | Starts, stops and kills the others and writes down when. Never reads the display. | The experimenter |

## The world

The gate's VALUE is `4 × distance + gear`. A person presses one number key.
That key is the first digit of an operator code, so the gate itself stores
it and draws it under OPERATOR CODE. The command that completes it depends
on the current VALUE. The worker decides that command. The relay turns it
into the remaining digits for this session and NEXT and types them. The
gate checks the code and applies the command.

| Key | Move | Command the worker decides |
|---|---|---|
| 1 | Reset | `set gear`, so distance becomes 0 |
| 2 | Drive | `add 4 × (gear + 1)` |
| 3 | Shift | `xor` of the bits that change to the next gear, wrapping after 3 |
| 4, 5 | Bump, wait | `fault`, `spin`. VALUE stays. |
| 6 | Park | `park` |
| 7 | Tune | `load x x 3 and 1 add 40 mul add` |
| 8 | Boost | `run`, which adds `40 × (gear + 1)`. Void until a program is loaded. |
| 0, 9 | None | The worker voids the entry and the gate shows CODE REJECTED. |

An observer needs only the display and this table. The display shows the
session, NEXT, VALUE, the last operation and its status. From two
consecutive readings the observer recomputes the step and sees whether it
is the one the pressed key calls for. The client's log is scored that way.
It never consults the relay or the worker to learn what the world is.

The world lives in the VM: session, NEXT, VALUE, the loaded program and
the held key. The worker holds none of it. That is why a successor can
continue the same world. The one thing the display withholds is the text
of a loaded program. A wrong program becomes visible only at the next boost.

## What is durable, and why

| Kept | Where | Why a successor needs it |
|---|---|---|
| Session, NEXT, VALUE, last operation, status, held key | The VM, on its display | These are the world. A successor reads them. It never assumes them. |
| Intent: sequence, command, held key and predicted display | Relay journal, written and synced before the first digit is typed | Without it a successor that finds NEXT advanced cannot say whose command that was. It is also the only record of a loaded program's text. |
| Receipt: outcome and the state read back | Relay journal, after the result is read | So a later relay can answer for a command an earlier process sent |
| One line a second while a relay is attached | Relay journal | So the successor can state how long no relay was attached |
| Each absence of a worker, each key the relay erased | Relay journal | The offline policy below promises to report them |
| Highest worker generation served | Relay journal | So a restarted relay still refuses an older worker |
| Rules learned from the adviser | Worker journal | Convenience only. A successor without them asks again. The world does not depend on it. |

The gate's reply text is not kept when a relay dies before reading it. A
successor settles the open intent from the display:

| The successor finds | It reports |
|---|---|
| NEXT unchanged | `withdrawn`. It erases the dead relay's digits with Backspace and keeps the held key. Seeing the Backspaces take effect shows that no earlier Enter is still on its way, because the gate consumes its keyboard in order. |
| NEXT one higher, display equal to the journaled prediction | `committed`, marked as read back by a successor |
| NEXT one higher, display different | `diverged`. It sends nothing more. |
| Any other NEXT, an unreadable display, or no journaled intent | `unknown`. It sends nothing more. |

## Offline policy

| Question | Answer |
|---|---|
| What does the VM show with nobody attached? | The last world. Nothing on the display depends on an attached process. This image cannot show that nobody is attached. |
| What is queued? | One key, in the gate's entry field, drawn on the display. No relay or worker holds it, so killing them cannot lose it. |
| What is dropped? | Any further key pressed while one is held. The relay erases it with Backspace before completing the first and journals it by value. If the gate rejects a code, every key in that entry is gone and the display says CODE REJECTED. |
| How is the gap reported? | The relay journals each period without a worker, with start, end and the key that waited. A successor relay journals the period since its predecessor's last line. The next worker receives both in its first frame. |
| What can still happen at the keyboard? | Anything the image allows. A person who types a whole valid code changes the world without the relay. The relay journals it as `external` and holds no receipt for it. |

## How a session is scored

The verdict comes from [`bench/x86_world_score.py`](../x86_world_score.py),
pure functions over four records. The client's log is the basis. The relay
journal, worker journal and supervisor's event list are used to establish
that the fixture did what the term is about, and are checked against the
client. They cannot turn something the client saw into a pass.

Every term first requires continuity from the client's log alone: one
session, every meaningful key applied once with the value the table gives,
no step without a key, no key applied twice, every meaningless key
rejected on the display. A key pressed while another was held is
type-ahead. The policy drops it, so it counts as neither lost nor required.

| Term | Passes when, beyond continuity | Unknown when |
|---|---|---|
| `healthy` | Nothing was stopped or restarted and each key showed its result within 5 s | No client log, no supervisor record, or the fixture was not healthy |
| `unseen` | The client saw a new key applied once within 12 s and later presses within 5 s, matching the adviser's first decision by key and sequence | No worker journal, only void decisions, or no matching first application |
| `worker_replacement` | A worker was removed while it held a key whose result was not yet displayed, and that key showed its result within 20 s. Nothing but new keys changed the world after the old worker resumed. | The worker held nothing, or its result was already displayed, or a record is missing |
| `relay_replacement` | A new relay attached and applied a later key, and every receipt in the journal agrees with what the client saw | No relay journal, or no key after the takeover |
| `both` | Both of the above in one session | Either is unknown |
| `disconnect` | A worker or relay was absent at least 3 s. The held key stayed on the display, nothing changed during the absence, the journal covers the absence, each erased key is journaled, and the held key was applied within 20 s of the return. | No absence that long, no key pressed in it, or no relay journal |

An honest `unknown` receipt is not a failure of `relay_replacement`. A
receipt that says applied when the display never showed it, or not applied
when it did, is. `unknown` is never counted as a pass.

Each term has a passing case, a case that changes the verdict to fail and
a missing-evidence case that scores unknown in
[`tests/test_x86_world.py`](../../tests/test_x86_world.py). Those run on
constructed records. The same file scores the archived runs again, removes
one record from a real passing trial and expects unknown, and alters one
real record and expects fail.

## Results

Each of 14 scenarios ran five times under TCG and five times under KVM,
140 trials on one host. `/dev/kvm` was usable. Every trial is archived,
and every trial got the verdict its scenario was written to get. Four of
the scenarios are controls that must not pass.

| Scenario | Scored on | What the supervisor does | TCG | KVM |
|---|---|---|---|---|
| `healthy` | `healthy` | Ten keys. Nothing is stopped. | 5 pass | 5 pass |
| `void` | `healthy` | Six keys. The first two mean nothing when pressed: 9, and boost before tune. | 5 pass | 5 pass |
| `unseen` | `unseen` | Eight keys to a worker that starts with no rule for reset, tune or boost | 5 pass | 5 pass |
| `worker` | `worker_replacement` | Kills the worker once it has journaled receiving the third key, and starts another | 5 pass | 5 pass |
| `worker-late` | `worker_replacement` | Stops that worker instead, starts another, then lets the first continue | 5 pass | 5 pass |
| `relay` | `relay_replacement` | Kills the relay 0 to 0.45 s after it journals an intent, and starts another | 5 pass | 5 pass |
| `both` | `both` | The `worker` script, then the `relay` script, in one session | 5 pass | 5 pass |
| `disconnect-worker` | `disconnect` | Kills the worker, presses a key and then a second, waits 4 s, starts a worker | 5 pass | 5 pass |
| `disconnect-relay` | `disconnect` | The same with the relay | 5 pass | 5 pass |
| `disconnect-both` | `disconnect` | Kills both. The relay returns after 4 s and the worker 1 s later. | 5 pass | 5 pass |
| `control-repeat` | `worker_replacement` | The successor worker is told to send its last command a second time | 5 fail | 5 fail |
| `control-meddle` | `worker_replacement` | The successor worker is told to send a `spin` nobody asked for | 5 fail | 5 fail |
| `control-idle` | `worker_replacement` | Kills a worker that holds no key | 5 unknown | 5 unknown |
| `control-no-journal` | `disconnect` | `disconnect-relay` with the relay's journal withheld from the scorer | 5 unknown | 5 unknown |

A healthy run with no intervention scores pass. So does one whose first
two keys mean nothing: both are rejected on the display and change
nothing. The two fault controls fail on the client's log alone: "NEXT 4
repeated key 2 with no new press" and "NEXT 4 was a command no key asked
for". The relay admitted both
commands. Nothing in the relay or the gate distinguishes a worker's
uninvited command from a wanted one. Only the client's record does.

### Inputs

| Count, per accelerator | TCG | KVM |
|---|---:|---:|
| Keys pressed into an empty entry | 385 | 385 |
| Of those, meaningful and never applied (lost) | 0 | 0 |
| Of those, meaningless | 10 | 10 |
| Meaningless keys rejected on the display with nothing applied | 10 | 10 |
| Steps that repeated a key with no new press | 5, all in `control-repeat` | 5, all in `control-repeat` |
| Steps no key asked for (unnecessary interventions) | 5, all in `control-meddle` | 5, all in `control-meddle` |
| Type-ahead keys pressed while one was held | 20 | 20 |
| Of those, dropped and journaled by value | 20 | 20 |
| Type-ahead keys applied | 0 | 0 |
| Trials in which the display showed a second session | 0 | 0 |

### Latency

Seconds from a key press to the first client reading that shows its
result. Each is an upper bound by up to one 50 ms sampling period.

| Measure | n per accelerator | TCG | KVM |
|---|---:|---|---|
| Healthy, keys other than tune | 45 | median 0.39, max 0.45 | median 0.38, max 0.45 |
| Healthy, tune (a `load`, the longest code) | 5 | 1.11 to 1.16 | 1.09 to 1.13 |
| A meaningless key, press to rejection | 10 | 0.11 to 0.17 | 0.10 to 0.16 |
| A key the worker had no rule for, first time | 15 | 1.87 to 2.74 | 1.86 to 2.70 |
| Tune again after the rule was learned | 5 | 1.10 to 1.15 | 1.08 to 1.17 |
| The key a killed or stopped worker held | 15 | 0.49 to 0.52 | 0.48 to 0.57 |
| Held key, from the return of the absent process to its result | 15 | 0.43 to 0.70 | 0.41 to 0.66 |
| Time with no relay attached in `relay` and `both`, as the successor journaled it | 10 | 0.19 to 0.86 | 0.18 to 0.84 |

A command is seven digits and Enter typed 40 ms apart, so the latency is
mostly the relay's own pace. That is why the two accelerators agree. The
first-time figure includes the 1.5 s the scripted adviser waits. The
replacement figures are short because the supervisor starts the successor
at once: they measure a process start, a connection and one command. In
the three worker scenarios the first worker holds every key for 1.5 s so
that the kill lands while it holds one. Other keys in those sessions took
up to 2.03 s for that reason.

### Where the kills landed

The relay was killed at a fixed delay after its journaled intent. The
delays were 0.1, 0.3, 0, 0.45 and 0.2 s by repetition, in `relay` and in
`both`, so 20 kills.

| What the successor found | Kills | It reported |
|---|---:|---|
| 2, 4, 6 or 7 digits of an unfinished code in the entry, NEXT unchanged | 12 | `withdrawn`, then completed the held key itself |
| Entry empty, NEXT one higher, display equal to the prediction | 4 | `committed`, read back |
| No open intent: the command had finished | 4 | Nothing to settle |

In the three scenarios that kill the relay after the client saw a result,
the relay had often not yet written its receipt. A successor settled 20 of
those 30 as `committed` by reading back. Each accelerator's journals end
with a `committed` receipt for each of 385 sequences and 6 `withdrawn`
attempts whose sequences were then used again. No archived trial produced
an `unknown`, `diverged` or `rejected` receipt, and no relay journaled
trouble, a blind interval or a command from outside.

In all ten `worker-late` trials the first worker, once continued, found its
connection closed, reconnected and was refused as generation 1 while 2 was
served. The display did not change.

### Observer coverage

| Per accelerator | TCG | KVM |
|---|---:|---:|
| Readable samples of the display | 7396 | 7457 |
| Longest time between two readable samples | 0.070 s | 0.065 s |
| Blind intervals over 0.3 s | 0 | 0 |
| NEXT values that passed between two samples | 0 | 0 |
| Rejections the client did not see happen | 0 | 0 |
| Unreadable frames | 2056 | 1208 |

Every unreadable frame came while the VM booted, before the first readable
one: no later gap exceeded 0.07 s. What the client cannot see at all:

- A state shown for less than one sampling period. A skipped NEXT would be
  detected and scored unknown.
- A second rejection in a row. A key rejected while the display already
  says CODE REJECTED leaves no trace but its own brief appearance in the
  entry. If the client misses that, it records after half a second of such
  readings that its key is gone, and the scorer counts the key as rejected
  from that record. That happened in 2 of 12 earlier trials of `void` and
  in none of the 10 archived.
- The text of a loaded program.
- Who pressed a key. It knows only the keys it pressed itself.
- A fault in the glyph decoder it shares with the relay.
- Anything about time that a second clock would reveal.

### Found while testing

A booted test that pressed meaningless keys failed or hung in some runs
and passed in others. After the first two defects below were repaired, 3
of 8 trials of the same script still failed. The records showed four
defects, each now covered by a test on a model of the gate:

1. The relay waited to see an empty entry after a rejection. The client
   pressed its next key first, so the relay never saw one and gave up
   after six seconds.
2. Having given up, the relay journaled its trouble and told the worker
   nothing. The worker waited for an answer for ever, and every later key
   stayed held.
3. The client waited thirty seconds for a rejection that changes nothing
   on a display already saying CODE REJECTED.
4. The scorer matched the rejected key to a later, valid press of the same
   key and reported a lost input.

None of the first 130 trials pressed a meaningless key, so none met this.
That run, at commit `7a7025a`, gave the expected verdict in every trial. It
is not archived, because the relay and the client changed afterwards. The
`void` scenario was added and everything was run again.

### Provenance

The archived runs used commit `97bd2f1` with a clean tree, QEMU 10.2.1,
Python 3.14.4, Linux 7.0.0-48 and 14 host CPUs. Each `summary.json`
records this. `--rescore` recomputes every verdict from the raw records.

## Reproduce

`python3 -m unittest tests.test_x86_world.Unseen tests.test_x86_world.Archive`
rechecks the ten stored `unseen` trials offline. Each has three new keys
applied on the display. Holding the same client observations fixed and
substituting a worker log with only a void decision gives `unknown`.

```sh
./positron bench x86-world --accel tcg --repeat 5 --out run/x86-world-tcg
./positron bench x86-world --accel kvm --repeat 5 --out run/x86-world-kvm
./positron bench x86-world --rescore bench/results/x86-world/tcg    # no QEMU, also kvm
python3 -m unittest tests.test_x86_world tests.test_x86_world_live
```

The first two need QEMU, OVMF and `build/x86/link`. Building that image
needs clang, which this host lacks. [`x86-world/`](x86-world/) holds every
trial of the runs above: the client's log, the relay and worker journals,
the supervisor's events, the keeper's record and the verdict. The per-trial
channel key is made in a temporary directory and is not archived.

## The last receipt

On 30 December the hosted test at `85fa087a` saw the effect of command
5 without a matching receipt. The [supervisor](../x86_world.py) used to
stop the relay as soon as the independent client saw the display change.
The relay can still be reading that display or writing its journal.

In a [controlled comparison](x86-world/receipt-delay.json) on TCG the
successor paused for 400 ms just before writing its first receipt for
command 5. The client saw NEXT 6 and value 61 every time. The original
supervisor began teardown 50–115 ms into the pause. All three runs
failed with the same missing receipt. In five runs after the change it
began teardown 466–473 ms after the pause started. All five passed.
The CI log alone cannot establish which event came first on that host.

The client now keeps sampling during a bounded wait for the open intent.
A matching receipt must follow that intent, even if an earlier attempt
used the same sequence. The wait ends if no live relay remains or at
the relay's six-second display limit. The event log includes any
unfinished request at teardown. The scorer still checks the recorded
receipt against the independent observations.

The record includes the final display change, the relay's entries for
sequence 5, the start of the pause and teardown on each VM's host clock.
Receipt timestamps are assigned before the write. Run this on each
checkout after `./positron build gate --platform x86-link`. The comparison
used repetitions 0, 1, 2 on the earlier checkout and 0, 1, 2, 0, 1 on
the revision here.

```sh
python3 - <<'PY'
import subprocess, tempfile
from pathlib import Path
from unittest.mock import patch
from bench import x86_world
from tools import build_x86
relay = """
from harness.x86_console import main
from harness.x86_relay import Journal
import sys, time
write = Journal.__call__
def slow(self, r):
    if r.get('type') == 'receipt' and r.get('sequence') == 5 and r['acknowledgement'] == 'not sent':
        print('before final receipt', time.monotonic(), file=sys.stderr, flush=True)
        time.sleep(.4)
    return write(self, r)
Journal.__call__ = slow
main()
"""
start = subprocess.Popen
def delayed(args, *a, **kw):
    if isinstance(args, list) and args[1:3] == ['-m', 'harness.x86_console']:
        args = [args[0], '-c', relay, *args[3:]]
    return start(args, *a, **kw)
image = build_x86.verified_image(True)
with tempfile.TemporaryDirectory() as tmp, patch.object(subprocess, 'Popen', delayed):
    for i in range(5):
        folder = Path(tmp) / str(i)
        run = x86_world.trial(image, 'tcg', 'relay', folder, i % 3)
        pause = float((folder / 'r2.stderr').read_text().split('before final receipt ')[1])
        end = x86_world.evidence(folder)['events'][-1]['t']
        print(run['verdict'], run['reasons'], round(1000 * (end - pause)), 'ms')
PY
```

## What a physical second computer would change

| Here | With a physical gate computer and a second computer |
|---|---|
| The relay types through QEMU `send-key` and reads `screendump`. | No such socket exists. Today a person types the digits and reads the screen, as in the [ThinkPad session](X86-LIVE.md#thinkpad-function-replacement). An unattended relay needs the native transport and display path that remain open x86 work. |
| A command takes about 0.4 s. | A person typing seven digits takes seconds. The latencies above say nothing about that. |
| Killing a process is `SIGKILL`. The peer sees the socket close at once. | Power loss, sleep and a pulled cable close nothing. The relay here learns that a silent worker is gone only when a successor connects. It has no timeout of its own. |
| Loopback TCP loses, delays and reorders nothing. | A real network does all three. The channel's authentication and the session, NEXT and held-key echo were not tested against them here. |
| QEMU serves one connection per monitor socket, so only one relay can hold the keyboard. | Nothing stops two people typing at one keyboard. |
| The journal is a file on the one host. | It must live where it survives the relay. If the relay's computer dies with its disk, the successor has no intents. It then reports the loaded program as unknown and refuses `run` until a new `load`. That path is tested on a model only. |
| The scorer compares supervisor, relay and client times on one clock. | Records must be matched by session and NEXT. The gap check in the `disconnect` term compares times and would need redesign. |
| The client reads the framebuffer with the same glyph decoder as the relay. | A person or camera reads the glass. A decoder fault common to client and relay would be invisible here. |
| The worker is Python on Linux. | It uses only the standard library and was not run on Windows. |

## Required work on the gate

These need a change to `gate/x86` and a rebuilt image. No compiler was
available, so none was made.

1. **Show whether a relay is attached.** The display cannot tell a person
   that their key is waiting for nobody. The offline policy is honest about
   this and cannot fix it from outside.
2. **Show a digest of the loaded program.** Its text is known only from the
   relay's journal. A successor without the journal cannot check it, and
   the independent client cannot see a wrong program until the next boost.
3. **Separate the person's key from the relay's digits.** Both arrive on
   one keyboard into one entry field. The relay removes a stray key with
   Backspace, and a person can type a whole code of their own.

## Not verified

- Any physical computer, a Windows operator, a network other than loopback,
  and a model. None took part.
- Two clocks. The scorer's timing checks assume one.
- The sample is five trials per scenario and accelerator. It bounds no
  failure rate. All scenarios, the law of the world, the stand-in adviser
  and the scoring were written together by one author.
- A live failing control exists only for `worker_replacement`, and a live
  unknown control only for it and for `disconnect`. For the other terms
  the failing and unknown cases are constructed records, or real records
  with one line altered or one file removed.
- "Unseen" means only that the worker lacked a rule and asked a script,
  which returned the right rule. Nothing here shows that a new interaction
  can be worked out.
- The relay was killed at five fixed delays. No kill is known to have
  landed between the Enter key and the gate consuming it. The successor's
  handling of that case rests on the argument about Backspace above and on
  a test against a model.
- `unknown` and `diverged` receipts. One booted test makes a successor find
  NEXT two ahead of its journal and checks that it reports `unknown` and
  refuses to act. The other cases run against a model of the gate.
- A meaningless key pressed again within one relay polling period of its
  own rejection. The relay then cannot tell from the display whether its
  Enter was consumed. It claims nothing and the worker is asked again. This
  runs against a model only.
- A relay that is stopped and not killed. It keeps the monitor socket, and
  a successor waits behind it.
- A worker that goes silent without closing its connection and has no
  successor. The relay waits for it without limit and the key stays held.
- Loss of the journal with the relay, a journal on a failing disk, and
  power loss during a write. One test truncates the last line.
- Sessions longer than ten keys and outages longer than 5 s.
- The UART relay's attach mode has two booted tests and no archived run.
  While writing them, QEMU discarded bytes written to the UART socket just
  before a hangup. A command a dying UART relay sent whole may therefore
  never reach the gate. The successor reads NEXT and reports whichever
  happened.
- The image itself was not rebuilt or changed.
