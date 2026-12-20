# Transcript checks

Keep `transcript.jsonl`, its `.blobs/` directory when present, and its
`.seal` file together. If compressing a recording, preserve the original
bytes when decompressing. Close the writer before archiving a session.

Each new record's `prev_sha256` names the preceding JSON line, including
its original spacing and excluding its final LF. The first record names
the SHA-256 digest of empty bytes. A gap marker names the previous intact
record and separately describes the intervening damaged bytes. On close
the writer syncs the log, then atomically publishes the record count and
last record digest in the adjacent seal. That second file makes loss of
whole final records detectable.

The inspector and `read_transcript()` can still read an open log. A missing
or stale seal leaves the ending unverified. A new writer can continue a
valid unsealed prefix after a crash. It refuses to overwrite evidence of a
clean cut before a published ending. A torn line is retained and marked as
a gap on reopen. A fresh seal covers the recovered record sequence. It
cannot establish what an interrupted command did, recover lost records,
or authenticate an author who controls both files.

Old sessions without links or a seal remain readable. Their endings cannot
be checked for loss at line boundaries. Appending to a legacy log links
the new header to its last old record. The earlier records have no links.

Run `python3 -m unittest tests.test_transcript tests.test_records_bench`
to exercise clean close, interruption, gap recovery, changed records, lost
suffixes, legacy logs and archive copying.
