# One workspace across different environments

## Returning to the selected folder

On 22 December 2026 **v0.13.16-vm passed ten boots** under KVM and TCG.
The [record](workspace/portable-keep-v2/trial.json) includes the original
eight cases repeated with the new protocol and two new folder swaps.
The VM application counted 1,940 lines and 33,792 bytes. The published
application and mouse driver still match their v0.13.6 hashes.

| Check | KVM | TCG |
| --- | --- | --- |
| Graphics and lost receipt | 60,059 ms offline | 60,036 ms offline |
| Text and failed first read | 60,035 ms offline | 60,041 ms offline |
| Different readback | Conflict | Conflict |
| Disconnected after receipt | Unknown, then verified | Unknown, then verified |
| Original folder restored | `cedar` verified, `cedartree` in RAM | `willow` verified, `willowtree` in RAM |

The [folder swap](../portable_keep/binding.py) runs the service used by
the interactive command. In each guest the runner replaced the folder
after confirmation, keeping the same path. The service refused the
request. The runner closed the socket, typed `tree` and changed workers.
A new service on the same slot got a different attachment ID. Neither
directory received a file. [The guest asked for the original folder](workspace/portable-keep-v2/changed.png).

After the next reconnect the original service published once. The
runner switched directories again before readback. This time it placed
identical bytes under the same filename in the replacement directory.
The guest ignored a matching reply with the second service's ID.
The original service reported the change without reading either
file. The [verified result](workspace/portable-keep-v2/restored.png)
required a third reconnect and a new read of the selected directory.
Each original service recorded one put and one read. The alternate
services recorded neither. The guest disk checks passed in all ten boots.

