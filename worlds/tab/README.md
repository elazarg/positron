# A workspace in a browser tab

Run `./positron world tab --open` from the repository. To choose Chrome
yourself, omit `--open` and visit [the local page](http://127.0.0.1:8788/)
in Chrome. The first launch downloads a pinned Pyodide archive from npm
and verifies its SHA-512 digest. Subsequent launches use the verified copy
in `build/cache/`. No npm installation, emulator or native editor is needed.

When **Ready to write** appears, stop the server with Ctrl+C in the
terminal if you like. This tab can keep editing, saving and reading.
Start the command again before opening a new tab or reloading. Use the
same browser profile and address, including the port, to reach the same
browser storage. A different `--port` gets a separate history.

![Workspace showing a browser revision read back in Chrome](workspace.png)

The [monitor](../../harness/monitor/README.md) shows the last verified
copy of the current draft under **Now**. **Next save** can name a
different destination. An uncertain save changes **Next** to **Check save**.

Select **Count text** to count characters and lines in the current
draft. The count runs locally in WebAssembly, even with the server
stopped. The next edit clears the result. The tab has no binding to
the [native process providers](../native/README.md#count-text).

## Try it

1. Write a note. It starts in memory. **Attach browser storage** checks
   that storage and keeps the current draft. Press Ctrl+S to save.
   **Verified** means the operator read back the same UTF-8 bytes.
2. Attach **Tab storage**, add a line and save again. **Next save**
   follows the most recently attached writable store. Each store
   maintains its own revision numbers. Detaching leaves its copies alone.
3. With the server running, reload. Attach **Tab storage** and use
   **Open latest** to recover the second version. Close the tab and
   open the address in a fresh tab. Attach **Browser storage** and
   use **Open latest** to recover the first version.
4. Use **Refresh** to update the observations. A small test write
   cannot predict whether the whole draft will fit. If a save is
   uncertain, use **Check save**. The operator reads the exact slot
   before allowing a retry. The draft stays in the editor.

## Where things run

The [launcher](../../harness/worlds/tab.py) serves a fixed set of files
on loopback. The [page](app.js) loads CPython via Pyodide in WebAssembly
and imports the [same operator file](../../harness/workspace.py) as the
[Linux workspace](../native/README.md). On edits the operator receives
the byte count. On save or an explicit count it receives a snapshot.
The [browser adapter](storage.py)
uses `localStorage` for the browser and `sessionStorage` for the tab.
The server has no endpoint for drafts or storage operations.

Each store holds one note's history under `positron.note.v1.`. Cooperating
tabs queue writes using a Web Lock. They can append separate revisions
of the same note. They never merge concurrent edits. Use a dedicated
origin for this workspace. Other code served at that origin can access
the same unencrypted data. Attachment controls what the workspace uses.
It does not change the browser's site permissions.

The tab needs WebAssembly and Web Locks. Browser policies, quotas, clearing
site data and session lifetime all affect retention. Keep an independent
copy of important work. A successful readback measures the present state.
The open tab holds the draft and any pending save in memory. There is no
synchronization with a Linux folder, a guest or the Predator.

See the [Chrome run and repeat command](../../bench/results/WORKSPACE.md#chrome).
