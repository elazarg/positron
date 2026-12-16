# Record store, acknowledging too early

A deliberately defective build of [`record-store`](../record-store/README.md).
It is the same source with one constant changed: the receipt is sent after
the commit marker is written and before the flush that makes it durable.

It exists so that the power-cut cases have something to catch. A scorer that
passes this build has shown nothing about the correct one. Do not install it
to hold records.