The [interactive command](../portable_keep/README.md#try-a-note) also
ran under KVM in a QEMU window on an isolated X display and through a
pseudo-terminal. The first kept `violet` while the draft reached
`violetsky`. The second kept `lilac`. Both files were readable after
QEMU closed. These were separate manual command checks outside the ten
recorded boots. Only disposable directories and synthetic notes were used.

[Run the matrix](../portable_keep/README.md#reproduce). The service
keeps the selected directory open within one process. A new process
gets a new ID even when it opens the same folder. These IDs distinguish
attachments on a trusted link. They establish no remote identity.
Recovery after host restart, interrupted frames, power loss and a
physical Bluetooth transport remain untested.

## The portable scratchpad keeps one revision

On 22 December 2026 **v0.13.15-vm passed eight boots**. The
[trial record](workspace/portable-keep-v1/trial.json) includes the build
inputs, requests, Linux folder trace, observed statuses, screen hashes
and guest disk counters. The EFI program was 33,280 bytes and counted
1,899 lines. The standalone v0.13.6 program and USB mouse driver still
match the published Clang 21 hashes. No physical machine ran the preview.

![The confirmed text is sun and the editable note is sunrise](workspace/portable-keep-v1/verified.png)

The [runner](../portable_keep/__main__.py) entered `sun` in the actual
portable scratchpad. Confirmation without a store left the draft in RAM.
After explicit selection and confirmation, the host withdrew the service
before dispatch. It kept the socket open to catch unexpected requests.
A different store number failed to take its place. The runner added
`ri`, opened the device list, refreshed, returned to the draft, typed
`se` and replaced the worker. Both presenters showed [the wait reason
and next check](workspace/portable-keep-v1/waiting.png).

| Guest case | KVM offline | TCG offline | Observed effect per boot |
| --- | ---: | ---: | --- |
| Q35 graphics | 60,043 ms | 60,059 ms | One write. Socket closed during publication. One read request. |
| Q35 text console | 60,059 ms | 60,059 ms | One write. First read unavailable. Second read matched. |
| Q35 conflict control | Short | Short | No receipt. Blocked on [different bytes](workspace/portable-keep-v1/conflict.png). |
| i440FX receipt control | Short | Short | Socket closed on first read. [Unknown](workspace/portable-keep-v1/unknown.png) until a fresh read matched. |

Times are host monotonic milliseconds from withdrawal until the
reconnection check. Each minute passed with **zero write requests**.
On the two long cases the runner withheld the receipt, replaced the
worker again and delivered its obsolete check proposal. The screen
reported refusal. The successor could check the original revision.
The graphics case closed the socket after the file appeared and
before directory sync. Sync completed and the host reconnected.
A different process reopened `positron-00000001.txt` as `sun` before
the response and again at the end.

Wrong store, revision and obsolete read numbers failed to verify the
copy. The conflict control injected `sin` in the response. The stored
file still contained `sun`. The receipt control changed the emulated
chipset, keyboard path, USB controller and display. With the socket
closed, it typed one more character during the check and undid that
edit after the timeout. At double scale, the initial worker label
covered the last letter of the save status. The pixel check failed.
The [corrected display](workspace/portable-keep-v1/compact.png) fits
both labels in 640 logical pixels. No control repeated the write. The guest USB
and NVMe disk images remained byte-identical with zero writes or discards.

[Reproduce the experiment](../portable_keep/README.md#reproduce).
The host checks QMP pixels or the latest firmware console page.
A test peer supplies offers and injects faults. A single rule runs on
the CPU. Replacement starts it again under a new generation. The trial
covers one empty folder, one revision and one boot at a time. It leaves
physical input, Bluetooth, replacing the folder behind a reused identifier,
reboot recovery and power-loss durability open.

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

## One worker across three stores

On 20 December 2026 the [same request](../keep_replay.py) produced the
same five decisions with a Linux folder, a record store in RV64 QEMU
and Chrome 159.0.8154.58. The [comparison](../portable_workspace.py)
checked the worker source digest captured at `ce9ae35` and compared
the decision records field by field. Two runs gave identical
[results](workspace/portable.json).

The goal was a verified copy of a synthetic note's character and line
counts that a fresh workspace could reopen. Each provider had the same
role name in the trace. The adapter hid the target, then lost its
reply after a real write. The request and the outstanding attempt
remained in memory while the test replaced the decision worker twice.

| Worker | Decision | Observation |
|---|---|---|
| 1 | Wait | No eligible destination |
| 2 | Compute locally | Checked count report |
| 2 | Append | Unknown outcome |
| 3 | Check the original revision | Still unavailable |
| 3 | Check again on return | Exact report verified |

Each target received one publication and one successful read during
the request. The owner rejected a proposal from the retired worker.
The following checks took place separately after closing the original
store or document.

| Store | Where decisions ran | Evidence of retention |
|---|---|---|
| Linux folder | CPython on Linux | A new attachment saw one numbered revision with the expected bytes. |
| RV64 record store | CPython on Linux | A different guest boot reported the same store ID and reopened revision 1. The 1,024-byte limit covered this report. |
| Browser storage | Pyodide in Chrome | The normal editor in a fresh tab opened the report from the original origin and profile. The new tab's session area was empty. |

The Chrome trial also offered a matching copy in tab storage first.
It could satisfy a request limited to the current session. The fresh
workspace requirement excluded it even while browser storage was
unavailable. Chrome loaded the [shared modules](../../worlds/tab/runtime.js)
from a temporary loopback server. During the replay and editor actions
the server was stopped, the context was offline and no page requests
were observed.

In the fresh editor the test filled tab storage to its actual quota,
selected **Keep when ready**, typed a different draft and selected text.
After the test freed space the timer saved the requested snapshot without
a second command. The new draft remained unsaved, the selection survived
and the browser copy was unchanged.

Repeat on Linux with the built record service, QEMU and Chrome. The
[offline tests](../../tests/test_portable_workspace.py) use a stand-in
for Web Storage and check provider replacement. With QEMU available
they also move a disposable image while the guest is running.

```sh
./positron build
uv run --isolated --no-project --with playwright==1.55.0 python -m bench.portable_workspace
python3 -m unittest tests.test_portable_workspace tests.test_tab_world
```

This covers an in-memory request and later reopening its completed
result. The lost reply and outage were injected. There was no recovery
of unfinished work after process loss, physical disk removal, Predator
trial or live Windows run. Reopening depends on continued access to the
original store. A path check cannot guarantee that a directory or disk
will remain in place.

## A disconnected minute on x86

On 20 December 2026 the x86 guest accepted **109 edits in just over
a minute without the revision service**. It kept the request, caret,
private pad and CPU pin while the operator switched between two resident
workers. All four runs reopened exactly one 29-byte file. The later
106-byte draft remained on screen with **EDITS UNSAVED**.

The [runner](../x86_note.py) boots a disposable receiver and installs a
signed generation 15 dashboard in RAM. The original receiver starts with
the earlier keyboard panel. The USB build starts with the generation 13
dashboard and its preload catalog, as on the SanDisk. Both used QEMU's
keyboard and a model of the Bluetooth controller. The folder was a real
temporary directory on Linux.

| Receiver and recording | First to last edit in guest (ms) | Samples | Longest window (ms) | Draw p95 (µs) | Max (µs) |
|---|---:|---:|---:|---:|---:|
| [Original, KVM](workspace/x86-original-kvm.json) | 61,850 | 62 | 1,008 | 41 | 45 |
| [Original, TCG](workspace/x86-original-tcg.json) | 61,214 | 61 | 1,000 | 201 | 302 |
| [USB build, KVM](workspace/x86-preload-kvm.json) | 61,849 | 62 | 1,000 | 46 | 51 |
| [USB build, TCG](workspace/x86-preload-tcg.json) | 61,148 | 61 | 1,000 | 269 | 433 |

The timer covers handling a character in the editor through the fence
after framebuffer writes. It excludes the keyboard queue, display scanout
and the host's screenshot delay. The [pixel reader](../note_witness.py)
checked 119 complete frames per run. It compared all five lines, the
byte count and the caret including erased positions, the worker, Now,
Next and a recent CPU sample. Only synthetic input was used. Screenshots,
session material, folder identities and raw inputs stay out of the records.

### What the disconnect tested

1. The operator attached a folder, pinned CPU and left a separate edit
   on the private pad. A request for note bytes before Keep was refused.
2. The radio model disconnected. QEMU kept sending local keys and
   capturing pixels. No operator requests crossed the link. Tab froze A.
   The test edited B, including a correction and a line wrap, and
   switched workers halfway through the minute.
3. Reconnecting alone transferred nothing. A second folder was refused.
   The right folder returned, the worker changed again, and the owner
   rejected the previous worker's ticket. The current ticket allowed a
   single create-if-absent. The test disconnected inside the Linux
   store, after linking the numbered file and before syncing the directory.
4. The owner displayed **OUTCOME UNKNOWN**. It accepted another worker
   change and another character. After reconnect it refused a second
   payload fetch and asked the peer to read revision 1. Only a matching
   readback changed Now to **COPY VERIFIED**. Next still said
   **EDITS UNSAVED**. The test revisited the pad and the note, then
   shut down the guest, closed both stores and independently reopened
   the only numbered file.

The [native test](../../tests/native/notebook.c) checks both resident
decision functions against the [Python worker](../../harness/ganglion.py)
on 21,681 graphs. These include every ordered list of up to three
offers on three facts under all initial facts and goals. The remaining
cases use eight facts. A changed head, lost claim reply, missing result,
read-only offer, stale ticket and conflicting readback have additional
[offline checks](../../tests/test_x86_note.py).

### Two notebook runs with recorded observations

Two fresh boots at `dab43ca` used the same original receiver and notebook
image as the first two rows above. Each used disposable credentials, a
separate temporary folder and synthetic keys. Both recordings retain
119 frame readings, four refusals and eight revision states. The link
counters stayed fixed during the disconnected minute. Each store logged
one publication, a disconnect before directory sync and one readback.
Reopening the folder found one copy with the requested digest. All eleven
checks passed on the live result and again from each saved file. Neither
run retried a transport operation.

| Original receiver | Disconnected (ms) | First to last edit (ms) | Samples | Longest window (ms) | Draw p95 (µs) | Max (µs) |
|---|---:|---:|---:|---:|---:|---:|
| [KVM](workspace/note-dab43ca/kvm.json) | 62,072 | 61,503 | 62 | 1,002 | 129 | 185 |
| [TCG](workspace/note-dab43ca/tcg.json) | 62,077 | 60,778 | 61 | 1,009 | 354 | 430 |

These two runs used the same host, with some overlap. The timings
describe the recorded attempts. They do not estimate accelerator speed
or independent failure rates. The preloaded receiver has no corresponding
recording with the new observations.

```sh
for accel in kvm tcg; do
  python3 -m bench.x86_note --verify "bench/results/workspace/note-dab43ca/$accel.json"
done
```

### Repeat the x86 run

The original four archives above retain timings and outcome flags.
They lack the per-frame readings, link counters, refused operations
and storage events needed for a fresh check of those outcomes.
`--verify` now shows the historical claims under `reported_checks`
and sets the affected `checks` to null. The command exits unsuccessfully
when an observation is missing. The historical build selector pins the
original guest files by hash to identify the binary used on the Predator.
That identifies the image only.

New runs record the two link samples, monotonic times, refused operations,
revision states and epochs. Each frame contains the decoded indicators
and hashes of the five lines and caret strips. The verifier replays the
synthetic key sequence against these readings. The store logs publication,
disconnect, directory sync and readback in order. After the guest exits,
the verifier checks the reopened file name and digest against the original
request. All observations still come from the test host. This cannot
independently authenticate the host or prove crash durability. The runner
only creates a new output file after all checks pass.

After Escape the runner waits up to two seconds for a readable map or
pad, then checks the first readable selection or digits. A wrong pin or
number fails even when a later frame would match.

Use the [dashboard build prerequisites](../../gate/x86/touch/README.md#dedicated-screen)
and the pinned Git history. The USB build also needs the
[startup inputs](../../gate/x86/touch/README.md#build-and-check-the-receiver).
Run from the root on Linux. KVM needs access to `/dev/kvm`. For the
other accelerator substitute `tcg` for `kvm`.

```sh
python3 -m bench.x86_note --accel kvm --output /tmp/note-usb.json
python3 -m bench.x86_note --original --accel kvm --output /tmp/note-original.json
python3 -m bench.x86_note --verify /tmp/note-usb.json
python3 -m unittest tests.test_x86_note
```

The first four runs recorded zero transport retries. The body was 23,811
bytes in a 32 KiB bank. The trial adds 273 source lines. The older
receiver handoff totals 3,950 lines with the current mouse generator
count. The USB build already uses 3,995, so the experiment reaches
**4,268 lines**, 268 over the design target. Both counts include the
previous dashboard. The note build stubs the wired mouse to fit the bank.
The production boot image and gate are unchanged.

The worker change selects a different prelinked function. Both functions
share the owner's address space. This trial covers a lost observation
while the store completes its write. A lost claim before publication
can leave the outcome unknown indefinitely. It does not cover process
or power loss, a new session, physical input, radio interference or
Wi-Fi. The operator was explicitly told to keep a particular revision.

## Booting straight into the notebook dashboard

On 20 December 2026 a separate generation 16 EFI started on both
modeled laptop profiles. **N** opened an editable note before the first
connection. The [guest record](workspace/notebook-boot.json) covers
eight successful boots and four boots with an unrelated public key.
Repeating all twelve with fresh guest keys produced identical JSON.
Each of the following cells passed under both KVM and TCG.

| QEMU profile | F2 before a claim | F2 after publication and link loss | Wrong public key |
|---|---|---|---|
| Predator, 1920 × 1080 | 1 create, 1 read | 1 create, 1 read | Local console |
| ThinkPad, 1920 × 1200 | 1 create, 1 read | 1 create, 1 read | Local console |

All eight notebook runs typed **sun** while disconnected. After attaching
a temporary Linux folder, Tab selected those three bytes. The guest
received four more characters and switched workers. A second drawing
stopped one byte short with 4,169 or 4,183 bytes in the upload area.
Returning to the note discarded that drawing. Esc restored the map byte
for byte in the checked panel. The copy request kept its original ticket.

F2 changed the pairing key. The guest rejected the old ticket and
waited for the folder again. Before a claim the peer could still create
the requested revision. In the other case the link had dropped between
linking the file and syncing its directory. The peer completed the sync
and only needed to reopen the file after pairing. Every run had zero
transport retries and verified **sun**, with **sunrise** still editable.
The harness decoded the text, caret, CPU sample and controls from QEMU
frames. It typed the dashboard shortcuts **0** and **p** as ordinary
characters in the note, erased them, and checked the private pad
separately. The screenshot comes from the Predator profile in KVM.

![The guest shows sunrise, a verified copy and unsaved later edits](workspace/notebook-boot.png)

### What fits

| Item | Size |
|---|---:|
| Receiver sources | 2,420 lines |
| Dashboard and notebook sources | 1,499 lines |
| Identical files shared by both | −161 lines |
| Full wired mouse generator | 242 lines |
| Total | **4,000 lines** |
| Runtime program | 25,795 bytes |
| Zero-initialized data | 2,636 bytes at offset 28,672 |
| Space after the last section | 1,460 bytes in the 32 KiB bank |

The [builder](../operator/note_image.py) reproduces the generation 13
USB receiver before deriving the experimental sources in a temporary
directory. It counts the resulting sources, including headers and
assembly. Two former full drivers give way to a
[small startup routine](../../gate/x86/touch/boot/initial.c) with the generation 6
probe and transfer functions. The CPU graph shares the dashboard meter.
The generation 15 timing log stays in the original experiment. The
5,504-byte drawing upload now occupies its own field in the notebook,
within the already checked, unpublished display pages.

The build checks the original USB service addresses, firmware location,
media image and a single copy of the measured wired mouse program.
The standard signature check ran at boot. The refactored builder reproduced
the original generation 13 EFI byte for byte with the same temporary key.
The [generation 15 trial](../x86_note.py) reproduced its archived
23,811-byte program. QEMU's USB controller did
not match the mouse driver's Intel host check. It returned phase 3
with no reports. A native test models the touchpad descriptor and failed
wake and reset commands. **Physical pointer motion and startup are
unverified.** Generation 16 also lacks a working Wi-Fi companion.
That service still requires generation 13. No radio test ran.

### Repeat the cold boots

Use the full Git history, the project's x86 compiler and linker, QEMU
with UEFI, and the firmware inputs for the two laptop profiles. The
runner makes disposable guest keys and a temporary image. No stick or
paired laptop is needed.

```sh
python3 -m bench.notebook_boot --output /tmp/notebook-boot.json
cmp /tmp/notebook-boot.json bench/results/workspace/notebook-boot.json
python3 -m unittest tests.test_notebook_boot tests.test_touch_startup
```

Use `--accel tcg` on a host without KVM for half the matrix. The
optional `--screens DIR` writes only verified synthetic note frames.
Individual CPU readings and disposable signatures vary and are omitted
from the JSON. This tests replacement of a connection within one boot.
A reboot still discards the note and the request.

## Sharing the notebook with a background service

On 20 December 2026 the [generation 17 trial](../notebook_service.py)
kept the notebook active while signed programs took turns in the second
bank. The [record](workspace/notebook-service.json) covers 24 QEMU boots.
KVM and TCG each used the Predator and ThinkPad profiles. Each combination
ran three service cases, two pairing interruptions and one unrelated
public key control. Two complete runs of the final trial produced
identical JSON. No transport retry was needed. An earlier repeat ended
on signal 15 after 20 boots. It produced no record and is excluded.
The cause of that interruption is unknown.

The [receiver](../../gate/x86/touch/session.c) gives reports 24 and up to
the active program. A Wi-Fi loader can start work in response to one of
those reads. The [generation 17 build](../operator/note_image.py) moves
the notebook's two reports to 11 and 12, both routed to the foreground.
The [folder peer](../../harness/cockpit/revisions.py) chooses its pages
before attaching. A separate guest image accepts a companion on exactly
generation 17. The signatures, service role, version ordering, user input
and report dispatch checks remain in place. The stock receiver is
unchanged. Repeating the generation 16 experiment reproduced its
published JSON byte for byte.

| Program | Version | Signed bytes | Bytes uploaded | Lines with the notebook |
|---|---:|---:|---:|---:|
| [Turn counter](../companion.c) | 99 | 604 | 604 | 4,024 |
| [Board and cache check](../operator/note_preflight.c) | 77 | 2,676 | 2,676 | 4,178 |
| [Resident station](WIFI-INIT.md#usb-station-on-the-predator) | 72 | 29,496 | 352 | 6,520 |
| [Library station](WIFI-INIT.md#several-guides-on-one-association) | 76 | 29,496 | 29,496 | 6,715 |

The receiver and notebook still take 4,000 lines, including the wired
mouse program. The table adds each trial and its headers separately.
Every combination exceeds that boot target. The signed notebook body
occupies 25,795 bytes. The USB catalog and firmware match the generation
13 inputs. The resident program used the existing template. The library
program used a full upload. Both stations used the non-transmitting guest
configuration.

In all 12 service sessions the notebook refused a draft read until
**Tab** selected `sun`. The guest then typed `rise` and switched workers.
It rejected the previous worker's claim. Linux created revision 1
once and reopened it once. A separate file check found only `sun`.
The guest showed `sunrise`, **COPY VERIFIED** and **EDITS UNSAVED**.
It accepted another character and kept the draft through a second
board and cache check.

* In four counter runs the service advanced during typing and accepted
  one action. The link dropped between publication and the directory
  sync. Reconnecting verified the original revision. A new instance
  observed exactly one stop in the fixture's retained counters.
* In eight station runs the guest reported no device. The service
  stayed idle while the notebook offered a copy and while its readback
  was pending. An attempted dashboard edit was refused with the note
  open. The [writer](../operator/note_companion.py) deferred the event
  until **Esc** returned to the map. After switching views twice and
  pinning Wi-Fi, the harness read the status, transport and return
  instruction from the pixels. **N** restored the text and caret.

![The guest shows no Wi-Fi device, a note on Bluetooth and N to resume](workspace/notebook-service.png)

The old signed board and cache programs (14 and 15) staged successfully
but were refused at activation. They are older than the running
dashboard. A new read-only companion restricted to QEMU checked the
board and hashed all 47 firmware blocks and the whole cache before
and after each service session. The Predator profile matched all blocks
and the complete image. The ThinkPad profile matched zero blocks.
The checks do not establish that the firmware ran.

### Repeat the service sessions

Use the [cold boot prerequisites](#repeat-the-cold-boots) and a checkout
with Git history. No physical receiver, pairing window, access point
or administrator approval is needed.

```sh
python3 -m bench.notebook_service --output /tmp/notebook-service.json
cmp /tmp/notebook-service.json bench/results/workspace/notebook-service.json
python3 -m unittest tests.test_notebook_service tests.test_notebook_boot \
  tests.test_x86_note tests.test_ganglion_progress
```

Use `--accel tcg` to run the emulated half or `--screens DIR` for
verified guest frames. The displayed clock and disposable signing keys
stay out of the JSON. The screenshot is from the KVM Predator profile
with the library program active.

The notebook used the modeled Bluetooth link throughout. No Wi-Fi
device, association, traffic or physical keyboard was tested. An active
radio may have different timing or stop behavior. The physical tools
still require the measured generation 13 setup. A compatible hardware
startup procedure and a live transfer alongside local editing remain open.

## The ThinkPad revision service

On 20 December 2026 the [physical readiness check](workspace/peer-check.json)
found the provisioned Predator on receiver `9cdcf5a976972603`, confirmed
generation 13 with CPU pinned. The panel was awake. The controller
verified the touchpad and found no pending trial, upload or private pad
session. The wired mouse reported phase 4, a port reset or speed error.
There was no active mouse. This check read status only. The physical
notebook upload, keystrokes and screen observation are outstanding.

The [controller](../predator_note.py) ran twice with each accelerator.
The final [KVM](workspace/peer-kvm.json) and [TCG](workspace/peer-tcg.json)
runs each spent 62,061 ms disconnected. Only the elapsed time differed
between repetitions on each accelerator. The guests accepted seven
characters, sampled CPU 61 times and reopened the three-byte copy after
one write, one readback and two reconnects. Neither used a transport
retry. They used the same generation 15 body as the longer editing trial.
Each guest boot used a disposable signing key.

The ThinkPad loop remains available while the Linux folder syncs. A
[trial store](../operator/note_folder.py) asks the controller to close
the link between the directory entry appearing and directory sync. The
second reconnect rechecks the receiver and dashboard. The service can
then settle only the issued revision. The tests also cover a disconnect
failure and cancelling a blocked folder call.

```sh
python3 -m bench.predator_note --accel kvm
python3 -m bench.predator_note --accel tcg
python3 -m unittest tests.test_predator_note tests.test_x86_note
```

The [keyboard guide](../operator/GANGLION.md#try-the-notebook-on-the-predator)
gives the read-only command and the separate live procedure. The guest
observer checks the whole word `sunrise`, the worker change, caret and
status from pixels. On hardware the automatic checks have only counters,
request transitions and an independently reopened file containing `sun`.
A human must verify the later text and the screen. The trial discards
its folder after the check. A verified test revision is temporary.

## Recovering one Linux request

On 20 December 2026 the [Linux experiment](../keep_restart.py) killed
seven terminal owners and one Tk owner in separate temporary directories.
Each parent waited for a particular point, checked that a second owner
could not take the open recovery file, then sent SIGKILL to its own
child. A fresh workspace reopened the private selection. A second reopen
checked that finished operations did not start again. Three repetitions
matched the [recording](workspace/restart.json) exactly. The earlier
[in-memory exercise](#one-request-through-a-disconnect) still produced
the same JSON.

| At process death | After reopening | New writes |
|---|---|---:|
| No request | No selection | 0 |
| Original directory away | Waited through a different directory at the same path, then published and checked revision 1 in the original | 1 |
| Slot 1 recorded, put had yet to start | Empty folder observed. Kept the draft for review | 0 |
| Revision 1 published, no reply | A later revision 2 existed. Verified the bytes of 1 | 0 |
| Slot 1 recorded, another writer filled it | Reported a conflict. Kept the draft for review | 0 |
| Checks stopped after a missing reply | Waited for a manual check of revision 1 | 0 |
| Cancelled before dispatch | No outstanding request | 0 |

In the **window** run, the first process selected A and then typed B.
Only A crossed process loss. The second process restored A, accepted new
edits and selected some of the new text. When the original folder
returned, the editor verified A automatically. Its text, insertion point,
selection and unsaved indicator still described the later edit. Direct
inspection found one numbered file with exactly A.

```sh
xvfb-run -a python3 -m bench.keep_restart
python3 -m bench.keep_restart --no-gui
python3 -m unittest tests.test_keep_restart
```

The [opt-in editor mode](../../worlds/native/README.md#keep-across-process-restarts-on-linux)
uses the same worker and a new Linux request owner. The
[tests](../../tests/test_keep_restart.py) also change the marker,
copy the marker to another directory, fail the record commit before
dispatch and after readback, and check an unrelated database. A failed
preparation blocked publication. A failed acknowledgement kept the
attempt available for another check.

The interruptions cover process death on one Linux boot. The underlying
filesystems stayed mounted. The publication cut followed the return of
the folder's put operation. A crash inside the file writer can leave
a temporary name. A crash after recording the slot but before the write
can leave a missing revision. The user then decides whether to make a
new request. No host reboot, disk removal, private-text recovery from
unselected edits or Windows recovery was tested.

## Recovering after a Linux guest reboot

On 20 December 2026 the [reboot trial](../keep_reboot.py) interrupted
the Linux editor's [request owner](../../harness/worlds/native/recovery.py)
with its SQLite connection open. The [record](workspace/reboot.json)
covers 11 cases on each of KVM and TCG, 36 distinct Linux boots each.
Separate repeats on the two accelerators reproduced the combined record,
including the two boot archive digests. The 144 boots used only synthetic
text and disposable disks.

The [host](../linux/cold.py) killed QEMU with SIGKILL on receipt of a
serial checkpoint. The [guest](../linux/keep_guest.py) never unmounted
its volume or closed the editor first. Each recovery used a new VM and
the same 64 MiB ext4 disk. A final interruption and boot checked for
repeat work, read the files independently and counted temporary names.
The host checked distinct Linux boot IDs without publishing them.

| Interruption or change | What the updated editor did on restart |
|---|---|
| Selection committed, no revision claimed | Created revision 1 once, then verified it |
| Revision 1 claimed, no write yet | Reported a missing revision and kept the text for review |
| Revision 1 published, reply still pending | Read revision 1 once and verified it |
| Another writer filled the claimed slot | Preserved the other bytes and kept the selection for review |
| Cancelled before dispatch | Stayed idle with no revision |
| Already verified | Stayed idle with one revision |
| Another virtio disk took the old device number | Recognized the original volume on its new number and completed one copy |
| Another filesystem had the same path, device number, directory inode and copied marker | Waited without reading or writing a revision there, then completed one copy on the original volume |

All final boots were idle. Both review cases still offered the selected
text. No updated case left a `.px-*` name. Three comparison cases per
accelerator explain the changes.

* At `8c6d54b` the directory sync preceded temporary file removal. After
  the publication cut, a hidden hard link to the selected bytes returned
  alongside the correct revision. The guest checked both contents and
  inode. The updated writer syncs the directory after removing its own
  temporary names, including the write probe.
* The same earlier editor waited when the original disk moved from
  `vda` to `vdb`. Once the number was restored it completed the copy.
  The last boot showed two leftover probe names. A new recovery binding
  now records the filesystem ID when available.
* Starting with an older request and upgrading the editor still required
  the original device number. Restoring it completed the copy and left no
  temporary names. The new reader never guesses the missing filesystem ID.

To repeat, use an x86-64 Linux checkout containing `8c6d54b`, QEMU,
`mkfs.ext4`, static BusyBox in `/bin/busybox`, and `/usr/bin/python3`
with SQLite. Supply a readable kernel with built-in virtio block and
ext4. The measured host used Ubuntu 26.04.1, QEMU 10.2.1, Python 3.14.4
and SQLite 3.46.1. This example extracts the measured kernel locally.

```sh
inputs=$(mktemp -d)
(
  cd "$inputs" || exit 1
  apt-get download linux-image-7.0.0-48-generic=7.0.0-48.48 &&
  dpkg-deb --extract linux-image-*.deb unpacked &&
  chmod u+r unpacked/boot/vmlinuz-7.0.0-48-generic
)
python3 -m bench.keep_reboot \
  --kernel "$inputs/unpacked/boot/vmlinuz-7.0.0-48-generic" \
  --output "$inputs/reboot.json"
diff -u bench/results/workspace/reboot.json "$inputs/reboot.json"
python3 -m unittest tests.test_keep_reboot tests.test_keep_restart
```

Add `--accel tcg` to run only the emulated half without KVM. For another
kernel or userspace compare the case observations separately from the
build hashes. The measured Ubuntu package had SHA-256
`2dbea377706d1344c0bd9e98d094356e9698311bdc4d7b0aa457b42417e7d109`.
The trial uses no network in the guest and no host mounts or administrator
privileges. The workload runs as guest UID 1000.

The host stayed powered and QEMU used writeback caching. These cuts
cover guest RAM loss at selected boundaries. They leave physical power
failure, disk failure and interruption inside publication untested.
Old temporary names are left alone. A full clone can copy every identity
field. Only the explicit Linux selection is journaled. The x86
notebook's RAM and unselected text still disappear on reboot.

## Replacing the Linux peer

On 20 December 2026 a [Linux process](../peer_restart.py) serving a
generation 15 notebook in x86 QEMU was killed with SIGKILL. The guest
stayed up. Each row used a fresh USB boot, a temporary Linux folder and
the same notebook binary as the disconnected minute. [KVM](workspace/peer-restart-kvm.json)
and [TCG](workspace/peer-restart-tcg.json) gave the same results, with
zero transport retries. A second set of eight boots reproduced both files
byte for byte.

| Cut or intervention | Replacement service | Notebook after one more edit |
|---|---|---|
| Received the selection, before claiming | Claimed, created slot 1 once, reopened it and sent the bytes back | COPY VERIFIED, EDITS UNSAVED |
| Claim confirmed, before creating the file | Checked slot 1, observed absence and stopped | OUTCOME UNKNOWN, CHECK REVISION |
| Slot 1 published and synced, another writer then created slot 2 | Read slot 1 and sent it back. Left slot 2 intact | COPY VERIFIED, EDITS UNSAVED |
| Claim confirmed, another writer filled slot 1 | Read slot 1 and sent its different bytes back | COPY DIFFERS, CHECK PEER FOLDER |

The guest selected `sun` with Tab. With the process gone and the link
down, simulated keyboard input extended the note to `sunrise` and
switched workers. A fresh operator reconnected. We moved the directory,
created another in its place and copied the marker. A new service
rejected the substitute before any availability probe or revision
operation. The owner's report stayed unchanged. After we restored the
original directory, another fresh service handled the request.
A [pixel reader](../note_witness.py) checked the selected, disconnected
and final frames, including caret, CPU sample, decision worker and
the last edit to `sunrisex`. The parent independently reopened all
numbered files. Only the verified cases had a copy of `sun`.

```sh
python3 -m bench.peer_restart --accel kvm
python3 -m bench.peer_restart --accel tcg
python3 -m unittest tests.test_peer_restart tests.test_predator_note tests.test_x86_note
```

After a claim, even the availability probe that creates a temporary
file was absent from the new service's trace. The original guest
still held its request in RAM. The test parent kept the radio model
and relayed only notebook calls. The replacement received the folder
path, with no saved attachment ID, previous ticket or draft. This
tests loss of a service process on a running Linux host. Neither
machine rebooted during the copy. The compact ID distinguishes these
test folders and is public. No guarantee of uniqueness across all
filesystems or resistance to deliberate substitution is claimed.
A missing file after a claim remains unresolved. The guest lacks
evidence that a previous writer could no longer publish it.

## Teaching the worker to prepare a result

On 20 December 2026 the [Linux trial](../teach_workspace.py) reproduced
a case the [composition run](#keeping-a-derived-result) left open.
Only the counter was available at first. Only the folder was available
next. The original worker waited both times. An [advisor](../operator/preparation.py)
in a separate process found that having the checked count in hand
would have enabled a route in the second window.

The [record](workspace/teaching.json) gives the two observations, the
lesson and all evaluation schedules. The initial worker was frozen at
`ce9ae35`. The request owner from `fbd42c5` produced the same outcomes
before adding the product label to pending and verified snapshots.
The two source digests in the report identify the measured versions.
After strengthening the [portability replay](../keep_replay.py) to
require this label, a new Linux, RV64 and Chrome run still reproduced
[all three earlier results](workspace/portable.json) byte for byte.

With the advisor gone, the new worker still waited when the counter
was missing. On the counter's return it proposed a count. Reverting to
the original worker invalidated that preview. The counter received zero
calls beyond its initial probes. The trial then permitted a fresh
decision, got one checked report from the counter process and closed
the counter. The original worker finished the copy when the folder
returned. The adapter dropped the write reply. A replacement worker
verified the original slot. A separate process found one file with
the expected report.

### New requests after the advisor exited

We changed the draft, folder and provider, using local CPU counting
instead of the external service. Each arm ran all 64 ordered triples
of four observations. `C` makes only the counter available, `F` only
the folder, `B` both and `-` neither. After an issued write, every
arm got the same extra readback opportunity. No new write could
start in that extra window. The harness cancelled unfinished requests
after three observations.

| Policy | Verified copies | Counts run | Counts unused |
|---|---:|---:|---:|
| Original shortest route | 37 | 37 | 0 |
| Same route with one intermediate goal | 44 | 56 | 12 |
| First eligible action | 44 | 56 | 12 |

The first 37 had at least one simultaneous offer. Seven more had a
counter before a later folder. The remaining 20 had no feasible order.
Both eager policies ran twelve counts with no later place to publish.
Every verified copy survived a lost reply with one write. The
[tests](../../tests/test_workspace_teaching.py) compute the expected
outcomes directly from event order and compare every case. Repeat on
Linux from the repository root.

```sh
python3 -m bench.teach_workspace | diff -u bench/results/workspace/teaching.json -
python3 -m unittest tests.test_workspace_teaching tests.test_ganglion_composition
```

The advisor used a known operation contract, a scripted replay and an
explicit grant. It saw no text or service address in the input.
This was an open synthetic exercise. The processes shared a host and
checkout. Availability changes and reply losses were injected. The
64 schedules have equal weight here. They say nothing about the
frequency of real interruptions. No language interpretation, newly
discovered API, blind model evaluation or external inference was tested.
For a cheap requested report the [short fixed rule](../../harness/counts.py)
earned the same result without an advisor.

## Keeping counts in the editors

On 20 December 2026 the [native editor](../../worlds/native/README.md#keep-counts-in-folder)
and [offline tab](../../worlds/tab/README.md#keep-counts) used the
[first eligible action](#teaching-the-worker-to-prepare-a-result)
for a user-requested report. They prepared counts for the whole draft
at the time of the request and kept the result in the chosen history.
The worker can run a checked computation while the store is absent.
**Count text** by itself still creates no revision.

| Exercise | Interruption | Observed result |
|---|---|---|
| Linux, 850 × 650 window | Replaced folder at the same path. Stopped counter. Lost reply after write. | Timer verified one report in the original folder. Selection, caret and newer draft survived. |
| Linux, 1080 × 710 window | Same events, then stopped automatic checks | Manual check verified the report without another write. Draft remained in memory. |
| Chrome tab storage | Filled quota, kept counts, changed the text and selected part of it | Freeing space let the timer publish the earlier report to tab revision 2. Browser history stayed unchanged. |
| Chrome browser storage | Requested counts with a verified tab revision open | Browser revision 4 held the new report. The earlier tab revision still verified the draft. |

The [Linux recording](workspace/reports.json) used Tk on Xvfb, temporary
directories and a real [counter process](../../worlds/native/counter.py).
The [driver](../report_workspace.py) paused the call to that process
until Tk handled another edit. The original text contained six Unicode
characters and two lines. The adapter simulated the lost reply after
the numbered file was synced. An independent process reopened that
file. The two tests each used one count beyond initial checks, one
publication and one readback. The caret and selection were checked
through Tk. Modal answers for opening the earlier revision were supplied
by the test. A first version occasionally crashed when Tcl cleanup ran
on a worker thread. One interpreter now outlives all the windows and
workers. Twelve reruns with independent Xvfb displays reproduced the
recording, six with frequent garbage collection. Use a separate display
per concurrent run. On a shared X display another window taking the
primary selection clears the earlier selection in Tk.

The [Chrome recording](workspace/chrome.json) now includes the separate
report checks. The [test](../tab_workspace.py) observed the two Web
Storage areas directly. It exercised declining and accepting the
replacement prompt. On both platforms **Earlier…** reopened revision 1
after a newer report. The [Linux gate and guest run](workspace/linux.json)
also reproduced its original results with the updated operator source.
The guides show [the window](../../worlds/native/workspace.png) and
[the tab](../../worlds/tab/workspace.png) from the new runs.

Repeat from the root with Tk, Xvfb and Chrome. The native gate and
storage rehearsals above have additional build prerequisites.

```sh
xvfb-run -a python3 -m bench.report_workspace | diff -u bench/results/workspace/reports.json -
uv run --isolated --no-project --with playwright==1.55.0 python -m bench.tab_workspace
python3 -m unittest tests.test_report_workspace tests.test_tab_world
```

The [tests](../../tests/test_report_workspace.py) cover an unavailable
provider, a changed counter, manual reconciliation of a report whose
bytes equal the draft and a process exit with a report waiting. The
[tab tests](../../tests/test_tab_world.py) cover cancellation, missing
space and an interrupted report write. A waiting report is in memory
only. The Linux recovery option applies to the separately selected
draft copy. The report controls were tested on Linux and in Chrome.
The packaged Windows app and physical notebook have no result here.

## One question through a change of worker

On 20 December 2026 the [native editor](../../worlds/native/README.md#ask-ganglion)
ran in a virtual X display. A [fresh process](../worker_change.py)
requested a character count. The selected draft had three characters,
while a same-titled file in the worker's directory had ten. The user
interaction was scripted. It confirmed the draft while the destination
was away, closed the conversation and added four more characters.

The [recording](workspace/autonomy-v1/continuity.json) shows the
automatic check after the folder returned. Publication succeeded,
the harness withdrew the folder again and raised a timeout instead
of returning the receipt. A replacement worker inherited the request,
saw the outstanding slot and chose readback. The owner discarded both
the late suggestion and a prepared operation from the previous worker.
The store saw **one** append. A separate reader verified exactly one
file containing the original selection. The window reported **Draft
verified** and **Edits in memory** for the seven-character current draft.

Repeat on Linux with Python, Tk, Xvfb and xauth.

```sh
python3 -m unittest tests.test_autonomy
xvfb-run -a python3 -m bench.worker_change > build/continuity.json
cmp build/continuity.json bench/results/workspace/autonomy-v1/continuity.json
```

The test used a local temporary folder, a directory rename, an
injected timeout, a local process and deterministic decisions. It
establishes neither physical removal nor survival of an entire
conversation after a reboot. The independent [recovery checks](#recovering-one-linux-request)
cover just the selected Linux draft and its attempt. No online
account, physical drive or Predator was involved.

## Choosing between a draft and its counts

On 20 December 2026 the [fixed comparison](../operator/AUTONOMY.md#fixed-workspace-comparison)
at `2865123` ran on the Linux ThinkPad (Core Ultra 7 155U) with writes
disabled. Of 20 unchanged requests, 14 named one item by wording or
selection and six required a question. In four other cases the editor
changed state or worker before the reply arrived. It discarded all four
in each arm. There were zero calls to the store's write method.

| Decision source | Correct item | Needed question asked | Unnecessary question | Wrong item proposed | Median decision |
|---|---:|---:|---:|---:|---:|
| Scripted explicit choice | 14 | 6 | 0 | 0 | No human timing |
| Selection rule | 4 | 3 | 6 | 7 | 1 µs |
| Qwen2.5-Coder 1.5B Instruct Q4_K_M | 9 | 0 | 0 | 11 | 1.627 s |

The [per-case record](workspace/autonomy-v1/choices.json) includes
all inputs, proposals and timings. The model recognized “Hang on to the
words I wrote” without a selection. It proposed the draft for “Save it”
with two unselected items and even for “Never mind, don't save anything”.
It chose draft 15 times, counts five times and clarification zero times
on unchanged requests. The rule chose the wrong target when words
overrode selection. **Keep confirmation explicit.** Neither method
earned permission to infer what to publish.

The model used four CPU threads with a fresh context per decision.
Initialization after backend startup took 459 ms, followed by one
excluded warm-up of 1.300 s. The 24 scored prompts used 2,789 input
tokens. The adapter compared three single-token scores, masking the
hidden report when absent. Peak resident memory was 1,799,152 KiB
(1.72 GiB). Worst warm time was 2.568 s. The whole subprocess ran for
43.95 s. The model file had already been read for its digest. These are
single runs with a warm file cache, one prompt, fixed answer order and
a small authored set. They cannot separate model limitations from
prompt or label bias. No online service, GPU or Predator was tested.

Repeat the [build and run](../operator/AUTONOMY.md#fixed-workspace-comparison),
or recompute the scores, case coverage and controls without the model.

```sh
python3 -m bench.operator.workspace_choices --check bench/results/workspace/autonomy-v1/choices.json
python3 -m unittest tests.test_workspace_choices
```

The check uses the recorded proposals. It cannot establish the origin
of a proposal or reproduce an elapsed time.

## Whose copy did I see?

Across [20 attempts](workspace/copy-v1/handoff.json), the editor's operator
settled 18 correctly and kept two pending. Every attempt issued a single
publication. Only six cases established that the current draft could be
reopened. All ten cases with later edits kept the restart warning.

The [plan](../operator/COPY.md) at `0e54a42` specified ten events, each
with and without a later edit. The operator knew exactly what a correct
copy should contain before sending anything. The local worker selected
an append, the provider observed the bound prediction on entry, and a
fresh Python process inherited the request before readback. The old
worker's prepared check was rejected. The new worker could only wait or
check the original slot. The operator supplied metadata and kept the
selected bytes, store handles and paths private.

| Rule | Correct final conclusions | Wrong | Still open when answerable | Premature first answers |
| --- | ---: | ---: | ---: | ---: |
| Workspace, exact slot after settlement | 20 | 0 | 0 | 0 |
| Trust a normal return, wait otherwise | 4 | 0 | 16 | 0 |
| Decide from the newest visible file | 14 | 6 | 0 | 6 |

Correct includes the two cases in which waiting was the only justified
answer. A premature answer can turn out to be right. The last column
can overlap the others. Both comparison rules replayed the observations.
Neither made a second attempt.

An empty folder looked the same before two opposite outcomes. One
pending operation published the selected bytes. Another finished without
publishing anything. A third remained open at the last observation.
The attachment's `settled` indication distinguished a final observation
from an early look. A different file at revision 2 did not erase the
verified copy at revision 1. In the two cases where another writer put
identical bytes at revision 1, the worker's observations and the editor's
answer matched the lost-reply cases exactly. Only the fixture knew who
had written the file.

### Repeat the copy handoff

Run from the repository root on Linux.

```sh
python3 -m bench.operator.copy_handoff
python3 -m bench.operator.copy_handoff --replay bench/results/workspace/copy-v1/handoff.json
python3 -m unittest tests.test_copy_handoff tests.test_autonomy
```

The first command starts with empty temporary folders and compares the
whole result with the recording. The second scores the recording alone.
Use `--record` with an unused path for a new set. The [runner](../operator/copy_handoff.py)
controls a worker thread at a barrier before a real Linux folder
publication. A separate process reads the files before and after each
check. The scheduler, unavailable reading and reply losses are deliberate.
Both readers use the same host filesystem. The test exercises the editor
operator directly and measures neither disk durability nor operator
latency. The ordinary folder implementation is synchronous. No language
model, physical target or change of machine was involved.
