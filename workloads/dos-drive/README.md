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
