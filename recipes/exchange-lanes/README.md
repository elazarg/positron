# Exchange lanes — one column of scratch for arbitrary tile dependencies

The external frame format is fixed. No operation reads another lane, so
the consumer snapshots a column across all tiles before overwriting it.
The 256-byte array replaces a second frame. The code, data and stack share
a 4 KiB physical cell. The only other grants cover the control page and frame.
