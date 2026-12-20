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

It reads `CONFIG`, writes the consumer sequence at offset 48 of each
ring and updates five words in `STATS` (ready, error, frames, audio bytes,
overruns). On an unrecognized header it stores an error code and waits
in `wfi`.

## Assurance: `tested`

The [protocol test](../../protocols/media.md#audio-ring) boots the sink in
QEMU with the documented headers and simulated producer writes. A bug
here is a bug in S-mode code the gate can still park and freeze.
