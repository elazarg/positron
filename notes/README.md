# notes/ — the operator's durable memory

> "The memory map, delegations, obligations, and job table are the mind's durable notes, persisted
> to the machine's disk through an ordinary installed path — like any other data. The gate is
> stateless across reboots; on power-up, `hello` arrives and the mind restores the world from its
> notes. Machine crash ≠ mind crash." — DESIGN.md §5.3

This directory is that memory. It is not a filesystem, not a registry, and not a kernel structure:
it is what one particular operator wrote down about one particular machine, in a format that
operator chose. `harness/notes.py` is the reader/writer, and it enforces the three §6 disciplines
that a tired mind gets wrong — linear ownership, declared irreversibility, and commit uniqueness.

## Layout

```
notes/
  <machine>/
    ledger.json          the world: memory, resources and their owners, channels, reflexes, jobs
    manifests/*.json     assurance manifests — per obligation, how it is held
    journal.md           prose: what the operator decided and why (the part no schema captures)
```

A machine's directory is created the first time the mind brings it up and is updated on every
reconfiguration. Nothing here is authoritative over the transcript:
`./positron notes <ledger.json> --transcript <transcript.jsonl>` cross-checks the ledger against the
transcript that produced it, and a ledger claiming a reflex the transcript never installed is a bug
in the mind, not in the tooling.

## Which runs have a ledger

PLAN.md's definition of done asks, for every milestone, that `notes/` be consistent with the
transcript. The ledgers stop at M3. This table is the inventory on 2026-12-16; a missing ledger is
recorded as missing and none has been written after the fact. "Consistent" means the command above
printed `notes are consistent` for that pair on that date.

| Run | Ledger | Journal | Checked against | Result |
|---|---|---|---|---|
| M0 puppet | `notes/m0-puppet/ledger.json` | none | `bench/results/m0-exit/transcript.jsonl` | consistent |
| M1 gate | `notes/m1-gate/ledger.json` | none | `bench/results/m1-exit/transcript.jsonl` | consistent |
| M2 service checkpoint | `notes/m2-service/ledger.json` | `journal.md` | `bench/results/m2-service/transcript.jsonl` | consistent |
| M2 exit | `notes/m2-exit/ledger.json` | `journal.md` | `bench/results/m2-exit/positron/transcript.jsonl` | consistent; the ledger's `machine` field still reads `m2-service` |
| M3 checksum | `notes/m3-checksum/ledger.json` | none | `bench/results/m3-checksum/transcript.jsonl` | consistent |
| M3 society | `notes/m3-society/ledger.json` | none | `bench/results/m3-society/transcript.jsonl` | consistent |
| M4 shift, 15 runs | not in `notes/`; `bench/results/m4-shift-v1/t*/ledger.json` | none | the `transcript.jsonl` beside each | all 15 consistent |
| M4 diagnosis, 30 runs | not in `notes/`; `bench/results/m4-diagnosis-v1/t*/ledger.json` | none | the `transcript.jsonl` beside each | all 30 consistent |
| M5 transition timing | **none** | none | | not checkable |
| M5 NIC `become` | **none**; the evidence is a test, with no archived run | none | | not checkable |
| M6 | **none**; no board has run | none | | not applicable yet |

No experiment after M4 has a ledger. That covers every other run directory under `bench/results/`:
`interactive-v0`, `local-agent-v0`, `operator-smoke`, `exchange-v0`, `control-v0`,
`control-handoff-v0`, `federate-v0`, `adaptive-servo-v0`, `dos-v0`, `dos-improvisation`,
`dos-repair`, `dos-discovery`, `dos-evolve`, `dos-external`, the four `dos-optimize*` directories,
`durable`, `owner-access`, `history`, `continuity`, `robustness`, `synthesis`, `unix-evolution-v0`,
`x86-boot`, `x86-link` and `x86-live`. Several of them archive their own records instead: verdicts,
client journals, receipts, and for `interactive-v0` a world declaration with an assurance section.
Those are not in this ledger format and `./positron notes` does not read them, so for these runs
ownership, irreversible commits and per-obligation assurance were never audited by this tool.

Two parts of the layout above are also unused so far. No machine has a `manifests/` directory:
assurances are stored inside `ledger.json`. Only the two M2 machines have a `journal.md`.

The [experiment index](../bench/results/EXPERIMENTS.md#index-of-every-report) lists every report
with its raw data and status.

## The ledger

Every non-shareable resource has at most one owner at any instant. `claim` refuses to give a
resource a second owner — delegation transfers ownership, nothing duplicates it. That refusal is
the whole of §6's linear ownership, and it is worth having as code rather than as a good intention.

Channels are declared with an irreversibility class before anything is committed on them:

| class | meaning | commit discipline |
|---|---|---|
| `revocable` | private memory, speculative computation | none required |
| `rollback-safe` | idempotent, or transactionally buffered | none required |
| `compensable` | cannot be undone, but has a defined remedy | **required** |
| `irreversible` | emitted packets, missed deadlines, actuator motion | **required** |

`Ledger.commit(channel)` stamps the next sequence number and records it as spent. A number is
issued at most once, ever — *including across a Stage-II rollback* (§10.2). Rollback restores
internal state; it does not un-send a packet, and the ledger is built so that no code path can
pretend otherwise.

## Assurance manifests

Per obligation, not per program. One workload may hold three obligations by three different means:

| assurance | what it means |
|---|---|
| `proved` | a checked certificate exists — **evidence is mandatory** |
| `isolated` | hardware confines the failure (PMP cell, IOMMU domain) |
| `guarded` | a guard enforces it; the guard's soundness is trusted |
| `tested` | it held in the workshop, statistically |
| `judgment` | the operator's judgment alone — **residual risk is mandatory** |

`Ledger.audit()` fails on a `proved` with no evidence and on a `judgment` with no stated residual
risk. That is DESIGN.md §13.7 — "assurance dishonesty" — made into a test that can go red. If it
never goes red across the project, that is itself a result worth reporting.

Repeating `Ledger.undertake` with the same ID and contents returns the
existing promise. Changing any field requires an explicit
`revision_reason="..."`. The journal keeps both versions and the reason.
For a single writer, `Ledger.save(path)` syncs a private temporary file,
replaces the selected snapshot, then syncs the directory and any newly
created directory entries on systems with directory handles. A directory
sync failure can leave the new file visible but its durability uncertain.
Check it before resuming. The ledger does not reconcile concurrent writers
or automatically save after each operation.

Run `python3 -m unittest tests.test_notes` to check duplicate commitments,
interrupted saves, and the six committed ledgers. The interruption test
injects a failed sync in a temporary directory. Physical power loss is untested.

## Abstraction inventory

Reflexes and channel-wired jobs name executable abstractions. Protocols and
control transports have no entry point of their own, so the ledger records them
as `components`, each with an evidence sentence. An unevidenced component makes
`Ledger.audit()` fail. The transcript carries the corresponding structured
inventory notes; `tools/inventory.py` accepts a semantic name only when the
successful pokes, entries, routes, or backend named as its evidence actually
occurred.
