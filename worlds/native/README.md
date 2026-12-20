# A workspace inside a process

Run `./positron world native` in a Linux terminal. A window opens when
Tk and a display work. Use `--gui` to require the window or `--terminal`
to type commands. There is no build step for the editor or Linux storage.
The process runs the operator in CPython. Linux provides execution, memory,
the display or terminal and any folder you offer.

![Workspace showing a revision opened from the RV64 guest](workspace.png)

The [monitor](../../harness/monitor/README.md) shows the last verified
copy of the current draft under **Now**. **Next save** can name a
different destination. An uncertain save changes **Next** to **Check save**.

## Windows

This builds the Python note editor. For the Rust operator and gate use
[the hosted build](../../hosted/README.md).

From the project root in PowerShell, use 64-bit Python with Tk. To run
directly from source, enter `python positron world native --gui`.
To build a standalone window that includes Python and Tk, run

```powershell
python -m venv build/winenv
build/winenv/Scripts/python.exe -m pip install pyinstaller==6.22.3
build/winenv/Scripts/python.exe -m PyInstaller --noconfirm --onefile --windowed --name Positron-editor `
  --distpath build --workpath build/pyinstaller --specpath build --paths . tools/positron_windows.pyw
.\build\Positron-editor.exe
```

Double-click the resulting executable or pass `--folder "my notes"`.
Use **Attach** to choose a dedicated local folder, type a note and press
Ctrl+S. Wait for **Verified**. Reopen the app, attach the same folder
and choose **Open latest**. For terminal commands use
`python positron world native --terminal`. The `--vm` storage option
requires Linux. To try a separate count service, run `cargo xtask build`
and place `Positron.exe` beside `Positron-editor.exe` in `build`. Launch
`.\build\Positron-editor.exe --compute hosted`, type a note and press
**Count text**. Select **Local** to release that process. This new
combination still needs a Windows run.

The [Windows adapter](../../harness/worlds/native/windows.py) checks
the folder identity before use. It flushes a temporary file in that folder
and renames it without replacing an existing revision. A moved or replaced
folder can require reattachment. Use a trusted folder. These path checks
cannot prevent another process changing the path during an operation.

On Windows 11 x64 with Python 3.13.6 the packaged window launched from
outside the checkout. The source editor saved and reopened multilingual
text. Run `python -m unittest tests.test_native_world tests.test_monitor`
to check the operator, including a separate process reopening a note,
revision collisions and folder replacement. Other Windows versions,
network drives and the optional guest were untested on this host.

## Try a handoff

1. Start a note. Its first line is the heading. With no storage attached,
   closing the process loses the draft.
2. Attach a dedicated folder. Check **Next save**, then press Ctrl+S.
   **Verified** means the operator read the same bytes back. The files
   are ordinary UTF-8 text named `positron-00000001.txt` and so on.
   **Open latest** reads a saved version. Attachment alone preserves
   your current draft.
3. Optionally run `./positron build` first and install QEMU as in the
   [build guide](../../README.md#running). Attach an RV64 guest with a
   new image name. Keep typing during boot. An image holds one note's
   history. Use a separate image for each note. Existing images are
   never formatted. The VM stops when detached or when the window closes.
4. The newest attached provider that fits is first in line. A new guest
   image has 256 slots, each holding at most 1,024 bytes. Paste a longer
   note and check the destination again. With the folder still attached,
   the same Save button now writes to Linux. With just the VM, the draft
   stays in memory. Revisions are local to each provider. There is no
   automatic copying of old versions or merging.

To keep one note across launches, use `./positron world native --folder
run/my-notes` and **Open latest** when you return. The status names the
last verified copy. A later edit needs another save. Ctrl+Z undoes text
edits. The text field remains editable during storage operations.

## Ask Ganglion

Try the [hosted operator](../../bench/operator/AUTONOMY.md#the-hosted-worker-interface)
on Linux with Tk and a disposable folder.

```sh
./positron world native --gui --folder "$(mktemp -d)"
```

1. Type a draft and choose **Count text**. Open **Ganglion** in the
   title bar or press Ctrl+Shift+S.
2. Leave **No selection** and choose **Suggest**. The draft and its
   counts are both visible. The rule asks which one you mean. Select
   **Draft** and ask again. The built-in rule uses the selection and
   cannot interpret the words in the field.
3. Choose **Keep draft** or **Keep counts** to confirm the item yourself.
   The counts report is computed locally for this snapshot. The task
   uses only the attached folder. You can close the panel and keep
   typing. A later change needs its own save.
4. Reopen the panel. **Use separate process** and **Use local rule**
   switch how the next decision runs. **Check current draft** asks
   whether the latest draft can be read back now. Saving its counts
   or a prior revision cannot settle that question.

In a source checkout each separate turn runs the same rule in a fresh
Python process. Linux `--gui --adviser PATH` replaces that option with
**Use adviser**. Choose only a trusted executable. It receives your
request and workspace metadata and runs with your host permissions.
No sign-in or network service is configured by default.

Only a queued draft with [Linux recovery](#keep-across-process-restarts-on-linux)
can cross a process restart here. Conversation, queued counts and later
edits remain in memory. The [repeatable trial](../../bench/results/WORKSPACE.md#one-question-through-a-change-of-worker)
withdraws the selected folder and loses a reply.

## Keep when ready

In the window, attach a folder or guest and select **Keep when ready**
on its row. This captures the current text for that specific attachment.
If the store is ready, the copy starts immediately. Otherwise **Next**
shows why it is waiting. The editor checks again after one second,
doubling the interval up to 15 seconds. **Check queued copy** checks
sooner. You can keep typing. Later edits need a separate save.

One request can wait in memory. **Cancel copy** drops an unstarted
request. After a write with an unknown outcome, **Stop checks** leaves
the original revision under **Check save**. Read it back before saving
again. A conflicting or missing revision ends the request without success.
By default, closing the process loses the outstanding request. Detaching and replacing
a store is different from recovering access to the same attachment.
For a queued copy, the folder or guest image must still be reachable by
its original path. If the path changes while the store is attached,
restore the original binding or cancel the unstarted request.

The [repeatable Linux exercise](../../bench/results/WORKSPACE.md#one-request-through-a-disconnect)
uses a temporary folder. It simulates an outage and a lost reply. The
Windows window and real device removal remain untested for this action.
The terminal can also queue a folder copy with `keep`. The
[browser action](../tab/README.md#keep-when-ready) also distinguishes
a tab's lifetime from a browser profile's lifetime.

### Keep across process restarts on Linux

Opt in with a recovery file outside the revision folder. Keep using the
same two paths after a restart. This example uses a private local directory
for the recovery file.

```sh
./positron world native --gui --folder "$HOME/Notes" \
  --recovery "$HOME/.local/state/positron/notes.sqlite"
