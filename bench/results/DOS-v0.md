# MS-DOS 4.00 boot, game save and import

One Linux desktop trial ran DOSBox-X 2026.01.02 on a private Xvfb
display and a QEMU RISC-V machine through the gate. The PC booted a new
image, played DRIFT, installed a batch file supplied during play, rebooted,
ran that file and returned to the game. The same drive owner stayed on
hart 1. Neither an AI nor a game-specific compatibility rule was involved.

[Open the recording](http://127.0.0.1:8787/#bench%2Fresults%2Fdos-v0)
after starting `./positron dashboard`. The [transcript](dos-v0/transcript.jsonl)
records the RISC-V side. Its revision field identifies the checkout before
the changes under test were committed. [Guest results](dos-v0/guest.json)
contain three small files extracted from the disposable image after OFF.
No private game files or PC images are included.

| Record | Observation |
|---|---|
| 15 | First boot begins with one item in PLAY. |
| 30 | A second terminal has queued a program. The PC has written 3,584 bytes. |
| 33–35 | LOAD has signalled the host. The next boot has two items. |
| 46–47 | Two disk opens, 345,600 bytes read, 9,728 bytes granted and written, 618 cache hits, 43 misses and zero denied writes. |
| 48–50 | The operator parks hart 1 and closes the rig. |

The byte counts include filesystem metadata and command markers. They
measure traffic at the drive boundary. The guest reported MS-DOS 4.00,
31,680 KiB free through XMS and an installed mouse driver. DRIFT showed
a best score of 1 after reboot and its two-byte file held `01 00`.
Audio used a dummy driver. The trial establishes neither audible output
nor compatibility with any particular third-party game.

## Repeat

1. Follow the [DOS guide](../../worlds/dos/README.md). Launch a fresh PC
   with `./positron world dos --drive run/pc-disk`.
2. Type `PLAY`, press Enter, then Space. Stay centered for the first
   gate, steer off course until the run ends and press Esc.
3. In another terminal prepare a small test program and queue it.

   ```sh
   printf '%s\r\n' '@echo off' 'VER > PROOF.TXT' 'PCINFO >> PROOF.TXT' 'ECHO Hello from the imported game' > run/CHECK.BAT
   ./positron world dos --drive run/pc-disk run/CHECK.BAT
   ```

4. Type `LOAD`, wait for the prompt and run `PLAY`. Choose CHECK.BAT.
   Type `TYPE C:\GAMES\CHECK\PROOF.TXT` to inspect its output. Launch
   `DRIFT` to verify the earlier score, then press Esc and type `OFF`.
5. Compare events in the new session. Counts vary with disk layout and
   activity. The transcript cannot replay x86 execution or restore C:.
   Run `python3 -m unittest -v tests.test_dos` for a separate automated
   boot, restart, grant and cache check.
