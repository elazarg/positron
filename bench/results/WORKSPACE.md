# One workspace across different environments

## Linux and a guest

On 17 December 2026 an ordinary Linux process on the ThinkPad started
with an in-memory note and acquired two storage providers. The
[recording](workspace/linux.json) comes from a Tk window on Xvfb.
The exercise injected text into the real widget and inspected its state.
It did not record user input.

- With no guest imported, the first save produced a 52-byte text file.
- While the RV64 guest started, the editor accepted another line. The
  insertion point and selection survived the attachment. It saved 93
  bytes via the guest. An edit made before the completion was handled
  stayed marked as unsaved.
- The guest reported a 1,024-byte record limit. At 1,025 bytes the
  operator selected the folder and the second file matched the draft.
- The process detached the guest, booted a fresh one with the same disk
  and read the 93-byte version back into the editor.

Reproduce from the root with the [native prerequisites](../../worlds/native/README.md),
the built records world, Tk and Xvfb.

```sh
xvfb-run -a python3 -m bench.native_workspace
python3 -m unittest tests.test_native_world
```

The native tests also cover a 1,024-byte guest write, a full provider,
a stale destination preview, an interrupted confirmation and a misleading
readback. Failure cases use a test store. The live exercise used one
host and a temporary disk. It did not remove host power, transfer a
process or run a physical machine as the provider.