```

In **Resources**, select **Keep across restarts** on the pinned Linux
folder. This records just the selected text and one request. If you type
more, the later edits stay in RAM. Closing the window keeps the request.
On restart the window opens the selected text and resumes checking.
**Save revision** and Ctrl+S still use the immediate operation when no
request is pending. The RV64 image remains a separate attachment.

An immediate save with a lost reply stays pending in memory while
the folder is offline, even if a different folder takes its place.
Restore the original and use **Check save** before closing. An observed
empty folder can settle a missing revision once the provider says every
earlier operation has finished. A failed observation cannot.
The window also retries active queued checks after a temporary error,
backing off from one second to at most fifteen seconds between checks.

The built-in folder publishes synchronously. An adapter that queues work
must report `Offer.settled=False` until its observation covers all earlier
publications on that attachment. **Copy may still finish** means to wait.
**Draft verified** means that the exact bytes were read at the named
revision. Another writer can publish identical bytes. **Check current
draft** answers separately for the latest edits. Run
`python3 -m bench.operator.copy_handoff` on Linux to repeat the
[delayed cases](../../bench/results/WORKSPACE.md#whose-copy-did-i-see).
Run `python3 -m unittest tests.test_keep_restart` to exercise both cases.

* The recovery file is a local SQLite database. Its owner can read the
  selected text in plain form. One process owns the file at a time.
  Use a new file or an existing owner-only POSITRON recovery database.
  Clearing a request removes the row. It provides no secure erasure.
* Opening this mode creates a 16-byte `.positron-folder-id` marker in
  the folder. Recovery checks the marker, directory inode and filesystem
  ID. In [Linux guest reboots](../../bench/results/WORKSPACE.md#recovering-after-a-linux-guest-reboot)
  the same ext4 volume could return under a different device number.
  Older requests and filesystems without a usable ID require the original
  device number. If the editor is waiting for the folder, restore the
  original. A complete disk clone can have the same identifiers.
* **Cancel copy** drops the request before dispatch. **Stop checks** after
  dispatch leaves a pending revision. Use **Check save** to read it.
  Only a matching readback counts as success. If the revision is missing
  or different, review the text, then choose another copy or **Forget
  recovery**. Forgetting leaves the draft and folder files alone.

The terminal accepts `keep`, `check`, `cancel` and `dismiss`. It checks a
recovered request once on launch. Use `check` for another observation
after the folder returns. Without `--recovery`, a queued copy lives only
in the current process. A pipe ending with an unsaved draft still exits
unsuccessfully.

```sh
./positron world native --terminal --folder "$HOME/Notes" \
  --recovery "$HOME/.local/state/positron/notes.sqlite" <<'END'
