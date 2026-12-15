# Change a decision while a DOS program runs

A program can ask POSITRON what to do next. The program still owns its
clock, memory, display and input. The operator can give it new code to run
on a separate processor, observe what happens and decide whether to keep
that code. Once installed, the code can handle every call without asking
the operator again.

For a program without this interface, see [control discovery](DISCOVERY.md).
It can synthesize an alignment interface at a recurring BIOS poll in
selected small COM programs.

## Play the experiment

Start with the [DOS requirements](README.md#dependencies-and-checks).
The observer needs Linux X11, xwininfo, xprop, libX11 and XComposite.
Keep the DOS window visible at its original size. The automatic run also
needs xvfb-run, xauth and libXtst. First boot can download the pinned
DOS media and drivers. Neither demonstration starts a model service.

```sh
./positron build gate dos-drive user-relay
./positron bench in-play
```

This creates a temporary disk and prints the session directory. The local
operator can read DOS command lines and screen text. It supplies two
original games on demand. Other commands go to DOS. The observer samples
the game's X11 window. Your ordinary `dos-drive` stays separate.

* Type **DEEP** at the DOS prompt. Tap **D** five times, **W** three
  times, then **X**. Stay on the ladder. The lower red sentry approaches
  from the right. The demo deliberately builds the game with a patrol
  error. Watch the terminal for the lesson and the game for the fall.
  Press **R** to reset the board or **Esc** to leave. Run DEEP again and
  cut a hole farther right to test reuse.
* Type **PRISM** and press **Space** once. The operator supplies paddle
  assistance. Watch the paddle return the ball. A/D or the arrow keys
  take precedence on the ticks when you move. **Esc** returns to DOS.
* Type **OFF** to finish. This discards the demonstration disk and its
  kept rules. The session logs stay available. Use `--workdir run/my-game`
  to pick a fresh directory.

```sh
./positron bench in-play --auto --workdir run/my-automatic-test
./positron bench in-play --verify run/my-automatic-test
./positron bench in-play --verify bench/results/dos-evolve
./positron dashboard --open
```

The automatic player uses a private Xvfb server. It plays DEEP twice at
different locations, serves once in PRISM, and checks the journal against
independent screen observations. It exits with an error on an inconclusive
run. Offline verification reconstructs the lesson and program digests and
checks event order and the saved observations. It does not run the PC or
authenticate the recording. See [the report](../../bench/results/DOS-EVOLVE.md)
and the dashboard recordings **MS-DOS · Live decisions** and
**MS-DOS · External operator**.

## Take the operator's seat

```sh
./positron bench in-play --external --workdir run/my-trial
```

This supplies the same games and observers. You choose the decisions.
In DOS, type **PRISM** and press **Space**. Let the first ball go by.
In another terminal, inspect the active interface and last 16 calls.

```sh
python3 -m harness.worlds.dos.evolution run/my-trial show
cat run/my-trial/watch.json
```

For a first launch with token `change-1-0`, try the following. Substitute
the actual token shown by `show` on each step.

```sh
python3 -m harness.worlds.dos.evolution run/my-trial try change-1-0 \
  '[["offset",">",12,"right"],["offset","<",-12,"left"]]' \
  --expect "Return the next ball while ignoring small offsets"
```

Press **Space** to serve again. A pending decision takes effect at the
next program call. You can queue one while a game is waiting for input.
Watch the ball approach the paddle and move back up. Inspect the journal
before keeping a rule.

```sh
tail -n 6 run/my-trial/interventions.jsonl
python3 -m harness.worlds.dos.evolution run/my-trial show
python3 -m harness.worlds.dos.evolution run/my-trial keep change-1-1 \
  --expect "Saw the ball return and hit another brick. Keep tracking."
```

The token belongs to one session, launch and decision version. A queued
action can still fail or go unconsumed if the program stops calling.
Check for `rule kept` before leaving. Another option during a trial is
`revert TOKEN --expect "reason"`. This selects the previous implementation
for future calls. A trial lasts for the launch by default. Add
`--seconds 10` to `try` for a time limit checked on the next call.

### Connect a worker

After launching the program you can use the [DOS operator](LIVE.md)
instead of sending individual commands.

```sh
python3 -m bench.operator.dos_worker run/my-trial operator --steps 12 \
  --mission "Help the paddle return the ball. Keep only after seeing it rebound."
```

The worker prints an observation and reads a JSON decision on each turn.
For example, at a follow-up event with a paddle port, send one line.

```json
{"action":"try","args":["[[\"offset\",\">\",12,\"right\"],[\"offset\",\"<\",-12,\"left\"]]"],"prediction":"Paddle returns the next ball."}
```

| Action | Arguments and effect |
|---|---|
| `try` | One string containing ordered JSON comparisons. |
| `teach` | One string containing a JSON list of `[seq,action]` labels for distinct samples from this observation. Include both `local` and a new action. |
| `keep` | Empty list. Save the current rule after at least one acknowledged nonlocal decision. |
| `revert` | Empty list. Withdraw the trial. |
| `defer` | Empty list. Wait for further evidence. |

Both `try` and `teach` accept a second string containing an integer
duration in seconds. The default worker offers follow-up observations
at status changes and roughly twice a second while a trial has changed
behavior and new screen reports arrive. Slow workers can miss intermediate
observations. A late answer can apply to a later input within the same
version. Each action should make sense for future calls.

The optional [model adapter](LIVE.md#optional-external-models) sends data
to OpenAI and can incur charges. This includes the mission, program
inputs, action names, rule specifications, recent DOS activity, worker
predictions and checker reports. Treat guest text as untrusted.
The worker accepts comparisons and examples for live decisions. Only the
direct local interface accepts arbitrary RV64 bytes for this purpose.

## Integrate another program

Start `./positron world dos --evolve --drive run/my-disk --workdir run/my-pc`
for a persistent disk. This implies `--live`. Supply a cooperative COM or
EXE through the [live interface](LIVE.md#supervision-and-recovery), or
register an existing small executable while the disk is stopped. Use a
trusted checker for your program. A matching EXEC digest enables the
decision port. Unknown programs and normal boots use local behavior.
The demo's game selection and lesson policy live in
[the benchmark](../../bench/operator/in_play.py).

For a 386-or-newer COM file, define one schema and include
[decision.inc](decision.inc) after your code. Keep DS pointing to your
data. For example, the following call offers two optional motor actions.

```asm
    mov word [px_mask],7
    mov [px_args],ax
    mov [px_args+2],bx
    call px_call
    cmp word [px_choice],1
    je halt_motor
    cmp word [px_choice],2
    je turn_motor
    jmp local_control

%define PX_SCHEMA "motor:error speed:local halt turn"
%include "decision.inc"
```

One launch supports one interface. There are 1–16 signed 16-bit inputs
and 2–16 action names. The first action is always `local`. Set bit zero
and the bits of currently legal actions in `px_mask`. The guest checks the
returned choice too. Examples include [two sentries sharing a port](deep.asm)
and [paddle control](prism.asm). Assemble with `-I worlds/dos/ -DEVOLVE`.
Only the regression fixture also defines `SKIP_FALL`.

The resident extension handles INT 2Fh with AX=D7A1h, BX=5850h and
DS:DX pointing to 262 writable bytes. Other multiplex requests chain
to the previous handler. The helper prepares the request and checks the
reply. Integers are little-endian.

| Offset | Contents |
|---|---|
| 0 | Four bytes `PX1J` |
| 4, 8 | 32-bit call sequence and previous generation |
| 12, 14 | 16-bit previous choice and current action mask |
| 16 | Sixteen 16-bit input slots |
| 48 | NUL-terminated ASCII schema in 208 bytes |
| 256 | Reply with 32-bit generation and 16-bit choice |

The next call echoes the previous choice and generation. This shows the
caller received a choice. It cannot establish that the program acted on
it. The next sample may describe a different object. A sequence or echo
mismatch invalidates the trial and selects local behavior.

## Execution and evidence

The [compiler](../../harness/worlds/decisions.py) accepts 1–32 ordered
tests. Each compares an input with another input or a signed 16-bit
constant using `==`, `!=`, `<`, `>`, `<=` or `>=`. The first match
selects an action. Falling through selects local behavior. The learner
looks for one separating equality or threshold per nonlocal action. It
prefers equality, then small constants. It rejects conflicting or
inseparable labels. A fitting predicate can still be wrong on new inputs.

For custom code use a direct `try` specification of the form
`{"rv64":"...hex..."}`. Supply 2–4096 bytes of RV64 instructions, with
even length, entered at virtual address 0x10000. Register a0 points to
64-bit words containing the field count followed by sign-extended inputs.
Return the action index in a0, zero a1 and a2, then issue ECALL. Hart 3
runs in user mode in the [workshop](../../harness/worlds/unix/workshop.py)
with a fresh 2 MiB window for each evaluation and a 100 ms execution
budget. The DOS drive stays on hart 1. The host transfers the inputs and
results. A hung evaluation can delay a synchronous call.

The [supervisor](../../harness/worlds/dos/evolution.py) probes up to
three recent calls without sending their outputs to DOS. A failed probe
leaves the current rule in place. A later trap, timeout or illegal choice
withdraws the rule. The previous rule must also satisfy the current mask.
A failed kept rule is removed from the drive's rule store. Already
visible effects remain part of the program's state.

`.live/port.json` holds the current interface while the program runs.
`interventions.jsonl` records proposals, launch identity, first nonlocal
acknowledgment per generation and retention decisions. A keep records
the latest matching screen report after that first acknowledgment when
available, including a negative result. A missing report is null. The
operator decides whether the evidence supports retention. The demonstration
requires a visual outcome. The general API requires an acknowledgment.

Kept rules live outside FAT in `.decisions/` under the drive directory,
keyed by executable digest and exact schema. Rebuilding must reproduce
the recorded program digest. A changed binary or schema starts separately.
Treat the drive directory and local checker code as trusted. The guest
can misreport state, and screen sampling can miss an event. This mechanism
provides no general x86 patching or proof of a game's correctness.
