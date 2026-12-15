# Resident DOS drive cache

A supervisor hart serves file reads from a private block cache. Misses ask the
external drive provider for a block. A write needs a grant from this same hart.
See [the DOS world](../../worlds/dos/README.md) for the mailbox and launch procedure.

## Optional live tuning

The single requester may use READ (1) for direct indexing or READ_FOLDED
(6) to XOR the block number with a shifted copy. For a folded read,
`req.valid` carries a right shift from 1 to 32. For either read, bit 32
selects the longer idle poll budget. The driver replaces this consumed
field with the idle poll count before acknowledging. FILL still uses
`valid` as a byte count. Placement changes invalidate every tag and
leave write protection untouched. See the [operator guide](../../worlds/dos/OPTIMIZE.md).

## Generated functions

INSTALL (7) takes a little-endian 32-bit mask with bit zero set, followed
by up to 32 eight-byte comparisons. Mask bit i selects block >> i. Only
bits 0 through 23 are permitted so the low nine result bits agree at
both integer widths. The compiler emits a slot function and a decision
function. Each comparison packs the following fields in `<HBBHH` order.

| Field | Accepted values |
|---|---|
| Left | Even byte offset 0 through 510 |
| Relation | 0 through 5 for ==, !=, <, >=, >, <= |
| Operand kind | 0 for a second offset, 1 for the parameter, 2 for a constant |
| Right | Even offset, zero for the parameter, or a biased unsigned 16-bit constant |
| Action | 0 through 15 |

Validation finishes before replacing the old pair. Output in the data
area starts with the slot length and combined length as two 16-bit
instruction counts, followed by the emitted 32-bit words. The driver
synchronizes instruction fetch before use. Its private cell holds both
code and stack. The host receives a copy for evidence. The gate and
ordinary DOS clients have no compiler interface of their own.

READ_INDEX (10) uses generated placement for a normal read. READ_RECORD
(8) and FILL_RECORD (9) require a complete, aligned 512-byte sector.
Both put the parameter into bits 16–31 of `valid`. A fill supplies the
payload size in the low 16 bits. On success the consumed field returns
the action in bits 32–63 and polls below. The driver checks full tags
and available bytes before classifying. A write invalidates the active
mapping. See [live synthesis](../../bench/results/SYNTHESIS.md).
