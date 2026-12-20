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

## Switching count providers

On 17 December 2026 the [Tk exercise](../native_workspace.py) continued
with the 93-byte guest revision still open. The [recording](workspace/linux.json)
shows the menu choice, the count displayed and the external providers'
advertised byte limits. Two runs produced identical JSON. The service
tests and the editor used synthetic text.

| Provider in order | Advertised limit | Characters | Lines |
| --- | ---: | ---: | ---: |
| Local workspace | — | 93 | 3 |
| [Independent Python process](../../worlds/native/counter.py) | 4,096 | 93 | 3 |
| [Hosted gate](../../hosted/README.md#text-statistics) | 65,536 | 93 | 3 |
| RV64 gate in QEMU | 65,536 | 93 | 3 |
| Local workspace | — | 93 | 3 |

Each switch preserved the selected text, the verified revision and the
next save destination. During a second hosted count the test inserted
another character before Tk handled the reply. The editor discarded the
old count and kept the edit dirty. The test removed that character
before continuing. The guest holding the revision and the guest doing
the count were separate processes.

The [service tests](../../tests/test_text_stats.py) sent a four-byte
character across a PXPT chunk boundary and counted 65,536 line feeds
on both gates. At 65,537 bytes the workspace chose local execution
without advancing the external request number. A later short request
used the same service. Synthetic controls cover a failed replacement,
wrong counts, bad framing, stale replies and a process that never greeted
the client. The [Rust tests](../../hosted/tests/gate.rs) also sent invalid
UTF-8, a sequence gap, a short header, a short body and an oversize length.

Repeat with the Linux prerequisites above, the [gate build](../../hosted/README.md)
and QEMU. The earlier native command runs the storage exercise alone.

```sh
cargo xtask check
python3 -m tools.ci_tests tests.test_text_stats
xvfb-run -a python3 -m bench.native_workspace --services
```

The [Chrome recording](workspace/chrome.json) now includes a local count
of the 148-byte multilingual note, 139 characters and five lines with
the server down. The operator source hashes match across both rerun
exercises. The browser has only the in-process provider. All external
results were checked locally. This measures agreement and continuity.
It gives no throughput, isolation or physical-board result.

On Linux, `cargo check --locked --manifest-path hosted/Cargo.toml --target
x86_64-pc-windows-gnu --all-targets` passed with the corresponding Rust
target installed. The new Windows service and packaged editor combination
has yet to run on Windows.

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

## Monitoring

On 17 December 2026 the [shared monitor](../../harness/monitor/README.md)
was exercised with the same Linux and Chrome tasks above. The original
JSON measurements reproduced unchanged. The Tk check also read the
labels after typing during attachment, falling back to the folder and
opening the guest revision. Chrome kept the verified browser revision
visible when the proposed destination changed to the tab. After the
quota refusal, the monitor showed **Save unverified** and **Check save**.

The [inspector run](workspace/inspector.json) used the published Exchange
recording. From record 314 it followed **Inspect last fault** to 170
and stepped to 172. The controller showed the trap and then the handoff,
each with the recorded scope. The test checked that live operator buttons
were absent. Both web views fit without horizontal page overflow at
320, 390 and 940 CSS pixels in that Chrome build.

To repeat, use the prerequisites above. The optional Tk screenshot needs
Pillow and a private Xvfb screen. These examples write into a temporary
directory.

```sh
out=$(mktemp -d)
xvfb-run -a python3 -m bench.native_workspace --screenshot "$out/linux.png"
uv run --isolated --no-project --with playwright==1.55.0 python -m bench.tab_workspace --screenshot "$out/tab.png"
uv run --isolated --no-project --with playwright==1.55.0 python -m bench.monitor_inspector --screenshot "$out/inspector.png"
python3 -m unittest tests.test_monitor tests.test_cockpit_scene
```

The [unit tests](../../tests/test_monitor.py) also check the shared
assets and a minimum 4.5 to 1 contrast ratio for the monitor text on
the two dark surfaces. These checks cover the examples and their
labels. They do not measure how readily people understand them. The
Predator supplied the reference design. No code ran on it in this test.

## One request through a disconnect

On 20 December 2026 two runs of the [Linux exercise](../keep_workspace.py)
produced identical [records](workspace/keep.json). The editor was a real
Tk window on Xvfb. A test adapter made a temporary Linux folder unavailable,
then let one write finish and suppressed its reply. The test supplied
synthetic text, replaced the Python decision worker before dispatch and
again before verification, and submitted a stale proposal. The request,
providers, timer and outstanding revision stayed in the same process.

The editor needed one **Keep when ready** action. Its own timer resumed
the request. It displayed an unverified save after the lost reply,
rejected the stale proposal and read the original revision back once.
A second process saw exactly one numbered file containing the original
bytes. The window retained the later edit, insertion point and selection
and still displayed **In memory** for the newer draft.

### Comparison with retry

The separate controller comparison used two empty folders. At request
time all eligible stores were offline. G became available first, then F,
then both. In the first case G was attached after the request. In the
second it was already attached and permitted. Each attempted write
lost its reply and made its destination unavailable until the final event.

| Allowed | Immediate Save | Retry on availability | Ganglion |
|---|---|---|---|
| F only | No request retained | One copy on F | One copy on F |
| F or G | No request retained | One copy on G | One copy on G |

In the [record](workspace/keep.json) each event gives its label, verified
source and pending source. The one-shot command correctly declined
unavailable storage. Both continuing policies completed without another
request. The retry handler is specific to initially empty stores.
This comparison demonstrates no advantage for search on its own.
The [tests](../../tests/test_ganglion_workspace.py) also exercise a full
store with a matching copy, stale capacity, a changed attachment, a lost
read, cancellation, a conflicting revision and a missing revision.

Repeat from the root on Linux with Python, Tk and Xvfb.

```sh
xvfb-run -a python3 -m bench.keep_workspace > /tmp/positron-keep.json
diff -u bench/results/workspace/keep.json /tmp/positron-keep.json
python3 -m unittest tests.test_ganglion_workspace
```

The adapter simulates loss. No network, physical disconnect or power loss
is involved. The editor selects a single store. The two-destination case
runs against the same request interface outside Tk. Nothing here measures
general language understanding, learning or transfer to another task.

## Keeping a derived result

The [second exercise](../compose_workspace.py) on 20 December 2026
checked the [decision worker](../../harness/ganglion.py) against the
source digest recorded at `ce9ae35`. The worker was unchanged. It
received facts and offers, without access to the text, case label
or expected result. The [four traces](workspace/compose.json)
reproduce on Linux from the repository root.

```sh
python3 -m bench.compose_workspace | diff -u bench/results/workspace/compose.json -
python3 -m unittest tests.test_ganglion_composition
```

The test used a fixed multilingual draft. The separately launched
[counter](../../worlds/native/counter.py) processed one request per
case after its two initial probes. The expected report contains nine
characters including both newlines, and two lines. In the three storage
cases, a separate process checked the exact report bytes and counted the
files in a fresh folder. Each write completed but the adapter suppressed
the reply. The test then closed the counter and replaced the worker
before restoring access to the folder.

| Case | Decision and observed result |
|---|---|
| Count only | Return the checked result from the service. No file requested. |
| Counter available first | Wait for the store, compute, write once and verify after reconnect. |
| Store available first | Wait for the counter, compute, write once and verify after reconnect. |
| Lost count | Discard the completed count at the adapter boundary. The worker selected an allowed local provider, then wrote once and verified after reconnect. |

All three stored reports matched with one numbered file each. The
[tests](../../tests/test_ganglion_composition.py) also change the byte
limit, withdraw a counter after its selection, reject a wrong reply,
and check that a computed report can outlive its provider while waiting
for enough space. The separate [editor test](#switching-count-providers)
covers a reply that arrives after the draft changes.

### What had to change

- The caller names a desired product, permitted computations and, for a
  copy, allowed stores. The [statistics adapter](../../harness/counts.py)
  defines the output format and uses the existing service checks.
- The [request owner](../../harness/keep.py) gained a rule for pure
  computation. It can try an alternative after failure, keeps the
  verified bytes and checks their actual size against the store.
  The earlier rule for uncertain writes still blocks a second publication.
- The worker still selects one step of a shortest path. The owner must
  offer a path all the way to the goal before the worker starts. Providers
  that are never available together could leave the request waiting.

The experiment covers one pure computation on a draft followed by one
optional copy. The actions, semantics and goal were supplied by the
experimenter. The worker learned no new rules. This is a test of reuse,
with no measured advantage over a dedicated count-and-store handler.
The availability changes and missing replies were injected in software.
No browser, Predator or reboot trial ran for this combination.
