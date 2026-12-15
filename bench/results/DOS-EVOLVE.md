# Changing the behavior of a running DOS program

On 15 December 2026 an MS-DOS game accepted a repair during the same
launch in which its observer reported a failure. A second launch used
the learned rule at another location. In a separate session an external
AI operator watched a paddle miss and changed its behavior before the
next serve. The game kept running while the operator inspected the result.

## Reproduce

Follow the [in-play guide](../../worlds/dos/EVOLVE.md) on Linux. From
the repository root, the first command below works on the checked-in
evidence with Python alone.

```sh
./positron bench in-play --verify bench/results/dos-evolve
./positron build gate dos-drive user-relay
./positron bench in-play --auto --workdir run/three-launches
./positron bench in-play --verify run/three-launches
./positron bench in-play
```

The interactive command opens the PC for you. The automatic one sends
synthetic keys to a private Xvfb display. Both boot MS-DOS 4.00 using
DOSBox-X, a temporary disk served by the RV64 drive on hart 1, and the
user relay on hart 3 under QEMU. X11 checkers sample the emulated PC
window independently. Both games are original NASM sources. The recorded
sessions were made with the changes in this commit on top of `474d814`,
the Git revision in the transcript headers.

## Automatic experiment

The [benchmark](../operator/in_play.py) uses a deterministic operator.
It knows the games' objectives, how to associate a tile with a visible
sentry, and how to judge a useful outcome. It uses the same follow-up
interface available to a model worker. The learner works from labeled
examples. No remote model participates in this run.

| Launch | Observation | Calls | Acknowledged nonlocal actions | RV64 evaluations | Longest evaluation |
|---|---|---:|---:|---:|---:|
| 1 · DEEP | Suspended at (14, 11), then down to (14, 14) | 196 | 6 | 17 | 3.502 ms |
| 2 · DEEP | Restored rule, down to (16, 14) | 150 | 5 | 150 | 2.554 ms |
| 3 · PRISM | Paddle moved, ball returned, second brick broke | 99 | 58 | 100 | 90.385 ms |

Calls include local decisions. Evaluations include probes and the time
to load and execute the native program. Acknowledgments count calls
that echoed a nonlocal choice. A choice can leave the displayed state
unchanged on a given tick. These timings describe a single host run.
The slowest paddle evaluation took 90.385 ms. That is longer than a
normal 55 ms game tick and may produce a visible hitch. The experiment
does not establish a real-time latency bound.

### A lesson during play

1. Only the DEEP fixture is assembled with `SKIP_FALL`. It patrols across
   a missing floor when using its local behavior. The automatic player
   climbs the ladder and cuts a hole at (14, 12).
2. At screen sample 146 the [observer](../../worlds/dos/deep_check.py)
   saw a sentry suspended over that hole. The program was still running.
   The operator labeled calls for that tile `fall` and the others `local`.
   The learner selected `gap == 1` from the advertised fields. It had
   access to the gap flag, position, stride, player position and beat.
3. The controller compiled the comparison into RV64 code. It ran the
   candidate on three recent inputs without publishing those outputs.
   The journal recorded the trial 62 ms after the failure and the first
   echoed fall decision at **110 ms**. This interval starts when the
   supervisor recorded the observer's report. It excludes the observer's
   initial wait of over 240 ms to distinguish suspension from motion.
4. At **383 ms** the screen report showed the sentry on row 14, the
   original hole still present and zero crossings. At 405 ms the operator's
   keep took effect. Only then did the player leave the game.
5. On the second EXEC the same program and interface restored the same
   rule digest. The player opened a hole two columns farther right.
   The observer saw a descent and zero crossings, with no second lesson.
6. In PRISM the operator supplied two explicit comparisons using the
   horizontal offset, with a one-pixel tolerance. It served once. The
   observer saw the ball at (287, 160) with the paddle at 266, then
   at (311, 88) before the second brick disappeared.

Inspect the [examples, labels and observed outcomes](dos-evolve/result.json),
[intervention journal](dos-evolve/interventions.jsonl) and
[machine transcript](dos-evolve/transcript.jsonl). The offline verifier
recomputes the learned rule, recompiles the decision programs, compares
digests and checks the ordering, reports and counters. It relies on the
recorded measurements and cannot recreate missing frames.

## External operator experiment

The second run used `./positron bench in-play --external`. A test driver
on private Xvfb supplied PRISM, a first serve, a second serve after a
decision was queued, Esc and OFF. The coding assistant in this session
acted as the external operator through the local command interface. It
read live telemetry, submitted a different rule and later issued a
separate keep. There was no automatic paddle policy or API worker running
in this session. The assistant had access to the source and the earlier
benchmark. This was an intervention test with a known game.

The unassisted paddle stayed at x=138. The observer saw the ball at
(284, 181) and then back at the serve position (158, 175). The operator
chose a 12-pixel tolerance and issued the following decisions at different
times. Use the [operator instructions](../../worlds/dos/EVOLVE.md#take-the-operators-seat)
to repeat the experiment with a fresh session and its own tokens.

```sh
python3 -m harness.worlds.dos.evolution run/my-trial try change-1-0 \
  '[["offset",">",12,"right"],["offset","<",-12,"left"]]' \
  --expect "Return the next ball and continue beyond ten seconds"
# Serve again and observe the result before keeping.
python3 -m harness.worlds.dos.evolution run/my-trial keep change-1-1 \
  --expect "Saw the ball rebound and hit more glass. Keep tracking."
```

The second serve reached (284, 160) with the paddle at x=250. The ball
returned to (311, 124) and broke more glass. **18.62 seconds** after
the trial began the game had acknowledged 151 nonlocal decisions.
The screen report attached to the keep showed 44 of 50 bricks left.
The single launch ended with 425 calls and 361 RV64 evaluations.

See the [selected observer and program samples](dos-external/observations.jsonl),
[interventions](dos-external/interventions.jsonl) and
[transcript](dos-external/transcript.jsonl). The dashboard shows the two
recordings under **MS-DOS · Live decisions** and **MS-DOS · External operator**.
Only synthetic sessions are included. The operator journal normally stays
private.

## Limits and failures

An early automatic trial lost the player before the repair arrived.
Active ports now request an observer sample roughly every 30 ms plus
capture and checking time. The ordinary observer still waits 75 ms
between samples. A busy host can still miss the opportunity. In an
earlier external trial a ten-second timeout withdrew working assistance
before the operator's second decision arrived. The default now leaves
working behavior in place until the launch ends. Explicit expiry remains
available. Neither case rewinds play.

Both programs already know how to carry out the available actions.
The experiment changes the function that chooses among them. The x86
program, legal choices, observer, labeling policy and success conditions
are all supplied. A different game may need a different interface. There
is no measurement here of a remote model's inference latency, automatic
discovery of unknown program semantics, general x86 replacement, or
self-contained AI execution inside POSITRON.
