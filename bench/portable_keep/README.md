# One confirmed revision in the portable scratchpad

[v0.13.16-vm](../results/WORKSPACE.md#returning-to-the-selected-folder)
runs the [desktop](../../worlds/portable/desktop.c) in a disposable UEFI
guest. An opt-in Linux service can keep one revision outside the VM.
Closing QEMU discards all later edits. The boot kit remains unchanged.

## Try a note

Choose a new or empty directory dedicated to this run. On Linux with
QEMU, OVMF and the [portable build tools](../../worlds/portable/README.md#try-it),
the following gives the VM one place to publish a note. A temporary
directory is convenient for a test. Keep its name to find the saved file.

```sh
folder=$(mktemp -d)
./positron world portable --keep-in "$folder"
cat "$folder/positron-00000001.txt"
```

1. Press **Esc** to open the scratchpad. Type `violet`.
2. Press **F2** to select the folder shown in the launching terminal.
   F2 again cancels that selection. **F3** confirms the current text.
3. Wait for **Current revision verified**, then add `sky`. The preview
   shows the confirmed text separately from the live draft `violetsky`.
4. Close the window. The last command prints `violet`.

Use `--accel kvm` for hardware acceleration or `--console` for the firmware
text console. In a terminal use Ctrl-C to exit. If the folder moves,
restore the original at its old path and press **F5**. An occupied folder
at startup is refused. Choose a fresh empty folder for another run.
This version handles a single revision, up to 4,096 ASCII bytes.

Once the VM is open, a directory listing error withdraws the offer
and leaves the preview socket open. Press **F5** to check again when
the directory is available. The serial preview cannot resend an
uncertain write. The [separate radio trial](../keep_radio/README.md#what-crosses-the-link)
can restart an interrupted frame when its original service can rule
out a publication attempt.

## Require a storage read

For an experimental second check, add `--require-storage-read`.
Use the [RV64 build tools](../readback/README.md#run-it) and a new
folder on a Linux disk filesystem. The following keeps the folder
under your home directory because `/tmp` can live in RAM.

```sh
./positron build gate reflex-lab
folder=$(mktemp -d "$HOME/positron-note.XXXXXXXX")
./positron world portable --keep-in "$folder" --require-storage-read
cat "$folder/positron-00000001.txt"
```

Follow the same steps with `violet` and `violetsky`. The optional
worker runs in a second QEMU guest. It gets the length and observations,
never the text. The Linux service asks for direct I/O on the numbered
file. The worker checks whether the entire revision came back and Linux
charged the reading thread for the requested span. The editor still
compares every byte. There are no calibration writes in this mode.

**Result unknown** means the file may exist even though the read check
failed. Keep the VM open to preserve later edits. **F5** asks for a new
check of the same revision. It cannot repeat the write. If the RV64
guest exits or stops answering, the next check starts a fresh guest.
The editor and the original Linux service must still be running.
A RAM filesystem may return the correct text and still leave this
request unresolved.
This experiment cannot certify survival of power loss. The ordinary
`--keep-in` preview only requires matching bytes from the bound store.
The [interruption trial](../results/READBACK.md#when-the-reader-disappears)
shows the draft during an outage and after a replacement guest checks
the earlier revision. The [interactive example](../readback/README.md#try-a-pause-in-the-editor)
lets you try a pause with a guest that remains alive.

## Reproduce

Use Linux with KVM, QEMU x86, OVMF and the [portable build tools](../../worlds/portable/README.md#try-it).
The output directory must be new. Each run starts its own QEMU processes
and removes the disposable filesystems on exit. No downloads, pairing,
administrator approval or USB media are needed with these tools installed.

```sh
python3 -m unittest tests.test_portable_keep
out=$(mktemp -d)
python3 -m bench.portable_keep "$out/run"
```

The default runs ten guests, up to four at once. Use `--smoke` for a
short development check. Its record has `smoke: true` and cannot count
as a one-minute run. The regular [boot kit](../../worlds/portable/README.md)
and [input lab](../input_lab/README.md) do not contain this feature.

## What runs where

* **Workspace.** [keep.c](../../worlds/portable/keep.c) owns one request.
  In the scratchpad, F2 selects the offered empty store or cancels that
  selection. F3 confirms the currently visible draft, up to 4,096 bytes.
  It freezes the bytes and requests a new observation. Editing can continue.
  A short preview shows up to 24 printable characters. Verification compares
  every byte. A changed head before dispatch stops the request.
* **Worker.** The local rule uses only whether an operation is available
  and whether a write could have happened. It proposes wait, write or check.
  The workspace checks the worker generation, observation, destination and
  state before acting. F4 starts a fresh generation of the same rule. The
  second replacement delivers the outgoing worker's check proposal after
  replacement, before the new worker proposes a check on identical evidence.
  This tests invalidation. Both run in one address space.
* **VM adapter.** [session.c](session.c) shares the released application's
  input and drawing helpers as one translation unit. It adds the function
  keys, progress and a bounded poll of [a dedicated QEMU UART](peer.c).
  The build counts each included C source once. No optional driver is
  packaged. COM4 at 0x2e8 is a test fixture. Do not load this image on
  hardware.
* **Host.** [The service](service.py) reads the request from the link.
  The [interactive launcher](preview.py) attaches an already connected
  socket pair. The guest learns no host path. All file operations use an
  open directory descriptor. A fresh service creates a new attachment ID.
  Losing the service itself ends the attachment.
* **Measurement.** [Eight scripted cases](__main__.py) inject precise
  failures. Their [instrumented folder](../operator/note_folder.py) probes
  availability with temporary files. The write count refers to numbered
  revisions. The [other two cases](binding.py) reconnect three times. They use the interactive service,
  which checks for an empty folder without creating a test file. The host
  swaps directories at the same path, supplies a second service and injects
  an identical reply from the wrong attachment.

## Trial protocol

One ordered stream carries a tag, slot and revision (one byte each),
a 16-bit payload size, a 16-bit read number, a 64-bit public attachment ID
and up to 4,096 payload bytes. Multibyte integers are little-endian.
F2 binds the offered ID. Further offers for slot 1 must match it. The
ID distinguishes attachments on this trusted VM connection. It provides
no peer authentication. Version 1 omitted this field. Reproduce that
[earlier measurement](../results/WORKSPACE.md#the-portable-scratchpad-keeps-one-revision)
at commit `b85204d7`.

| Direction | Tag | Meaning |
| --- | --- | --- |
| VM to host | H | Ask for the initial offer without selecting a destination. |
| Host to VM | X | Selected folder unavailable or changed. Restore the original. |
| Host to VM | O | Offer with current head. Store 0 withdraws the service. |
| VM to host | Q | Ask for fresh availability after confirmation or F5. |
| VM to host | W | Publish the confirmed bytes once as revision 1. |
| Host to VM | A | Receipt. Start checking sooner. |
| VM to host | R | Read revision 1 with a new read number. |
| Host to VM | D or N | Return bytes or report unavailable for that read. |

A write can take effect from the moment the owner accepts it. With no
receipt the adapter asks for readback after 300 polling ticks. A replacement
can start that check sooner. A missing read reply becomes unknown after
another 300 ticks. An explicit failure does so immediately. A new offer
can then trigger another read. A reply must match the attachment, slot, revision and
current read. A mismatch in the returned bytes ends in conflict.
There is no second write, including after an empty offer. The experiment
cuts the socket only between frames. Partial frames, power loss, sustained
traffic and attachment identity across real links need separate tests.
