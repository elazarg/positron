# media-sink

`media-sink` is a tiny replaceable consumer for `media`. It validates the
frame/audio headers, acknowledges complete frames, and drains PCM while
counting bytes and overruns. It is useful as the first wiring acceptance for a
Doom world: the engine can run against the exact ownership contract before a
window/audio device is selected.

It is not a sound card and intentionally does not present pixels or play PCM.
The operator may replace it with a host-stream or physical-device reflex
without changing Doom or the gate.

## What it clobbers

Nothing outside its own `CONFIG` and `STATS` — it reads the rings and writes
five counters (ready, error, frames, audio bytes, overruns). On a header it does
not recognise it stores an error code and parks in `wfi` rather than guessing,
because a consumer that guesses at a malformed frame is how a torn frame becomes
a wrong frame.

## Assurance: `tested`

It ran in the workshop against the `media` producer and validated the headers
it was given; `tests/test_media_presentation.py` pins the ring offsets it and
the protocol document agree on. Not proved, not isolated: a bug here is a bug in
S-mode code the gate can still park and freeze.
