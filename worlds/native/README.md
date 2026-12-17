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
`python positron world native --terminal`. The RV64 option requires Linux.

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

The [operator](../../harness/workspace.py) receives objects with four
operations. A probe returns the latest revision, a size limit, remaining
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
exact revision. The pending record is in RAM. A crash requires inspecting
the destination before resuming. Verification covers the observed bytes
at that instant. External modification, power loss, a failed guest and
concurrent independent writers are outside the guarantee.

The folder and guest are explicitly offered by the user. This convention
does not restrict Linux permissions. No access to the Predator is needed.
The [browser workspace](../tab/README.md) runs the same operator with
two browser storage providers. See the [measured runs](../../bench/results/WORKSPACE.md).
