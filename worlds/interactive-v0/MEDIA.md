# Doom media wiring

The interactive world now has a defined media target, but the current
`terminal-stream` image intentionally remains text-only. Doom is installed as
ordinary application cargo when this document's contracts are wired into a
world; it does not acquire a gate ABI.

The required world additions are:

* a `framebuffer-v1` region (two 320×200 indexed slots);
* an `audio-v1` PCM ring (44.1 kHz, stereo, signed 16-bit);
* a media reflex that owns presentation and sound output; and
* an immutable, operator-supplied IWAD region.

`protocols/media-v1.md` is the normative layout. `harness/media.py` is the
host-side stream codec used by evidence runners. The Doom platform maps
`DG_DrawFrame` to the frame publisher, `DG_GetKey` to the existing input ring,
`DG_GetTicksMs` to the world clock, and `DG_SleepMs` to bounded polling. Its
sound module mixes effects/music into the audio ring; the host may render that
PCM live or record it without changing the application.

This separation is intentional: display and sound are reflexes chosen by the
operator, not capabilities smuggled into the gate. A missing display or audio
consumer can only lose media and increment a counter; it cannot revoke the
operator's recovery path.
