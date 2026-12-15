# MS-DOS on a POSITRON drive

Start from the repository root on a Linux desktop. With the normal POSITRON
toolchain installed, build the gate and the single drive workload once.

```sh
./positron build gate dos-drive
./positron world dos
```

The PC boots Microsoft MS-DOS 4.00 to a writable `C:\>`. Type `VER` to check.
The first boot prepares a private hard disk. Later launches use the same disk.
Use **OFF** at the prompt to finish. Closing the window during a write can
lose data, just as cutting power can.

## Live experiment

Add `--live` to share a disposable session with a local operator. An
unknown command can acquire a new program while DOS is waiting. A first
worker can commit an opening and a second worker can continue from it.
The [live guide](LIVE.md) covers consent, manual control, model adapters,
per-revision checks and [the recorded trial](../../bench/results/DOS-IMPROVISATION.md).
The standard launcher leaves the extension out.

For a live repair, build `user-relay` as well and run
`./positron bench in-play`. The [in-play guide](EVOLVE.md) shows how
to change behavior inside a cooperating DOS program on a temporary disk.
You can bring your own controller with `--external`.

To try the same decision mechanism without a program-side interface,
run `./positron bench discover`. The [discovery guide](DISCOVERY.md)
explains the calibration moves, opt-in image observation and external
operator mode. Only the selected temporary demo games are enrolled.

For [online optimization](OPTIMIZE.md), append `--optimize` to the
ordinary launcher or either demonstration. The drive learns cache
placement and idle polling. Active declarative decisions can also learn
whether to retain code or reuse answers.

