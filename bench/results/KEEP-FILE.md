# A power cut can bring a signed trial back

**30 December 2026 · QEMU x86-64.** In the same boot, the selector read
back an empty A record and the editor read back `sunrise` at cursor 3.
After a simulated loss of power, **both observations could be wrong
about the next boot**. The result depended on the USB cache policy.

| USB model | Data after the cut | What ran on the next boot |
| --- | --- | --- |
| Volatile until flush | Original empty notebook and signed trial A | A ran again. It opened an empty scratchpad and wrote no notebook data. |
| Write through | `sun` confirmed, `sunrise` at cursor 3 and empty A | Confirmed B started. A fresh signed trial recovered the draft. |

[Reproduce the runs](../keep_file/README.md#run-the-comparison) ·
[Measurements](keep-file/ebc21767/trial.json) ·
[Before the cut](keep-file/ebc21767/saved.png) ·
[After recovery](keep-file/ebc21767/recovered.png)

## What changed on the stick

The two cache modes started with byte-identical USB images. The selector
cleared the 512-byte record for A. The editor filled three 8,704-byte
records in `POSNOTE.BIN`. OVMF also wrote the root directory sector
seven times. The 15 writes totalled 30,208 bytes including repeated
sectors. The harness allowed only the respective FAT date fields and
checked every other byte against the expected disk. No other file or
boot payload changed during editing.

In writeback mode the backend saw **zero flushes** before the cut.
Discarding its cache restored every byte of the initial USB. In the
write-through control the backend saw 15 flushes and lost zero bytes.
The [UEFI file interface](https://uefi.org/specs/UEFI/2.10/13_Protocols_Media_Access.html#efi-file-protocol-flush)
provides a flush call. One relevant implementation,
[EDK2 UsbMassFlushBlocks](https://github.com/tianocore/edk2/blob/master/MdeModulePkg/Bus/Usb/UsbMassStorageDxe/UsbMassImpl.c#L319-L340),
assumes no device write cache and immediately returns success.
The traces measure what reached this virtual disk. They cannot identify
a physical firmware build or the SanDisk's cache policy.

## After a cold boot

Each new VM received the surviving USB and fresh OVMF variables.
On replay there was no new signature, controller request or automatic
save. On the write-through path the simulated dashboard signed and
staged a new trial with its controller, then restarted once. The
editor verified the earlier `sun`. Inserting a space at the restored
cursor produced `sun rise`. Saving before selection and after cancelling
selection produced zero writes. Selecting again and requesting a checkpoint
produced generation 3 at cursor 4. The [offline test](../../tests/test_keep_file.py)
reconstructs all 128 KiB from the input and boot labels.

Eight additional VMs per accelerator tried a missing file, wrong length,
different notebook ID, different selector binding, bad end marker, changed
reserved byte, missing revision and torn second checkpoint. The last two
opened `sunrise` and `sun` respectively. Each editor accepted more text
and a local count, wrote zero bytes and returned to B at sequence 2.
The writable internal disk was unchanged in every run. Firmware read it
during boot. Its counters showed zero reads during editing and zero
write or discard attempts throughout.

The study ran on `ebc21767` with the new sources present, using QEMU
10.2.1 and both KVM and TCG. Each accelerator ran two cuts, two cold
boots and eight refusal cases. One cold boot also included a guest reset.
The EFI image measured 33,792 bytes and 1,860 counted lines. The
[record](keep-file/ebc21767/trial.json) includes source and firmware
digests. Each I/O tuple gives operation, sector and sector count.
Only writes and flushes are listed. These cuts followed a successful
readback. They do not test every interruption point, real flash,
a corrupt FAT chain or multiple writers.
