# Resident DOS drive cache

A supervisor hart serves file reads from a private block cache. Misses ask the
external drive provider for a block. A write needs a grant from this same hart.
See [the DOS world](../../worlds/dos/README.md) for the mailbox and launch procedure.
