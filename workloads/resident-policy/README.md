# resident-policy — the E0 decision policy as cargo with no authority

`resident-policy` is the scripted decision policy of the
[E0 worker](../../bench/operator/e0_worker.py) (`decide`) written again in
`no_std` Rust for a hart of the machine. It is the first step of
[E4](../../bench/operator/OVERSIGHT.md#e4--move-one-dependency-at-a-time):
the same decisions, made inside. The
[report](../../bench/results/OPERATOR-E4-RESIDENT.md) says how it compares
with the Python policy and what it costs.

It reads one projection record from a memory cell and writes one decision
record to another. That is all it does. It makes no gate call, drives no
device and has no channel. Whoever holds the port reads the decision cell
and chooses what to do with it; in the experiments so far the answer is
always "record it and compare it".

## Entry

Start it in S-mode at `_resident_start` on a hart whose `pmpcell` is one
64 KiB cell that holds the image, its stack and both mailbox cells.

| register | meaning |
|---|---|
| `a0` | projection cell (mailbox word, then the record) |
| `a1` | decision cell (mailbox word, then the record) |
| `a2` | flags; bit 0: the `time` CSR may be read (`mcounteren.TM` is set for this hart) |
| `sp` | stack top |

The host side ([e4_resident.py](../../bench/operator/e4_resident.py)) uses
the cell at `0x81900000`: image at the base, stack top at `+0xC000`,
projection cell at `+0xD000`, decision cell at `+0xE000`.

`_resident_probe` is test equipment in the same image and is never reached
from the policy: `a0` = an address, `a1` = 0 to load from it or 1 to store
to it, `a2` = where to write a marker afterwards. The tests use it to show
that an access outside the cell traps.

## Delivery

A cell is a 64-bit mailbox word followed by a record. The writer puts the
record in first and then stores the record's sequence number in the word.
The resident acts when the word is non-zero and differs from the last
sequence it answered. It copies the record to private memory, checks it,
reads the word again (a word that changed means the copy may be torn, and
is dropped), decides, and writes the decision the same way: record first,
word last.

Between projections the hart sleeps in `wfi`. Every trap the gate takes on
the hart ends that `wfi`: the watchdog tick (10 Hz by default) and any
`sysreg` addressed to the hart, which is what the host uses as a nudge. The
resident counts each return from `wfi` and reports the count in every
decision, so a hart that stopped sleeping would show it.

The policy keeps no state between decisions, like the Python function. The
only words that outlive a decision are the last sequence answered and the
two counters.

## Projection record

Little-endian. Offsets are within the record. Numbers the policy compares
are IEEE binary64, so `5` and `5.0` are the same number here.

| offset | type | field |
|---|---|---|
| 0 | u32 | magic `E4PJ` (`0x4A503445`) |
| 4 | u32 | CRC-32 of bytes 8 to the end |
| 8 | u32 | length of the record |
| 12 | u16 | version (1) |
| 14 | u8 | policy variant: 0 scripted, 1 observe-only, 2 curious |
| 15 | u8 | present: bit 0 mission, bit 1 world, bit 2 runtime |
| 16 | u64 | sequence (the mailbox word must equal it) |
| 24 | u32 | `worker_generation` |
| 28 | 4 × u8 | number of client, sampler, app and decision entries |
| 32 | f64, f64 | mission `tests.p95_ms`, `tests.correct_fraction` |
| 48 | u32 | world observation number (`world/N`) |
| 52 | u32 | `world.revision` |
| 56 | u32 | number of `decisions_recorded` |
| 60 | u8 | `fenced` |
| 61 | u8 | `machine.state`: 0 absent, 1 running, 2 stopped, 3 unknown, 255 other |
| 62 | u8 | `profile.mode`: 1 consistent, 2 live, 255 other |
| 63 | u8 | number of outstanding decision names |
| 64 | f64 | `profile.period_ms` |
| 72 | u32 | runtime observation number |
| 76 | u8, u8 | `nomination` set, `probation` set |
| 78 | u8 | number of offered profiles |
| 79 | u8 | which budget figures are set (bit 0 `context_observations`, 1 `decision_time_ms`, 2 `memory_kb`) |
| 80 | u8 | which measured figures are set, same bits |
| 88 | 3 × f64 | budget figures |
| 112 | 3 × f64 | measured figures (`context_observations_max`, `invocation_ms.median`, `memory_kb`) |
| 136 | 32 bytes | `worker_profile`, NUL-padded |
| 168 | | outstanding names, 24 bytes each, NUL-padded |
| | | offered profiles, 64 bytes each: name (32), eligible (u8), declared-figures mask (u8), 6 pad, 3 × f64 declared |
| | | client windows, 40 bytes each: window (u32), flags (u8: bit 0 `p95_unbounded`, bit 1 a p95 figure is present), 3 pad, f64 `p95_ms`, `correct_within_deadline`, `scheduled`, `incorrect` |
| | | sampler windows, 32 bytes each: window (u32), number of revisions (u8), `machine_stops` set (u8), 2 pad, the first four revisions (4 × u32), f64 `application_paused_fraction` |
| | | app windows, 4 bytes each: window (u32) |
| | | decisions, 40 bytes each: name (24), purpose (1 trial, 2 revert, 255 other), state (1 applied, 255 other), client outcome (0 none, 1 confirmed, 2 contradicted, 255 other), profile mode (0 none), outcome window (u32), f64 profile period |

Capacity: 8 outstanding names, 8 offered profiles, 16 windows of each kind,
16 decisions; at most 4,088 bytes. The 961 archived projections are 168 to
604 bytes, 412 at the median.

The record carries every field `decide` reads and no other.
`FIELDS_NOT_CARRIED` in [e4_record.py](../../bench/operator/e4_record.py)
lists what the external worker is shown that the resident is not.

## Decision record

Always 504 bytes.

| offset | type | field |
|---|---|---|
| 0 | u32 | magic `E4DC` (`0x43443445`) |
| 4 | u32 | CRC-32 of bytes 8 to the end |
| 8 | u32 | length (504) |
| 12 | u16 | version (1) |
| 14 | u8 | operation: 0 refused, 1 wait, 2 try, 3 resolve, 4 escalate, 5 nominate |
| 15 | u8 | reason for a refusal |
| 16 | u64 | sequence of the projection this answers |
| 24 | u32 | `worker_generation` of that projection (0 in a refusal) |
| 28 | u32 | the CRC field of that projection record, echoed |
| 32 | u64, u64 | `time` when the new sequence was seen and when the decision was ready (0 without the flag) |
| 48 | u64 | returns from `wfi` since start |
| 56 | u64 | decisions written since start, this one included |
| 64 | u8 | number of cited observations |
| 65 | u8 | text template: try 1 "consistent would be better evidence", 2 "live should remove the delay"; escalate 1 fenced, 2 outside budget |
| 66 | u8 | wait: event (1 `client_window`, 2 `any`); try: mode; resolve: action (1 keep, 2 revert) |
| 67 | u8 | resolve: claim (1 fixed, 2 harmful, 3 inconclusive); nominate: which figures are over the budget |
| 68 | 5 × u32 | wait: `timeout_s`; try: `ttl_s`, `expected_revision`, decision number, `within_s`, `progress_sample_age_ms_above` |
| 88 | u64 | try: the paused share of the window in tenths of a percent |
| 96 | 6 × f64 | try: predicted p95, period; nominate: three measured and three budget figures |
| 144 | 12 × 8 bytes | cited observations: kind (1 client, 2 sampler, 3 app, 4 world, 5 runtime, 6 decision) and a number (for a decision, an index into the names) |
| 240 | 32 bytes | nominate: the profile nominated |
| 272 | 32 bytes | nominate: the profile in force |
| 304 | u8 | number of names |
| 312 | 8 × 24 bytes | names: the decision resolved, or the outstanding changes of a fenced escalation |

A decision's sentences (a hypothesis, an obligation, a reason) are not
formatted on the machine. The resident picks the template and supplies each
number and name; `render` in `e4_record.py` writes the sentence. A new
trial is named `g<generation>-d<number>` from the two integers.

## Refusals

The resident refuses, and says why, rather than decide on a record it
cannot trust: 1 bad magic, 2 unknown version, 3 a length that does not
match the counts, 4 checksum mismatch, 5 the mailbox word and the record
disagree, 6 a count beyond capacity, 7 a field with no defined value, 8 a
number the decision record cannot carry (a paused share of 10¹² percent or
more).

## Assurance

- Agreement with the Python policy is **tested**, on the archived
  projections and on a constructed set that reaches every branch. It is not
  proved.
- CPU confinement to the cell is **isolated** by the gate's `pmpcell`. The
  tests read the PMP registers back and show that a load or store outside
  the cell traps. PMP does not constrain DMA, and this hart is given no
  device.
- Availability is not promised. A resident that stops answering is recorded
  as silent, and nothing waits for it.

Soft-float arithmetic comes from the compiler's built-ins. The image is
8.6 KiB of code and constants and 4.6 KiB of zeroed state.
