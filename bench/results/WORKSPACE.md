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

## Chrome

On 17 December 2026 the [browser exercise](../tab_workspace.py) ran
headless Google Chrome on the ThinkPad in an isolated Playwright context.
The [recording](workspace/chrome.json) covers four document loads. For
each load the test hashed the operator source in the HTTP response. It
matched the file used in the [Linux run](workspace/linux.json). Only
static GETs to loopback were observed while loading. Before editing, the
test shut down the HTTP listener and put the browser context offline.
The page issued zero requests during the offline intervals.

- A synthetic note with Hebrew, an emoji, blank lines and a final newline
  occupied 148 UTF-8 bytes. Attaching browser storage preserved the
  selection. Ctrl+S saved the note. The test independently compared
  Chrome's storage entries with the source strings.
- A separate 183-byte tab revision survived a same-tab reload. After
  closing the tab, a fresh tab in the same context saw the browser copy
  alone. The test restarted the server for each new document.
- The test filled the fresh tab's session storage until a small probe
  could succeed but a 2,048-byte note exceeded the quota. **Check save**
  found no revision. The draft and browser copy survived. Removing
  the filler let an explicit retry succeed.
- A held Web Lock queued two tabs behind it. With both writes waiting,
  the first editor accepted more typing. On release, the queued snapshots
  became revisions 2 and 3. The subsequent edit stayed unsaved.

To repeat, install Chrome and use the [tab launcher](../../worlds/tab/README.md)
or let the exercise populate the runtime cache. Only the exercise needs
Playwright. Use `--chrome PATH` for another executable location or
`--screenshot PATH` to capture the first verified revision.

```sh
uv run --isolated --no-project --with playwright==1.55.0 python -m bench.tab_workspace
python3 -m unittest tests.test_tab_world
```

The result covers one Chrome build, one profile lifetime and cooperating
tabs. The measurements come from the test harness and its browser APIs.
They do not establish power-loss durability, offline page startup,
browser restart recovery or operation of the gate inside WebAssembly.
