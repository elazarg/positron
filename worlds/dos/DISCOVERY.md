# Discover controls in a running DOS program

The system can find a place to intervene even when a game never calls
POSITRON. The experiment uses ordinary builds of two original games. It
looks for a repeated BIOS input poll, measures which inputs move an object
on the display and searches for two words in the program that predict
what the player sees. A rule running on hart 3 can then steer through
that poll. The program still draws the board, applies the input, computes
collisions, keeps score and decides when play ends.

## Play

Use the Linux [DOS prerequisites](README.md#dependencies-and-checks) plus
X11, xwininfo, xprop, libX11 and XComposite. For automatic play also
install xvfb-run, xauth and libXtst.

```sh
./positron build gate dos-drive user-relay
./positron bench discover
```

1. At the DOS prompt type **PRISM** or **DRIFT**.
2. Leave the window visible and wait about two seconds. The paddle or
   ship moves during calibration. Wait for **Ready** in the terminal.
3. Press **Space** once. Watch the paddle return the ball, or the ship
   follow each opening. In DRIFT the system needs to see the first
   change of gate position before it can identify the target.
4. **Esc** returns to DOS. Start the other game or type **OFF** to
   finish. The disk is temporary and separate from `dos-drive`. The
   session directory printed at startup retains the logs.

Queued player input has priority over a new probe. Steering can resume
on the next empty poll. Avoid moving the object during calibration.
A change that contradicts the calibration can stop discovery. Exit and
launch again to repeat it.

```sh
./positron bench discover --auto --workdir run/discovery-test
./positron bench discover --verify run/discovery-test
./positron bench discover --verify bench/results/dos-discovery
./positron dashboard --open
```

The automated trial runs on a private Xvfb display. It deliberately lets
the first ball miss, intervenes before the next serve in the same launch
and requires visible results in both games. The ordinary interactive
demo starts helping as soon as the state is identified. The dashboard's
**MS-DOS · Control discovery** recording lets you inspect the two launches.
See the [measurements](../../bench/results/DOS-DISCOVERY.md).

## Supply your own decision

```sh
./positron bench discover --external --workdir run/discovery-live
```

In this mode the probes still run. You choose the steering rule. Start
PRISM and wait for the locations to appear. In a second terminal run

```sh
python3 -m harness.worlds.dos.evolution run/discovery-live show
```

For a step of 14 pixels and first token `change-1-0`, one possible policy
is to move when the distance exceeds half a step. Use the actual token
for this launch.

```sh
python3 -m harness.worlds.dos.evolution run/discovery-live try change-1-0 \
  '[["delta",">",7,"higher"],["delta","<",-7,"lower"]]' \
  --expect "Return the next serve while leaving small errors alone"
```

Serve with Space. Read `watch.json` and `interventions.jsonl`. The existing
[decision interface](EVOLVE.md#take-the-operators-seat) also supports
`keep`, `revert`, teaching examples via a worker and local RV64 code.
Use `--external` if connecting another worker. The built-in experiment
runs without a model service. Review [data sent by optional remote
workers](LIVE.md#optional-external-models) before connecting one.

| Input | Meaning |
|---|---|
| `player` | Discovered horizontal coordinate of the controlled object |
| `target` | Discovered horizontal coordinate of the target |
| `delta` | Target minus player minus the visual center adjustment |
| `step` | Measured displacement in pixels |

`local` leaves the input poll alone. `lower` and `higher` request the
measured controls that move toward lower and higher coordinates. The
game consumes a synthetic arrow through its normal BIOS status/read
pair. A receipt on the next poll identifies which synthetic input was
read. The program may still ignore a consumed input.

## How discovery works

**Selection.** The benchmark uses unmodified NASM builds, registers
trusted window checkers and explicitly selects the two SHA-256 digests
with `./positron world dos --discover SHA256`. The option is repeatable
and implies `--evolve` and `--live`. Ordinary DOS sessions omit the
[probe](probe.inc). A registered COM must be 1–3,968 bytes long, match
the digest at shell EXEC and have an observer process. The selected
image can be read by the local supervisor and the probes can affect play.
Use a disposable disk with trusted programs and checkers. This is an
experiment in a shared DOS address space. A guest can spoof telemetry.

**Finding a site.** The resident DOS extension observes mode 13h BIOS
keyboard status requests in the foreground program segment. It checks
the calling instruction and reports its offset, at most once per BIOS
tick when no real key is queued. It waits for four consecutive reports
at the same site. The discovery routine receives no symbol list, site,
data addresses, control mapping or source listing. It knows the service
family. It cannot discover every possible place to intervene.

**Learning the controls.** The observer supplies a JSON result with
`status` set to `observing`, integer `player` and `target` coordinates
in 0–319, and `center` in pixels. A hidden target may be null. The
[PRISM checker](rally_check.py) measures a colored paddle and ball.
The [DRIFT checker](flight_check.py) finds the ship and two lit edges.
This visual knowledge and the goal of horizontal alignment are supplied.

The [learner](../../harness/worlds/dos/discovery.py) tries each of four
arrow inputs twice in different orders. It waits at least four polls
and for a new screen observation after each input. Exactly two controls
must have consistent, equal and opposite effects. An ambiguous result
stops the trial. Probes are real actions and their effects stand.

**Finding state.** During calibration, the resident transfers a read-only
snapshot of the loaded COM range in pieces of up to 496 bytes. For each
visual coordinate the learner intersects the possible little-endian word
locations, including unaligned words, over successive observations.
It needs at least two distinct values and exactly one surviving location
per coordinate. The two locations cannot overlap. A stationary gate
leaves the learner waiting until it moves.

**Reducing observation.** Once both words are located the resident checks
the offsets against the selected image length. Later reports carry the
poll site, sequence, input receipt and just those two words. The supervisor
discards the calibration buffers. No raw program snapshots go into the
journal. The compiled rule uses the discovered words, including when the
target is hidden. The independent window observer continues checking
visible positions against the last four pairs to allow for display delay.
Four consecutive disagreements, loss of reports for over a second while
polling, a changed call site or a broken input receipt stop control.
A lost response also disables probing on the DOS side. The rule has the
same fault and timeout handling as other [live decisions](EVOLVE.md).

## Boundaries

This interface assumes small real-mode COM programs using INT 16h
functions 01h and 00h and VGA mode 13h. Direct keyboard hardware access,
packed state, fixed-point coordinates, multiple polling sites and other
displays can defeat the method. A custom experiment needs a trusted
checker and [launch registration](LIVE.md#supervision-and-recovery).
Keep the DOSBox-X display at its original size. The checkers inspect
only its X11 surface. They depend on color, scaling and visibility.

The system has found an input boundary and two state variables. It
does not edit code, write into the program's data, learn the rules of
an unfamiliar game from scratch or guarantee that every useful action
can be expressed by moving the controlled object.
