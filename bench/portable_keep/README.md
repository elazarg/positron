# One confirmed revision in the portable scratchpad

[See the screens and measurements](../results/WORKSPACE.md#the-portable-scratchpad-keeps-one-revision).
The trial runs the [desktop](../../worlds/portable/desktop.c) in a disposable
UEFI guest. A separate process reopens the selected copy after publication. The
Linux folder is under the temporary VM directory. The guest has no path
to it except the revision service.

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

The default runs eight guests, up to four at once. Use `--smoke` for a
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
* **Host.** [The runner](__main__.py) uses the existing [instrumented Linux
  folder](../operator/note_folder.py). A successful offer requires a settled
  head, space and the ability to reopen. Its probe creates and removes a test
  file. The write count refers to numbered revisions. The folder publishes
  without overwriting an existing revision and syncs the directory. The
  runner records folder calls separately from the requests on the link.

## Trial protocol

One ordered stream carries a tag, store number, revision number (one byte
each), little-endian 16-bit payload size and 16-bit read number, then at most
4,096 bytes. Store 1 is the one attachment for this boot. No paths cross
the link. This assumes a trusted peer, an intact frame stream and no reuse
of the store number for a different attachment.

| Direction | Tag | Meaning |
| --- | --- | --- |
| Host to VM | O | Offer with current head. Store 0 withdraws the service. |
| VM to host | Q | Ask for fresh availability after confirmation. |
| VM to host | W | Publish the confirmed bytes once as revision 1. |
| Host to VM | A | Receipt. Start checking sooner. |
| VM to host | R | Read revision 1 with a new read number. |
| Host to VM | D or N | Return bytes or report unavailable for that read. |

A write can take effect from the moment the owner accepts it. With no
receipt the adapter asks for readback after 300 polling ticks. A replacement
can start that check sooner. A missing read reply becomes unknown after
another 300 ticks. An explicit failure does so immediately. A new offer
can then trigger another read. A reply must match the store, revision and
current read. A mismatch in the returned bytes ends in conflict.
There is no second write, including after an empty offer. The experiment
cuts the socket only between frames. Partial frames, power loss, sustained
traffic and attachment identity across real links need separate tests.