Use `./positron world dos --synthesize` to let the drive generate its own
indexing function on recurring conflicts. This alternative to the fixed
profile learner is described in the [synthesis guide](OPTIMIZE.md#synthesizing-a-new-implementation).

## Play your games

Supply a whole game folder or a ZIP containing its files. A standalone
`.EXE`, `.COM` or `.BAT` also works if it needs no other files. Use paths
relative to the repository root or absolute paths. For example, if your
download is called `race.zip`, run this in the Linux terminal.

```sh
./positron world dos "$HOME/Downloads/race.zip"
```

- **PC stopped** — this imports a copy and opens the PC. Type `PLAY`.
- **PC running** — the same command queues the import. You can also copy
  ZIPs or folders into `dos-drive/INBOX/` with a file
  manager. Finish copying before loading. Save and quit your current game.
  At the DOS prompt type `LOAD`. It flushes the disk and restarts the PC
  while POSITRON keeps running. Type `PLAY` after the reboot.
- **In PLAY** — use the arrow keys, Enter to run and Esc to leave. Both
  setup tools and games appear. For an installer, run setup first and
  choose the game's directory on C:. Type `LOAD` again to index newly
  installed programs under `C:\GAMES`.
- **At the prompt** — use `CD \GAMES`, `DIR`, `CD RACE` and `DIR` to
  inspect a folder and run a program directly. MS-DOS sees 8.3 names.
  The menu uses short aliases and lists up to 240 entries with simple,
  batch-safe names and paths. Unlisted programs can still run directly.
- **Quick check** — type `DRIFT` for an original 16-bit VGA flight game.
  Press Space and steer with the arrows or A and D. Fly through the gaps.
  Esc returns to DOS. The game records a new best score at the end of a run.

Only import programs you trust. A DOS program can change the whole virtual
disk, including the boot sector, system files and other games' saves.
Use `--drive run/other-pc` for an independent disk. The drive lock only
coordinates POSITRON launchers using the same directory.

## PC settings

| Setting | Default |
|---|---|
| Display | S3 SVGA, 960 × 720 window, aspect correction |
| Processor speed | DOSBox-X fixed 20,000 cycles/ms. Try `--cycles 3000` for timing-sensitive titles or `--cycles max` for heavier games. |
| Sound | Sound Blaster 16, port 220h, IRQ 7, DMA 1, high DMA 5, AdLib-compatible FM and PC speaker |
| Memory | 32 MiB total, HimemX for extended memory. No expanded memory manager is loaded. |
| Input | US keyboard and CuteMouse. Click to capture the mouse, then use the middle button to release it. |

`PCINFO` queries the XMS entry point and the DOS mouse driver. The older
`MEM` utility can show no free extended memory when the XMS driver manages
it. Some games need a later DOS, more conventional memory, EMS, CD-ROM
access, another keyboard layout or different timing. Disk sets, CD images
and Windows games are outside this launcher. There is no automatic
per-title configuration or live AI dependency.

## Files, backups and recovery

`dos-drive/C.IMG` is a 252 MiB sparse disk with a single FAT16 partition.
Back it up **after OFF**. To start over without losing the disk, select
a new directory with `--drive`. The default drive, cache and session
directories are ignored by Git. Keep custom private disks under `run/`.

The command copies its inputs. Each import gets a new directory under
`C:\GAMES`, even for a repeat import. To resume a saved game, just run
`./positron world dos` with no game arguments. The importer moves processed
INBOX items to `dos-drive/IMPORTED/`. It assembles a new menu and refreshes
its own programs under `C:\PTOOLS` on each boot. DOS settings in
`CONFIG.SYS` and `AUTOEXEC.BAT` are installed only on initial creation.

Import works on a temporary copy and publishes by rename. A bad archive or
full volume before publication leaves the previous image intact. Move the
offending item out of INBOX and retry. Inputs are limited to 20,000 entries
and 252 MiB uncompressed per bundle, and must fit on the remaining volume.
Links, absolute paths, parent traversal, DOS device names and duplicate
file names differing only in case are rejected. The terminal reports errors.
For PC startup problems, see `run/dos-*/pc.log`. Use `--workdir run/my-pc`
to choose a new log directory.

## What runs where

The [PC profile](pc.conf) configures DOSBox-X as the x86 CPU, BIOS,
keyboard, video and audio hardware. It boots the hard disk. A small
[MBR](mbr.asm) enters Microsoft's FAT boot sector with a hard disk BPB.
The system files, command processor and DOS utilities come from the
[community build](https://felsqualle.com/posts/2024/05/the-broken-source-code-for-ms-dos-4-has-been-restored/)
of [Microsoft and IBM's released source](https://github.com/microsoft/MS-DOS/tree/main/v4.0).
The [license](MS-DOS-LICENSE.txt) also goes on C: in `DOS\LICENSE.TXT`.

During play, a private Linux FUSE mount exports exactly one fixed-length
file to the emulator. Direct I/O routes its data through the
[drive provider](../../harness/worlds/dos/machine.py). Hart 1 runs
[the RV64 drive](../../workloads/dos-drive/src/main.rs) in supervisor mode.
Its 64 KiB code and stack cell begins at `0x80400000`. The 32 KiB shared
mailbox begins at `0x80600000`. A separate 8 MiB cache grant begins at
`0x81000000`.

The provider serializes requests. It posts a ticket and reads the result
only after the hart acknowledges that ticket. The cache holds 512 slots
of 16 KiB tagged by file, open generation and block. READ hits return
guest bytes. A miss requests a host block and FILL returns the requested
range through the same mailbox. WRITE checks protection and invalidates
the slot before the host writes the backing file. A lost acknowledgement
stops the provider. The host remains trusted and can access the backing
file independently.

`LOAD.COM` and `OFF.COM` [flush DOS buffers and write a signal](power.asm)
to sector 1, between the MBR and the partition at sector 63. The host
flushes the image, stops the PC and releases the FUSE mount. Only then
can the importer edit FAT. On LOAD the same hart services the next boot
under a new cache generation. The PC loses its RAM and running programs.

[The browser inspector](../../harness/dashboard/README.md) displays the
RISC-V machine, disk counters, inbox changes and reboot events. Successive
watchdog ticks with unchanged running masks are coalesced. The transcript
does not contain game data, keystrokes, PC instructions or video. Replaying
the trace cannot reconstruct a game. See the [recorded check](../../bench/results/DOS-v0.md).

## Dependencies and checks

Use a Linux host with a working desktop, QEMU RISC-V, DOSBox-X, NASM,
FUSE 3 (`/dev/fuse` and `fusermount3`) and mtools. The first launch
verifies SHA-256 digests and caches the boot medium and the
[HimemX](https://www.ibiblio.org/pub/micro/pc-stuff/freedos/files/repositories/1.3/base/himemx.zip)
and [CuteMouse](https://www.ibiblio.org/pub/micro/pc-stuff/freedos/files/repositories/1.3/base/ctmouse.zip)
driver packages under `build/cache/dos/`. On Linux x86-64 with
`dpkg-deb`, missing mtools can be extracted locally from a pinned Ubuntu
package. [Media provisioning](../../harness/worlds/dos/media.py) lists all
URLs and digests. No system-wide installation is performed.

After the first launch, run `python3 -m unittest -v tests.test_dos`.
The full PC test needs Xvfb, xauth and GNU timeout. It starts a private
display, boots a temporary image twice, runs a batch file and checks the
DOS version, XMS, mouse, write grants and exit. Tests skip missing
dependencies and use only cached media.
