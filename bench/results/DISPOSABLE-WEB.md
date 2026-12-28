# A disposable renderer on Linux

On 29 December 2026, [Assemblium 0.10.0](https://github.com/abedelez/assemblium/tree/057ac2eaaceac2f4ff6a2df36b2918093540873c)
produced a recognizable picture of the [keyboard operator](../../gate/x86/operator.html)
with only a static x86-64 executable, the page and an empty output directory
mounted. The white background obscures the pale instructions. Keep this engine
experimental. Neither of our interactive pages passed.

![Keyboard operator with faint labels in the minimal mount](assemblium-operator.png)

## What worked

The stripped executable was 917,640 bytes. In a separate instrumented run,
one fresh process took 10.55 ms through PNG output and exit, peaking at
13,356 KiB RSS. This includes launching GNU time, excludes starting the
namespace and server, and says nothing about time to usable input.
The [measurements](assemblium.json) include the binary digest, page text,
loopback requests and system calls. HTTP samples include a requested
one-second idle wait. Each trace uses a second process and a fresh cache
so a cache hit cannot hide the network path.

| Test | Observation |
| --- | --- |
| Original operator with only SESSION prefilled as `12345678` | Headless text kept `---- ----`. Chrome returned `2008 8383` for NEXT 1, Add 8. |
| Reduced calculation with `parseInt(s,16)` | Got `2008 4165`, the result for decimal 12345678. Explicit hexadecimal accumulation returned `2008 8383`. This isolates a wrong answer in the reduced case. It does not explain every failure in the page. |
| Unmodified [tab](../../worlds/tab/README.md) on loopback | The workspace reported missing Web Locks. The feature probe found `navigator.locks` undefined. Startup stopped before Count text could run. |
| Direct call to [loadWorkspace](../../worlds/tab/runtime.js) without the UI | Requested Python sources but no Pyodide WASM. Python `2+3` produced `undefined` instead of 5. Exposing a WebAssembly object alone did not suffice. |
| Chrome 159.0.8154.112 control | The existing tab test passed with 139 characters and five lines counted offline, zero offline requests and successful revision recovery. |

The simplest useful boundary is one HTML input and one image output.
Linux still provides memory maps, file I/O, clocks, threads, synchronization
and process controls. The HTTP tests add sockets and cache writes. The trace
lists attempted calls, including failures, and cannot establish a minimum ABI.
The two PNG runs differ in size. The instrumented namespace also exposes
read-only /usr, including fonts, and temporary storage.

For a next trial, let the operator own the numbers and supply a completed
read-only report. Compare every label and value against the source, discard
the renderer and repeat with a fresh process. Leave command generation,
storage and validation outside the renderer. No GUI interaction, live web,
UEFI port, hostile content isolation or cross-engine handoff was tested.

## Repeat

Use Linux x86-64 with unprivileged Bubblewrap namespaces, NASM (tested
with 3.01), GNU binutils (2.46), make, Python 3, GNU time and strace.
Run from the POSITRON root. The tab fixture uses the usual digest-checked
Pyodide download on a cache miss. The engine runs with private loopback,
a cleared environment, temporary profiles and no project or home mount.

```sh
work=$(mktemp -d)
git clone https://github.com/abedelez/assemblium "$work/src"
git -C "$work/src" checkout --detach 057ac2eaaceac2f4ff6a2df36b2918093540873c
bwrap --unshare-all --clearenv --setenv PATH /usr/bin --ro-bind /usr /usr \
  --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/bin /bin \
  --bind "$work/src" /src --chdir /src --dev /dev --tmpfs /tmp make -j4 assemblium
python3 -m bench.disposable_web "$work/src/assemblium"
mkdir "$work/out"
bwrap --unshare-all --clearenv --ro-bind "$work/src/assemblium" /engine \
  --ro-bind "$PWD/gate/x86/operator.html" /operator.html --bind "$work/out" /out \
  /engine --headless --screenshot /out/operator.png file:///operator.html
file "$work/out/operator.png"
```

A successful probe exit means the measurements completed. Inspect `matches`,
the workspace error and loader text before drawing any compatibility conclusion.
For the controls, use Chrome, uv and a fresh profile.

```sh
sed 's/id="session"/id="session" value="12345678"/' gate/x86/operator.html > "$work/filled.html"
google-chrome --headless --user-data-dir="$work/chrome" --dump-dom \
  "file://$work/filled.html" | grep '<output'
uv run --with playwright python -m bench.tab_workspace
```
