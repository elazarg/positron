# Improvisation in a live DOS world

A player types an ordinary DOS command. The system can invent the first
answer, then build on whatever the player has seen. If the first answer
introduces a dock numbered 17, the next program should recognize dock 17.
The number can become a fact through the interaction itself.

There are three timescales.

1. DOS handles existing commands. Missing programs get an immediate VGA
   page. These paths require no inference.
2. **Instinct** can print a first line, deliver working code or let DOS
   handle the request. Its opening is a commitment. It gets a short
   opportunity to act before the second worker takes over.
3. **Operator** continues the same request from that line and its stated
   prediction, or follows the result of a completed intervention. It can
   create programs, arrange for a future command to be held, inspect
   evidence, and respond to a failure on a later interaction. A program can
   run many times without either worker returning. With [live program
   decisions](EVOLVE.md) the operator can intervene during a launch.

This is a policy under [Optimistic Fulfillment](../../DESIGN.md#59-optimistic-fulfillment).
The mission decides which surprises to adopt and which count as faults.
A new place name may be useful. An enemy walking across empty space in a
world with gravity is evidence to investigate. Never silently rewrite the
evidence. An operator cannot undo output or external effects by reverting
a program.

## Start a disposable session

See the [DOS guide](README.md) for prerequisites. Use a fresh work directory.
Live mode shares submitted DOS commands, nearby text and program launch
information locally. A trusted checker can inspect the DOS window. Use a
disposable drive and keep private data out of this trial. Programs and
operator decisions can change the entire DOS disk.

```sh
./positron build gate dos-drive
./positron world dos --live --drive run/live-disk --workdir run/live-pc
```

The player uses the normal PC window. Press Esc to cancel a waiting line.
After 90 seconds without a final decision, the original line goes to DOS.
An opening already printed remains on screen. Type `OFF` for a clean exit.
Use a different work directory on the next boot, keeping the same drive.

The launcher starts no model service. Attach workers **before** the player
submits a line. Run each command in its own host terminal.

```sh
python3 -m bench.operator.dos_worker run/live-pc instinct --mission "Improvise the opening" --steps 8
python3 -m bench.operator.dos_worker run/live-pc operator --mission "Honor established facts and check results" --steps 16
```

Each worker emits an observation and reads one JSON decision per line.
The Instinct worker gets 1.5 seconds from the hold, including observation
and transport. Pipe a decision into it for a local timing test. The operator
becomes eligible on acknowledgment of a printed opening or when that
window expires. If Instinct completes the whole request, the operator gets
a follow-up observation instead. A late answer cannot seize the next line.
Use the launcher flag `--instinct-ms` to tune that window or set it to zero
to give the operator immediate control. No inference speed is assumed.

For example, after `CD GAMES` have the player type `DOCK` on a fresh disk.
These are example replies in order, one per worker.

```json
{"action":"begin","args":["Dock 17"],"prediction":"Dock 17 remains the active berth."}
{"action":"batch","args":["GAMES/DOCK.BAT","@echo off\necho 17 > BERTH\necho Welcome aboard at Dock 17.",""],"prediction":"TYPE BERTH reads 17."}
```

Try `TYPE BERTH`, then `DOCK` again. The program should persist after OFF.
The [recorded experiment](../../bench/results/DOS-IMPROVISATION.md) derives
the number from the actual opening in the operator's observation. There is
no dock lookup table or preloaded DOCK program.

| Decision | Meaning |
|---|---|
| `begin [text]` | Instinct prints up to 78 printable ASCII characters on the shell page and leaves the command pending. |
| `run [line]` or `pass []` | Substitute one DOS command or send the original line to COMMAND.COM. |
| `batch [path,text,line]` or `com [path,hex,line]` | Create one new program relative to C:\ and release the request. An empty line preserves the player's original command. |
| `promise [word]` | During follow-up, the operator can hold the next matching first word, including an existing command. The next observation gets the prediction and prior ticket. |
| `defer []` | Leave the current work alone. |

The workers accept DOS content, never model-selected host files, Python
or host shell commands. A human can preselect a trusted checker for a
worker's COM programs with `--watch worlds/dos/deep_check.py`. The recent
history view is bounded to the last 12 complete events in 32 KiB. Use the
journal for older evidence. A slow worker can miss intermediate events.
The operator's follow-up is a chance to inspect and intervene. It does
not certify that the player got what they meant.

### Optional external models

Supply `--model MODEL_ID` separately to each command and set `OPENAI_API_KEY`
in the worker environment. Choose models that support the structured
decision format and the requested low or high reasoning effort. This uses
the [shared API adapter](../../bench/operator/decision.py) with
`store: false`. It can incur charges and **sends data to OpenAI**, including
the mission, held input, working directory, nearby screen text, predictions,
operator decisions, DOS filenames and recent checker results. In `--evolve`
mode that also includes program inputs, action names and rule specifications.
The image, video and full transcript are omitted. The local JSON
interface works without network access. Start with a small decision budget. Each worker
acts independently. The supervisor continues servicing DOS if a model
request fails, hangs or returns late.

## Direct local control

Use this interface to act manually, supply larger files or connect your
own decision process. The ID in each command comes from `wait` or `scene`.
For example, if request 2 is waiting in C:\GAMES, this supplies a new game.

```sh
dos_assist() { python3 -m harness.worlds.dos.assist run/live-pc "$@"; }
dos_assist wait
dos_assist title 2 "Deep Relay" --hint "Arrows move. Z and X cut rock."
nasm -f bin worlds/dos/deep.asm -o run/DEEP.COM
dos_assist supply 2 run/DEEP.COM GAMES/DEEP.COM --command DEEP \
  --expect "Sentries descend before resuming patrol over a cut tile" \
  --watch worlds/dos/deep_check.py
```

| Operation | Effect |
|---|---|
| `scene`, `wait [serial]` | Inspect prompt, six recent submissions and active launch. Wait for a held request or for the serial to change. |
| `arm` | Hold the next nonempty shell line once. |
| `title ID TEXT [--hint TEXT]`, `page ID FILE` | Send a temporary title or 4,000 raw bytes of character/attribute pairs. DOS flips VGA pages after all eight packets arrive. |
| `begin ID TEXT --expect TEXT` | Print a lasting opening line. Later previews cannot cover it. |
| `supply ID SOURCE DEST [--command LINE]` | Create files and directories via DOS and release the held line. SOURCE is an operator-selected file or tree. |
| `run ID --command LINE`, `pass ID` | Substitute a DOS line or pass the original. |

The direct operator can respond immediately. A final decision wins once.
The guest creates files with DOS create-new. It never truncates an existing
file during transfer. Supply a new version under another name and use an
explicit DOS command or batch file to switch names and preserve a backup.
Transfer errors can leave partial files. There is no transaction across
files. Limits are 4,096 entries, 32 MiB with headers, short relative paths
up to 63 characters and one printable DOS command of at most 126 characters.
The PLAY catalog refreshes on the next boot or LOAD. A supplied program can
run immediately without either.

### Supervision and recovery

Use `tail -f run/live-pc/interventions.jsonl` to follow local decisions.
The journal links request number, role, opening, expected behavior,
operator-selected command, accepted file sizes and SHA-256 hashes to EXEC,
observer transitions and prompt return. The dashboard receives a smaller
projection with counts, roles, timings and revision identifiers. Failures
are searchable under **Faults & refusals**. No player command lines or
screen captures go to the dashboard.

Pass `--watch` for a single COM or EXE up to 64 KiB. The checker runs as
**trusted host Python** in its own process. Only use code you have reviewed.
To register an existing binary while the drive is stopped, use a checker
from this repository.

```sh
python3 -m harness.worlds.dos.tracking run/live-disk GAMES/DEEP.COM \
  --watch worlds/dos/deep_check.py --expect "Sentries fall through gaps"
```

The drive's private `.supervision.json` associates a path, binary digest,
expectation and checker digest. A future live session can resolve a pinned
checker from `worlds/dos/*_check.py`. A custom checker supplied only to
the current session expires with it. The guest never chooses host code.
The resident extension reports the shell's EXEC path, including calls from
batch files. For registered small programs DOS reads the file before EXEC
and the provider checks its digest. A mismatch leaves the file runnable
and flags the changed revision. The check identifies the requested bytes.
A failed or spoofed launch is possible. BAT lines, other command processors,
in-program loaders and renamed files can escape this observation.

The observer requires Linux X11, xwininfo, xprop, libX11 and XComposite.
It matches the DOSBox-X process to the session transcript and samples only
the composited PC window. It never falls back to the desktop. Checkers
implement `Check().__call__(screen, monotonic_seconds)` and return a small
JSON object with status `observing`, `unrecognized` or `failed`.
`screen.pixel(x, y)` returns RGB for a 320 × 200 source pixel. The default
scaling and palette matter. Missing frames, a hidden window or unexpected
graphics can make an observation inconclusive. `watch.json` has the latest
sample and sticky failure count. `watch.jsonl` records changes of status.
The checker sees no game keystrokes. A manual attachment with
`python3 -m harness.worlds.dos.watch SESSION ID PROGRAM CHECKER` uses the
operator's copy as its stated revision and cannot establish a binary match.

The examples are original standalone game sources. The separate
`bench in-play` demonstration supplies two of them on request.

| Source | Controls and checks |
|---|---|
| [Deep Relay](deep.asm) | Arrows or WASD, Z/X cut left/right, R resets. The [checker](deep_check.py) follows sentries and holes. |
| [Prism Break](prism.asm) | Arrows or A/D, Space serves, R resets. The [checker](prism_check.py) measures paddle position, remaining glass and a stalled ball below the glass. |
| [Flux](flux.asm) | Arrows or Q/E/A/D, Space resets. File and launch tracking only. |

Esc returns to DOS. With [`--evolve`](EVOLVE.md), a cooperating program
can accept new decision code during that launch. Replacing an arbitrary
running x86 process, inferring the intended behavior of unknown games
and proving arbitrary game behavior remain open.

## Mechanism and limits

The opt-in [resident extension](live.inc) hooks COMMAND.COM's buffered
console read and EXEC. The guest still edits, parses and executes the line.
It probes DOS attributes for missing files in the current directory and
startup PATH, and for missing CD targets. Changed PATHs, builtins, scripts,
subcommands and redirects can bypass or confuse the heuristic. Use `arm`
for an existing command. Normal boots omit the extension.

A provider handshake and control packets use unused sectors in track zero
before FAT. FUSE intercepts these messages. DOS performs actual file writes
through the ordinary drive service. No host FAT editor touches a running
disk. The `.live` directory is private and removed on normal exit. An abrupt
shutdown may leave submitted lines and nearby text there. Journals, drive
metadata and checker results persist locally. Keep them private. The gate
does not attest to any of these host decisions.

Run `python3 -m unittest -v tests.test_dos_live tests.test_dos` after the
initial build and media setup. The boot test uses a private Xvfb display,
guest BIOS input, fresh FAT disk, DOSBox-X and QEMU.

## Test a candidate on another PC

Run `./positron bench rehearse` for the two prepared builds on separate,
disposable MS-DOS drives. For another trusted COM and checker, choose the
keys, the observation interval and the [contract](../../contracts/README.md).
A checker is operator-supplied Python running on the host. The checker
must implement the existing `Check()(screen, now)` protocol and return
numeric or boolean metrics alongside its status.

```sh
./positron bench rehearse --program path/to/candidate.com \
  --checker path/to/check.py --contract path/to/goal.json \
  --keys space,Right,Right,Left --seconds 8 --workdir run/candidate
./positron bench rehearse --verify run/candidate
```

The runner uses its own Xvfb display, fresh disk, registered checker and
executable digest. It sends Escape after the observation interval. Choose
a program that returns to the DOS prompt that way. Evidence is labeled
`rehearsal`. The result does not authorize installation. Unknown or
unrecognized display state cannot certify live behavior.

To grade actual play use `./positron world dos --live --screen-contract
path/to/check.py path/to/live.json` with `scope` set to `live`. This option
attaches a contract to launches already registered for that exact checker
digest. It neither assigns a checker to every program nor runs the
rehearsal keys. The observer reports sampled evidence only. Its local
SQLite journal is named after the checker digest in the session directory.
An external worker sees the latest assessment with launch and revision
in `last_screen_assessment`. Check both before acting on it.
