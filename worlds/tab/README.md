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

## Keep when ready

Attach a store and select **Keep when ready** on its row. The tab captures
the current text once. **Browser storage** can supply a copy to a fresh
tab at the same address in the same profile. **Tab storage** keeps a copy
for this tab's session. A pending request stays with the selected store.

If the initial check finds storage unavailable, **Next** shows what the
tab is waiting for. The first automatic check runs after one second.
Each wait doubles up to 15 seconds. **Check queued copy** checks sooner.
Keep typing while you wait. Later edits need their own save.

**Cancel copy** drops an unstarted request. If a write has an uncertain
outcome, **Stop checks** returns control to **Check save**. A small probe
can succeed even when a larger write exceeds quota. If the exact revision
is missing, the request ends without success. Free space and request a
copy again. Reloading or closing loses the in-memory request.

The [Chrome test](../../bench/results/WORKSPACE.md#one-worker-across-three-stores)
checks the distinction between the two storage lifetimes and verifies
automatic recovery after freeing space.

## Keep counts

Choose **Keep counts** on the storage area where you want a report.
The tab counts the whole draft as it was when you clicked and prepares a
two-line revision. If the chosen area is full, the request can
wait for space. The tab keeps later edits separate and leaves the
other store alone. **Check report** checks sooner. **Cancel report**
stops an unstarted copy. **Stop checks** after an uncertain write
leaves its original revision available for manual verification.

The report uses the same history as notes. It does not save the draft.
Use **Open latest** to edit the newest revision, including a report.
With more than one revision, **Earlier…** lets you enter an older
revision number. Both operations ask before discarding unsaved text.
The [offline Chrome run](../../bench/results/WORKSPACE.md#keeping-counts-in-the-editors)
exercised both storage areas, including a real quota wait.

## Where things run

The [launcher](../../harness/worlds/tab.py) serves a fixed set of files
on loopback. The [runtime loader](runtime.js) loads CPython via Pyodide in WebAssembly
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
The [Assemblium trial](../../bench/results/DISPOSABLE-WEB.md) stopped at
Web Locks. A separate loader test also failed to run Python.
