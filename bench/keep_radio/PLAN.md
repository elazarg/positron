# One confirmation across a radio outage

The [serial preview](../portable_keep/README.md) assumes that both sides
can finish a frame. On Bluetooth either side may see only a prefix.
Where can the workspace safely resume?

## Test before taking this to either laptop

Boot a separate one-use signed trial with disposable pairing and an
emulated USB Bluetooth controller. Use the existing development selector
and its confirmed fallback. Exercise the ordinary scratchpad editor and
the existing [owner](../../worlds/portable/keep.c). Keep the radio
application specific to this image. Only local keys can select a folder,
confirm text, change the worker or leave the session. Use synthetic
ASCII throughout. The link has authentication and no confidentiality.

1. Drop the link during an incomplete query. Check that typing still
   changes the visible draft and that reconnecting starts from a whole
   request. No text can pass before local confirmation.
2. Select an empty Linux folder, confirm `sun`, then change the attachment.
   A replacement at the same name must receive no revision. Restore the
   selected attachment and recheck it.
3. Lose the reply after publication. Keep editing to `sunrise` during at
   least a minute without the central. Never issue another write if
   the service could have called `put`. A possibly lost publication
   requires a fresh check, even if no file reached Linux.
4. Cut a read reply in the middle. Retire the RV64 worker. On reconnect
   use the [read simulator](../readback/README.md) to rehearse and check
   a new operation. The editor must compare the complete fresh answer
   against its own snapshot. Check for **Earlier revision verified**
   and **Current edits in RAM** on screen and reopen the only copy of
   `sun` from another process.
5. Check stale replies, absent data, conflicting bytes, maximum lengths
   and interruption boundaries separately. A receipt alone can never
   verify a revision.

Measure KVM and TCG. Check the consumed trial, fallback, boot selection,
internal drive counters and image, along with the folder operations,
RV64 observations and visible text. Use temporary disk images, keys
and folders. No personal session data belongs in a recording.

The [paired session](../results/KEEP-RADIO.md#predator-to-thinkpad)
tested step 3 with a real keyboard and radios. A separate process
checked the file and the owner checked the visible draft. The study
still depends on a live editor and service.

## Follow-up after the first two cut sweeps

The first implementation spent the write while preparing its header.
Moving that decision to the first page removed four unresolved cuts
on a three-byte note. The 4,096-byte run then exposed a second loss.
If the link closes between two pages, both ends can still hold the
same prefix of a single write.

Predict the remaining failures from the frame sizes. A 15-byte header
plus 4,096 bytes needs 46 pages of at most 90 bytes. At each of the
45 interior boundaries, the same live attachment should be able to
request the next page. Losing any one page after handoff should still
leave the result open. Reject a missing or damaged prefix, a new
attachment, and any attempt to repeat a page. Never carry a partial
read answer across connections.

Check both sides of every exchange against [these predictions](score.py).
Then interrupt a 96-byte note between pages in the signed guest.
Keep editing, change workers and reconnect. Expect a single copy of
the original 96 bytes and the longer note on screen.

## Recover when the live service can rule out publication

The agreed-prefix trial stranded the draft when the two sides disagreed
about the cursor. The service knew whether it had called `put`, but
used the same reply for an unstarted write and a failed read.

In `v0.13.20-link` let the same live attachment answer the numbered
read with that distinction. Recheck capacity before sending a new
frame. Only the confirmed bytes can move. Keep the previous refusal
to send a suffix across a gap. Expect recovery in all 26 short and 626
long single cuts, with two frame starts only for a lost page and at
most one `put` across both. Interrupt the new exchanges too.

Exercise an unavailable directory at offer, query and write inspection.
After any call to `put`, even one raising an exception without leaving
a file, subsequent checks can only read. Test controller recovery past
the old 12-retry limit after withholding a real receipt in the guest.
The physical session tested a confirmed disconnect. Long-term connection
behavior and a refused disconnect on the laptops remain open.

## What can F5 settle after a failed read?

After a lost receipt the editor knows less than the service. Repeat the
signed controller case with the first requested transfer replaced by
`EIO`. The RV64 worker should release no bytes. The editor should offer
**F5** with `sunrise` open and `sun` still confirmed. Press that key on the
guest keyboard and check that a new read, followed by a separate process,
finds `sun` after exactly one publication. The first read cannot teach
the worker a reusable method.

Run both accelerators with the receipt delivered and with it withheld
over a minute offline and 14 failed scans. On the connected run expect
one connection throughout. On the interrupted run expect a second
connection before the failed read. Neither run needs another connection
for F5. Compare the [earlier controls](../results/KEEP-RADIO.md) where
the first read succeeded. A real device returning a persistent error
can still leave the result unknown.
