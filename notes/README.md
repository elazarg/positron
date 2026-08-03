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
reconfiguration. Nothing here is authoritative over the transcript: `./positron notes check <machine>`
cross-checks the ledger against the transcript that produced it, and a ledger claiming a reflex the
transcript never installed is a bug in the mind, not in the tooling.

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

## Abstraction inventory

Reflexes and channel-wired jobs name executable abstractions. Protocols and
control transports have no entry point of their own, so the ledger records them
as `components`, each with an evidence sentence. An unevidenced component makes
`Ledger.audit()` fail. The transcript carries the corresponding structured
inventory notes; `tools/inventory.py` accepts a semantic name only when the
successful pokes, entries, routes, or backend named as its evidence actually
occurred.
