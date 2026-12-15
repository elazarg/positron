# Discovering a control boundary in two standalone DOS programs

On 15 December 2026 POSITRON found a recurring input site, a pair of
movement controls and two state locations in each of two DOS games.
An external deterministic controller selected a rule, which ran on RV64
hart 3. PRISM missed a ball, then returned the next serve in the same
launch. DRIFT cleared four gates.

## Reproduce

See the [operator guide](../../worlds/dos/DISCOVERY.md) for dependencies.
Offline verification uses Python and the checked-in recording.

```sh
./positron bench discover --verify bench/results/dos-discovery
./positron build gate dos-drive user-relay
./positron bench discover --auto --workdir run/check-discovery
./positron bench discover --verify run/check-discovery
```

The [driver](../operator/discover.py) used a private Xvfb display,
DOSBox-X running MS-DOS 4.00, and the QEMU POSITRON machine. It sent the
game names, Space, Esc and OFF. All calibration and steering inputs
came through the emulated DOS keyboard service. The controller knew
that it should align two horizontal coordinates. The screen checkers
knew how to measure them. No model service was invoked.

### Program identity

The driver assembles the standard programs without feature flags,
compares the installed FAT files against those builds and rereads them
after shutdown. The live supervisor also checks the image requested at
EXEC. All three checks agreed. Independently, assembling the sources
from `474d814`, before the cooperative decision interface existed, gave
the same bytes. The recording was captured on top of `feeebe8` with the
discovery changes in the working tree.

```sh
for game in prism drift; do
  git show "474d814:worlds/dos/$game.asm" > "build/$game-before.asm"
  nasm -f bin "build/$game-before.asm" -o "build/$game-before.com"
  sha256sum "build/$game-before.com"
done
```

| Program | Bytes | SHA-256 |
|---|---:|---|
| PRISM | 978 | `8dff2ff18ffd0ecc1cb1c6abf7b8eb78bd2e5ed3a507cb8672c970165801baad` |
| DRIFT | 1,063 | `66dfe299f5ffd6195ba41eae5bb9c02db902409b3b29ecd83157805b156a3a5e` |

### Discovery and verification

All offsets are relative to the DOS program segment. The COM image
starts at 0x0100. Times are measured from the supervisor's EXEC record.

| Measurement | PRISM | DRIFT |
|---|---:|---:|
| Repeated poll | 0x0151 | 0x0184 |
| Input probes | 8 | 8 |
| Measured movement | 14 px | 8 px |
| Controls learned | 1.93 s | 1.88 s |
| Both words located | 1.93 s | 3.82 s |
| Player word | 0x040A | 0x048C |
| Target word | 0x040C | 0x0490 |
| Polls with full calibration image | 36 | 70 |
| Subsequent polls with only two data words | 167 | 89 |
| Matching screen comparisons | 152 of 152 | 83 of 83 |
| Acknowledged steering inputs | 38 | 36 |
| RV64 evaluations including probes | 104 | 91 |
| Longest evaluation | 3.363 ms | 1.983 ms |

In both cases input 4 moved toward lower coordinates and input 2 moved
toward higher ones. The other two inputs had no measured horizontal
effect. The same policy used a tolerance of half the observed step.
In DRIFT the gate stayed fixed during calibration. The learner waited
for a second value before selecting the target location.

* **PRISM** showed the first ball at (282, 181) while the paddle's left
  edge was at 138. The game returned to serve position. After the rule
  took effect the next approach was at (284, 160) with the paddle at
  264. The ball came back up to (309, 124) and broke another brick.
  The player served exactly twice in one launch.
* **DRIFT** showed the ship at 152 with the opening centered at 82.
  On the same gate the ship reached 80. The observer subsequently
  counted four gate clearances. Gate positions depend on the game clock.

The first steering input in each launch was followed by a change of the
predicted size and direction in the discovered player word. A screen
match means a visible pair appeared among the last four program reports.
Repeated positions can match and hidden targets are excluded. The
comparisons are correlated observations, not independent accuracy trials.

Inspect the [screen reports and disk hashes](dos-discovery/discovery.json),
[intervention journal](dos-discovery/interventions.jsonl) and
[machine transcript](dos-discovery/transcript.jsonl). The offline check
recomputes the input effects, native rule digest and first movement,
then checks the two outcomes and recorded digest equality. It cannot
recompute the memory search or inspect the original pixels because raw
program snapshots and video are omitted. Use the live run for that test.

### Failure cases and scope

An early concurrent test returned a ball but then withdrew the rule on a
100 ms evaluation timeout. A separate run exposed a verification race
where the test driver could reuse a screen observation from before
activation. The driver now waits for a new observation before serving.
The published timings describe one sequential run. They do not bound
latency on a loaded host.

Synthetic tests cover different control assignments, relocated and
unaligned state, conflicting observations, duplicates, missing input
receipts, changed sites, malformed transfers and launch authorization.
The two games have different state layouts but share BIOS input and the
same objective. Discovery of other service families, visual objectives
or a way to change behavior beyond available inputs remains open.
