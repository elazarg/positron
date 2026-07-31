# media-sink

`media-sink` is a tiny replaceable consumer for `media-v1`. It validates the
frame/audio headers, acknowledges complete frames, and drains PCM while
counting bytes and overruns. It is useful as the first wiring acceptance for a
Doom world: the engine can run against the exact ownership contract before a
window/audio device is selected.

It is not a sound card and intentionally does not present pixels or play PCM.
The operator may replace it with a host-stream or physical-device reflex
without changing Doom or the gate.