set Field notes
keep
END
```

The [process interruption trial](../../bench/results/WORKSPACE.md#recovering-one-linux-request)
covers a Linux process ending abruptly. Power loss, changes to mount
identity, reboot and recovery of later edits remain outside the test.

## Keep counts in folder

Attach a folder and select **Keep counts in folder**. This takes a
snapshot and prepares a plain text report with its character and line
counts. The selected counter can receive the snapshot even when the
folder is offline. The editor can use local counting if that service
is unavailable. Switching providers or typing more text leaves the
request attached to the original input and folder.

The editor checks automatically. **Check report** checks sooner.
**Cancel report** drops an unstarted copy. After a write, **Stop
checks** leaves the attempted revision available for a manual check.
The request lives in memory even when `--recovery` is enabled. Only
**Keep across restarts** records a draft for recovery.

The report can become the latest numbered revision. It leaves the
draft's saved status alone. Once the store has two revisions, choose
**Earlier…** and enter a revision number to reopen older text.
**Open latest** opens the newest note or report as editable text.
The terminal can do the same work. Try this with a fresh folder.

```sh
notes=$(mktemp -d)
./positron world native --folder "$notes" --command 'set Field notes' \
  --command save --command keep-counts --command 'open folder 1' --command show
```

See the [window trial](../../bench/results/WORKSPACE.md#keeping-counts-in-the-editors)
for a folder moving away and a reply lost after publication.

## Count text

To try the [combination of counting and storage](../../bench/results/WORKSPACE.md#keeping-a-derived-result)
from the repository root on Linux, run `python3 -m bench.compose_workspace`.
It starts a separate counter and uses temporary folders for synthetic
reports. **Count text** alone displays a result without creating a file.

Use the menu beside **Count text** to choose a provider. Press the
button to send one snapshot. The result names the provider that counted
it. You can keep typing. A new edit clears the count and the window
discards a late result for different text. The word and byte totals in
the footer always run locally. Selecting a counter leaves **Next save**
and the last verified revision alone.

| Choice | How to make it available | Where the count runs |
| --- | --- | --- |
| Local | Default, no build | In the workspace |
| Service | Start with `--service PATH` | A trusted executable of your choice |
| Hosted | `cargo xtask build` | An RV64I program on the [hosted gate](../../hosted/README.md#text-statistics) |
| RV64 | `cargo xtask check` with QEMU installed | The same program on a fresh freestanding gate in QEMU |

Try this in Linux without building anything. The [example](counter.py)
has its own implementation and a 4,096-byte limit. The window also
accepts `--service worlds/native/counter.py`.

```sh
./positron world native --terminal <<'END'
set Olive tree 🌿
append Second line
stats
compute service worlds/native/counter.py
stats
compute local
quit!
END
```

After `cargo xtask check`, run `./positron world native --compute hosted`
or enter `compute hosted` and then `compute rv64` during a terminal
session. Use `stats` after each switch. `status` previews the route and
limit. The two gate providers accept 65,536 bytes. A longer draft stays
local for that request. A smaller one can use the same service again.
The RV64 count service runs its own VM independently of any record disk.

Each selection starts a process and checks two public samples before
replacing the previous service. Only an explicit count sends draft
bytes. A bad reply ends that session and reports an error. The next
count runs locally. The workspace checks each answer locally, so this
demonstrates substitution and correctness. It offers no speed advantage.

Use a trusted executable and host. A service runs with ordinary user
permissions. The protocol gives it the selected bytes and no storage
handle. The service can retain the text, and previous bytes can remain
in the guest's RAM until that process ends. The RV64 operator also
transports the data over a local QEMU socket.

### Implement a provider

The [native adapter](../../harness/worlds/native/service.py) starts
`--service PATH` directly, with no arguments. Use binary standard input
and output. Reserve stdout for the protocol and flush after each line.
One session handles successive requests, one at a time.

1. Send an ASCII line such as `text-stats/1 4096 Python example` followed
   by LF. The positive decimal maximum is in bytes, from 5 through
   4,294,967,295. Follow it with a space and 1–80 printable ASCII
   characters describing the service.
2. Read two little-endian unsigned 32-bit integers, the sequence number
   starting at 1 and the byte length, followed by exactly that many
   UTF-8 bytes. The first two requests contain the empty string and
   `A\n€` with a literal line feed. Sequence numbers increase by one.
3. Send four decimal integers separated by single spaces and terminated
   by LF. Echo the sequence and byte length, then give the Unicode
   scalar count and line count. Count each LF and one more line if the
   last byte exists and differs from LF. Count CR, NUL and combining
   marks as characters. The second probe's reply is `2 5 3 2`.
4. Exit cleanly on EOF between requests. End the session on a malformed
   request. The client allows 15 seconds for the greeting and for each
   exchange. It rejects mismatched tags, lengths and counts.

Run `python3 -m unittest tests.test_text_stats`. See the
[recording and controls](../../bench/results/WORKSPACE.md#switching-count-providers)
for the live editor and both gates.

## Terminal

Run these commands from the project root. Relative paths use the caller's
directory. The first session has no guest. The second opens a saved note.

```sh
./positron world native --terminal <<'END'
set Field notes
append One note, two machines
attach folder run/my-notes
status
save
END
./positron world native --folder run/my-notes --command 'open folder' --command show
```

Enter `help` for commands. Try `attach vm run/notebook.img`, `probe`,
`save`, `detach vm` and `open folder 1`. A pipe ending with unverified
changes exits unsuccessfully. Prefer standard input for private drafts.

## What is shared

The [operator](../../harness/workspace.py) receives storage objects with
four operations. A probe returns the latest revision, a size limit, remaining
slots and evidence of service. A read returns the bytes of a revision.
A put publishes a new numbered revision without replacing an earlier one.
Closing releases the resource. The editor passes an immutable copy to
Save and owns its current text, cursor, selection and undo history.

The [Linux adapter](../../harness/worlds/native/linux.py) holds an open
directory descriptor and probes with a temporary file. It syncs a complete
new file and links it under a fresh name. The [VM adapter](../../harness/worlds/native/guest.py)
uses the [records world](../records/README.md), checks the store and boot
identities, requires flush support and checks receipts. The workspace
never edits the VM's records through the host disk image.

A failed probe before a write can change the plan. The window asks the user
to review a changed destination before saving again. A failed confirmation
after a write blocks other saves. Use **Check save** or `check` to read that
exact revision. Immediate Save keeps its pending record in RAM. A crash
during that operation requires inspecting the destination before resuming. Verification covers the observed bytes
at that instant. External modification, power loss, a failed guest and
concurrent independent writers are outside the guarantee.

The folder and guest are explicitly offered by the user. This convention
does not restrict Linux permissions. No access to the Predator is needed.
The [browser workspace](../tab/README.md) runs the same operator with
two browser storage providers. See the [measured runs](../../bench/results/WORKSPACE.md).
