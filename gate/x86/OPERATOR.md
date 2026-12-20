# Operate the x86 gate

The interactive image starts with the [same six checks](README.md) as
the self-test. A successful boot continues to **OPERATOR LINK**. The
gate accepts six original commands plus [Load and Run](#load-and-run)
on the updated image. There is no shell, raw binary upload, model or
persistent storage in this image.

| Experiment | Where the gate runs | How the other computer participates |
|---|---|---|
| USB boot | Directly on the ThinkPad's boot CPU after leaving UEFI | Calculate an eight-digit code offline and type it on the ThinkPad |
| LAN | Under QEMU on the ThinkPad's installed Linux | Send decisions to the relay over TCP and receive live observations |

Both use the same EFI executable. The [measurements](../../bench/results/X86-LINK.md)
cover virtual boots, host networking and physical USB file readback.
The [two-computer rehearsal](../../bench/results/X86-LINK.md#two-computer-rehearsal)
used a Windows operator on the same wireless network through Tailscale.
The [ThinkPad USB run](../../bench/results/X86-LINK.md#thinkpad-usb-run)
passed with the six original commands. The [updated loader](../../bench/results/X86-LIVE.md)
passed USB readback, virtual execution and [physical function replacement](../../bench/results/X86-LIVE.md#thinkpad-function-replacement).
Native Wi-Fi and a direct USB data path remain open.

**The prepared SanDisk starts the [generation 13 dashboard](touch/README.md).**
This guide covers the earlier numeric operator. Use the [rebuild instructions](#rebuild-the-kit)
and a spare drive for this experiment. The dashboard stick no longer
contains the numeric loader or Windows launcher.

## Windows companion

On a prepared Windows computer, open the POSITRON folder and double-click
`Start.cmd`. The launcher uses a per-user Python 3.10 through 3.14
installation. With a different layout, run `py -3 -I companion.py` in
the folder using Python 3.10 or later. See the [short guide](windows/START-HERE.txt).

| Choice | What to do |
|---|---|
| 1. Physical USB boot | At READY with NEXT 1 and VALUE ending in 2B, copy the eight hex digits labelled SESSION from the ThinkPad's OPERATOR LINK screen into the Windows prompt. Type the resulting codes on the ThinkPad, checking each result. The repeat should be rejected. |
| 2. Interactive relay | Start the hosted relay on Linux. Enter the address or accept the displayed default. Enter the temporary pairing code. |
| 3. Rehearsal | Use a fresh hosted relay. The controller tests a lost reply and stale action, then reaches 900 and parks the VM. It refuses a session that already advanced. |

To prepare another Windows kit on the Linux host use a new directory.

```sh
python3 -m tools.x86_kit build/operator-windows --windows --relay "$(tailscale ip -4)"
```

Omit `--relay` to leave the address blank. Copy the complete directory
to the operator computer. The optional `relay.txt` holds a private
deployment address. Keep that file and the deployment checksums local.
The kit contains no pairing secret. The HTML calculator works independently
of the launcher, Python and the network.

For a paired network run, leave Linux running and start the relay from
the repository. Both computers must be able to reach each other on the
selected network.

```sh
./positron link serve --bind "$(tailscale ip -4)" --accel kvm --pair
```

If the default port is busy after another run, append `--port 0`. Type
the printed address and port as `ADDRESS:PORT` in the launcher, or
`:PORT` for the saved address. With Tailscale the encrypted connection
can travel directly across the LAN. Use the plain LAN instructions
below only when the selected host and firewall permit that route.

## Continue on Windows

Before rebooting the ThinkPad, put a checkout in the Windows kit's
`project` directory. Skip the clone if the project is already there.
From PowerShell in the kit directory run

```powershell
git clone -c core.autocrlf=false https://github.com/elazarg/positron project
.\Continue.cmd --check
```

The check looks for the [experiment notes](windows/HANDOFF.md) and
asks the local Codex CLI for its version and login status. Choose one
way to continue on the Windows computer.

* **Keep the conversation.** Save `project` as a project in the desktop
  app. If the existing chat is available there, use the run location
  in its footer and select **This computer** and **Hand off**. From
  another connected desktop, select the Windows host as the destination.
  [Codex handoff](https://learn.chatgpt.com/docs/remote-connections#hand-off-a-chat-between-hosts)
  requires matching projects on connected hosts.
* **Start a new conversation.** Double-click `Continue.cmd`. It runs
  the installed Codex CLI in `project` with a prompt to read the notes.
  The launcher uses the Windows account's own sign-in. It copies no
  chat history or credentials. For the desktop app, open `project` and
  ask Codex to read `gate/x86/windows/HANDOFF.md` and continue the boot.

Ask Codex to run `hostname` and `git rev-parse --short HEAD`. Verify
the Windows host and expected revision before shutting down Linux.
Keep Windows online. During the native boot, share a screen photo or
the displayed fields for each decision. Codex cannot observe the
ThinkPad directly while its network is down.

## Try the prepared USB

For this experiment, prepare a separate [numeric kit](#rebuild-the-kit).
If the operator is already prepared, go straight to the UEFI boot.
Otherwise copy `POSITRON/operator.html` and `POSITRON/operator.pyz`
from the stick to the other computer. The [short instructions](START-HERE.txt)
are in that folder too. **Select the UEFI USB entry.** The SanDisk volume
is labeled `POSITRON`. The [Ubuntu installer and legacy GRUB boot code
were removed](../../bench/results/X86-BLE.md#ubuntu-removal). The dedicated dashboard now has its own [USB procedure](touch/README.md#refresh-the-dedicated-stick).

1. Save work and shut down normally. Follow the [physical boot
   precautions](README.md#first-physical-boot) for an unsigned image.
   Choose the USB with F12 at the ThinkPad logo. Leave the permanent boot
   order and the internal EFI partition alone.
2. Look for **READY**, NEXT **1**, and VALUE ending in **2B** (43).
   Photograph the screen, including the small radio status row.
3. Open `operator.html` locally on the other machine. Enter the eight
   hexadecimal SESSION characters and the decimal NEXT. Choose Add and 8.
   Type the resulting eight digits on the ThinkPad's number row and press
   Enter. Use Backspace to correct a digit. Expect NEXT **2** and a
   hexadecimal value ending in **33** (51).
4. Re-enter that code. CODE REJECTED should leave NEXT and VALUE unchanged.
   Use the current NEXT for a fresh Fault, then Spin and another Add.
   A new operation should work after each recovery.
5. Park stops the gate. Power off to leave the experiment, remove the
   stick, then power on normally. A hung probe also requires power off.

The built-in keyboard path polls an i8042 controller with translated or
raw set 2 scan codes. USB keyboards are unsupported. The gate polls one
CPU while waiting. Avoid leaving it running unattended. For a stall, keep
the last visible screen and the [fault detail](README.md#diagnose-the-last-visible-state).
The [historical readback](../../bench/results/x86-live/readback.json)
records both numeric loaders from that experiment. Build a separate
[kit](#rebuild-the-kit) to repeat it. Use the [self-test guide](README.md)
for the stationary build.

The command line is equivalent to the page. This example uses a
synthetic SESSION. Substitute the two numbers currently on screen.

```sh
python3 operator.pyz code 12345678 1 add 8
# 2008 8383
```

The first digit selects the operation. The next three give the argument.
The last four check transcription and the current sequence. For the first
four digits interpreted as a decimal word, the check is
`(hex_session + 7919 * next + 3571 * word) % 10000`, zero padded.
SESSION is a public timestamp-derived label. Codes can collide across
boots. Anyone with local access can issue them.

| Action | Result |
|---|---|
| `set N`, `add N`, `xor N` | Replace, add or toggle bits in the 64-bit value. N is decimal from 0 to 999. |
| `fault` | Run a ring 3 read of a protected page and check the resulting page fault. |
| `spin` | Interrupt a user loop with the local APIC timer. |
| `park` | Stop processing. The 9,999th accepted operation also parks the gate. |
| `load PROGRAM` | Validate and replace the resident function. Preserve VALUE. |
| `run` | Apply the installed function to VALUE. Reject if none is installed. |

### User execution errors

During `set`, `add`, `xor` or `run`, **DIVIDE ERROR** and **INVALID OPCODE**
mean that the CPU stopped this user call. The operator image discards the
call, preserves VALUE and the resident program, and advances NEXT once.
Use a new command at that sequence. A replacement `load` can supersede
the failed program. At NEXT 10000 the image retains the reason and parks.

The UART status digit is 7 for a divide error and 8 for an invalid opcode.
The controller reports `divide-error` or `invalid-opcode` and the receipt
outcome is `faulted`. Use the controller from the same revision. Earlier
readers reject the new statuses. The existing `fault` command still tests
one particular page fault. Its expected result remains `fault`.
The [guest checks](../../bench/results/X86-LINK.md#user-execution-errors)
use a private fixture to reach the two new outcomes. The normal program
language has no division or invalid-instruction token.

## Prepare a second machine

Status on 16 December 2026: booted once. The stick that booted the
ThinkPad booted an Acer Predator PH315-52 to **OPERATOR LINK** after its
owner changed the firmware's Secure Boot setting. With SESSION `86DB95EF`
and NEXT 1, the code `2008 6198` for Add 8, computed on the ThinkPad, was
accepted and the value ended in 33. That is the owner's report from the
screen; no photograph, status row or further command is on record, and the
framebuffer and memory-map rows below were not read back. The facts in the
table were read over SSH from the running Windows installation beforehand.

The image has no input but the built-in keyboard and no output but the
screen, so a second computer cannot operate this machine without a person
typing each code. The separate Bluetooth image has not booted on this machine yet.

| Requirement | Predator PH315-52 | State |
|---|---|---|
| x64 UEFI firmware | Insyde V1.12 (2020), UEFI mode | Met |
| Firmware accepts the unsigned loader | Secure Boot is **on** | **Blocks the boot** until changed in firmware setup |
| No disk encryption that reacts to a Secure Boot change | BitLocker off on both volumes | Met |
| i8042 keyboard | Built-in keyboard is a standard PS/2 device | Expected to work; the Bluetooth keyboard will not |
| Local APIC, NX, four-level paging | Core i7-9750H | Expected to pass checks `110`–`112` |
| Linear framebuffer of at least 640 × 480 | 1920 × 1080 panel on hybrid Intel and NVIDIA graphics | Unknown until the firmware hands over its mode |
| Memory map within 256 KiB | 16 GiB | Unknown until boot |
| Radio row | Intel 9560 at `00:14.3`, a different device from the ThinkPad's | Will read as not matched; the probe only reads that device's identity |
| Boot media | The prepared stick | At the time of the [numeric test](../../bench/results/x86-live/readback.json) the numeric loader was the default |
| Operator's calculator | `python3 -m harness.x86_operator code SESSION NEXT add 8` on the ThinkPad | Gives the documented `2008 8383` for the example |

Before the boot, at the Predator:

1. Close work in Windows. The gate takes over the boot CPU, the remote
   session ends, and leaving the experiment means holding the power button.
   POSITRON reads and writes no disk. Unplugging the external drive first
   removes any doubt.
2. Enter firmware setup with F2 at the Acer logo. On this firmware family
   the Secure Boot settings stay greyed out until a supervisor password is
   set on the Security page. Then either disable Secure Boot, or keep it
   on and use **Select an UEFI file as trusted for executing** to trust
   `EFI/BOOT/bootx64.efi` on the stick. The second choice trusts one file
   and leaves Windows' protection as it was; whether this machine's menu
   offers it has not been seen. Enable **F12 Boot Menu** on the Main page.
   Write the password down: it is needed to undo the change.
3. Insert the stick, power on, press F12 and choose the USB entry. Then
   follow [Try the prepared USB](#try-the-prepared-usb) from step 2, with
   the codes computed on the ThinkPad.
4. Afterwards power off, remove the stick, and restore the Secure Boot
   setting if it was disabled.

Record the screen after the six checks, the firmware version and the
radio row. A red band or a fault number is a result too: see
[the fault table](README.md#diagnose-the-last-visible-state).

## Load and Run

Check that the ThinkPad screen includes **7 LOAD** and **8 RUN**.
On Windows use the updated `operator.html`. Begin at READY with NEXT 1
and VALUE ending in 2B. Choose **Load program**, keep `x dup mul 3 add`,
and enter every group of digits in order on the ThinkPad. Press Enter
once at the end. Expect LOADED with NEXT 2 and VALUE still 2B. Update
NEXT on Windows, select **Run program**, and enter the new code.
Expect RETURNED RUN, NEXT 3 and VALUE ending in **73C** (1852).
Try a Fault and Spin, then Set 5 and Run. Expect 1C (28). A fresh Load
replaces the function in the same boot. Power off clears it.

Each instruction is one word separated by a single space. Start with
an empty stack and finish with exactly one item. Use 1 to 24 instructions.
The rightmost operand is on top. Arithmetic wraps at 64 bits.

| Words | Effect |
|---|---|
| `0` to `79`, `x`, `dup` | Push a literal, the current VALUE, or a copy of the top. |
| `add sub mul xor and or` | Replace the last two values with their arithmetic or bitwise result. |
| `lt eq` | Compare the last two unsigned values. Push 1 for true and 0 for false. |
| `if` | Consume condition, true value, false value. A nonzero condition selects the true value. |

The program `x 8 lt x 1 add x if` adds one below eight and passes every
other input through. For a hosted VM, type `load x 8 lt x 1 add x if`,
`set 5`, `run`, `quit`. Reconnect to inspect the program and value.
The [qualification trial](../../bench/results/X86-LIVE.md#reproduce)
previews proposed programs against supplied examples. It deliberately
interrupts the load receipt, checks a stale retry, and changes VALUE
while exercising each case. Use a dedicated test VM.

Load uses the four-digit word 7000 plus instruction count, followed by
two digits per instruction. Literals use 00 through 79. Codes 80 through
90 are `x dup mul add sub xor and or lt if eq` in order. Starting with
the ordinary four-digit check above, apply `(11 * check + digit) % 10000`
to each body digit and append the four-digit result. Run uses word 8000.
An invalid load leaves the program, NEXT and VALUE intact. The UART
appends a colon and the exact installed body to every observation once
a program is resident. The network operator decodes it into `program`.
The physical display shows the operation and result. Keep the program
text with the operator during a keyboard run.

## Connect through the LAN

For this test, keep the ThinkPad running Linux. Use two terminals on
the same trusted LAN. On the ThinkPad, find the local Wi-Fi IPv4
address. Replace `192.168.1.23` throughout with that address.

```sh
ip -4 -brief address
./positron build gate --platform x86-link
./positron link serve --bind 192.168.1.23 --accel kvm --pair
```

Alternatively, from the numeric kit's `POSITRON` directory on this
ThinkPad, use `python3 relay.py --bind 192.168.1.23 --accel kvm`.
Choose `--accel tcg` without KVM. Running from the repository needs
[QEMU and OVMF](README.md#test-without-restarting-linux). The local
runtime kit extracts a copy to executable temporary storage. Checksums
detect changes relative to a trusted manifest. Only launch trusted media.

On the other computer use Python 3.10+ and enter the temporary pairing
code from the relay terminal at the prompt.

```sh
python3 operator.pyz connect 192.168.1.23
```

Try `add 8`, `fault`, `spin`, then `quit`. Reconnect and inspect the
first reply. `quit` closes the operator. `park` or Ctrl-C on the relay
ends this VM. If the connection fails, check the displayed address and
TCP port, LAN peer isolation and firewall policy. The default port is
42861. A relay without an explicit bind address listens on loopback.
One controller can hold it for up to 120 seconds between frames.

Pairing uses a fresh 128-bit secret. The [channel](../../harness/x86_lan.py)
checks HMAC-SHA256 proofs for both peers and derives separate keys for
each direction using fresh nonces. Frames include sequence, length and
a JSON object of at most 64 KiB. **On a plain LAN, traffic is visible.**
Keep the pairing code private and send no secrets. The protocol is
experimental. Silent connections no longer block the controller. A connection flood still can.

### External decisions

The relay keeps a receipt for every command in the current boot.
`connect ADDRESS --receipt N` returns it or states that none exists.
After Park the relay answers for up to 30 seconds unless a controller
confirms the final result. Receipts live in memory and end with the relay,
unless it [attached with a journal](#replace-the-relay-or-the-worker-under-a-running-world).

Use `connect ADDRESS --json` for a decision process. It gets one line of
JSON at connect and one after each accepted action. It must return one
decision per line with the exact session and next number just read.

```json
{"session":"12345678","next":1,"state":"ready","last":"boot","value":43}
```

```json
{"session":"12345678","next":1,"command":"add 8"}
```

The relay checks the decision, runs the action, reads back the result
and checks the prediction. A stale decision closes the connection.
After a lost reply reconnect and inspect the new state before deciding
again. The relay asks the gate for its state at every connection. A
missing or inconsistent gate reply ends this VM. There is no rollback
or cross-boot journal. The [bench controller](../../bench/x86_peer.py)
uses observed state to reach a target after an interrupted reply.

For unattended tests supply the same private 32-byte file via `--key`
on both ends in place of pairing. Use a private location outside the
repository and USB. On POSIX it must be owned by the current user with
mode 0600. Use a user-only ACL on Windows. To generate a new key locally
use `harness.x86_lan.make_key(pathlib.Path(...))`.

## Replace the relay or the worker under a running world

The hosted relay above owns its virtual machine, so stopping the relay
ends the VM. A second hosting mode keeps the VM running by itself. Relays,
a worker and an observer attach to it and can each be killed and replaced.
The [rehearsal report](../../bench/results/X86-WORLD.md) measures this on
one Linux host. It used no physical machine, no Windows operator and no
network beyond loopback.

```sh
./positron bench x86-world --out run/x86-world               # every scenario under TCG
./positron bench x86-world --accel kvm --out run/x86-world-kvm
```

To drive it by hand, start the VM, then each process in its own terminal.
Use new paths. Keep the key file private and outside the repository.

```sh
python3 -m harness.x86_host start run/vm --accel kvm
python3 -c 'from pathlib import Path; from harness import x86_lan; x86_lan.make_key(Path.home()/".positron-world.key")'
python3 -m harness.x86_console run/vm --journal run/relay.jsonl --key ~/.positron-world.key --port 42861 --name r1
python3 -m harness.x86_worker --port 42861 --key ~/.positron-world.key --journal run/worker.jsonl --name w1
python3 -m bench.x86_world_client run/vm --log run/client.jsonl
python3 -m harness.x86_host stop run/vm
```

The client reads `press 2`, `settle 5`, `screen` and `quit` on standard
input. It presses keys on the VM's keyboard and samples the VM's display
through its own monitor socket. Kill the relay with `kill -9` and start
another with a new `--name` and the same journal. Kill the worker and start
another with a higher `--generation`. The keeper ends the VM after
`--lifetime` seconds, 900 by default, whatever else happens.

**The world.** The VM boots the same operator image in its keyboard
profile. VALUE is `4 × distance + gear`. A person presses one key. That key
is the first digit of an operator code, so the gate itself holds it and
draws it under OPERATOR CODE. The worker decides the command that completes
it, which depends on the current VALUE. The relay types that command's
remaining digits and Enter.

| Key | Move | The worker decides |
|---|---|---|
| 1 | Reset | `set gear`. Distance becomes 0. |
| 2 | Drive | `add 4 × (gear + 1)` |
| 3 | Shift | `xor` the bits that change to the next gear, wrapping after 3 |
| 4, 5 | Bump, wait | `fault`, `spin`. VALUE stays. |
| 6 | Park | `park` |
| 7 | Tune | `load x x 3 and 1 add 40 mul add` |
| 8 | Boost | `run`. Void until a program is loaded. |
| 0, 9 | None | The worker voids the entry. The gate shows CODE REJECTED. |

**What a second relay needs.** A successor reads NEXT, VALUE, the last
operation, its status and the held key from the display. It reads the rest
from the journal on disk. The first relay writes its intent there before it
types the first digit, and the receipt after it reads the result.

| The successor finds | It reports |
|---|---|
| NEXT unchanged, digits of the unfinished code in the entry | It erases them with Backspace, keeps the held key and reports `withdrawn`. Seeing the Backspaces take effect shows that no earlier Enter is still on its way. |
| NEXT one higher and the display equal to the journaled prediction | `committed`, with a note that the state was read back and the original reply was lost |
| NEXT one higher, matching command and session, user execution error and the exact prior VALUE from the intent | `faulted`, with the same lost-reply note. UART readback must also match the resident program. |
| NEXT one higher and a different display | `diverged`. It sends nothing more. |
| Any other NEXT, an unreadable display, or no journaled intent | `unknown`. It sends nothing more. |

The display never shows the text of a loaded program. Without the journal
a successor reports the program as unknown and refuses `run` until a new
`load`. The UART relay has the same mode for a VM started with `--uart`:
`./positron link serve --attach run/vm --journal run/relay.jsonl --key FILE`.
A parked gate does not answer its UART. Receipts left open then stay unknown.

A journal record ends at LF. After a torn write, the next append leaves
the fragment marked `[torn]` and starts a new line. Readers keep reporting
damage and can still recover subsequent receipts. A relay interrupted with
unresolved receipts exits with status 1 and reports them. Other operator
interruptions exit with status 130. Malformed worker requests are refused
without taking the keyboard relay down. Check these cases with
`python3 -m unittest tests.test_x86_world.Durable tests.test_x86_world.Service tests.test_x86_relay.Terminal`.
The tests use temporary files, a loopback channel and gate models.

**Offline policy.** These rules hold with no relay, no worker or neither.

| Question | Answer |
|---|---|
| What does the VM show? | The last world: NEXT, VALUE, operation and status. Nothing on the display depends on an attached process. This image cannot show that nobody is attached. |
| What is queued? | One key, held in the gate's entry field and drawn there. No relay or worker holds it. |
| What is dropped? | A further key pressed while one is held. The relay erases it with Backspace before completing the first and journals it by value. If a code is rejected, every key in that entry is gone and the display says CODE REJECTED. |
| How is the gap reported? | A relay journals each period without a worker. A successor relay journals the period since its predecessor's last line, written once a second. The next worker receives both in its first frame. |

A worker states its name and generation when it connects. The relay serves
the newest connection and closes the older one unread. It refuses a lower
generation than one it has served, and a decision that does not repeat the
session, NEXT and held key on the display now. A relay that is stopped but
not dead still holds the VM's monitor socket. Kill it before starting
another.

**A rule from another process.** To exercise one missing key, add
`--knows 013456789 --adviser 'python3 -m harness.x86_worker --advise --delay 0'`
to the worker command. The stand-in answers key 2 once and the worker
keeps the validated rule. The operator chooses the local command. Each
question starts a fresh process with one UTF-8 JSON object on stdin, then
EOF. It must write one object on stdout and exit successfully within 30
seconds, including pipe writes and reads. Each line including LF is at
most 65,536 bytes. A stalled or malformed answer ends the worker with an
`adviser failed` entry. The held key remains on the machine for a
successor. A program started this way runs with the operator's normal
host permissions. The exchange does not isolate it.

Run `python3 -m unittest tests.test_adviser tests.test_x86_world.WorkerProcess`
to check the deadline, partial replies, and rule inheritance with local
processes and a gate model. These checks use no model service or account.

## What native Wi-Fi needs

Linux currently operates this ThinkPad's Intel device through
[iwlwifi](https://wireless.docs.kernel.org/en/latest/en/users/drivers/iwlwifi.html)
and Intel firmware. A native port can use the device directly. It needs
its own way to initialize the device and exchange buffers, receive
events, join the protected network and carry the operator traffic.
The existing boot path uses a display initialized by firmware. That
doesn't give the gate a running network interface.

| Screen field | What it measures |
|---|---|
| PCI 8086 7E40 | After handoff the gate reads PCI configuration at 00:14.3, checks revision 20, class 028000 and subsystem 8086:0090, then restores the selector. NO PCI MATCH also covers different boards. |
| UEFI WIFI | Presence of Wi-Fi I or II protocols before leaving [boot services](https://uefi.org/specs/UEFI/2.10/07_Services_Boot_Services.html). Either can be absent. Presence alone says nothing about connectivity or which NIC it controls. |
| FW 89 and PNVM | The loader tried to read two files from its own volume using the [EFI file protocol](https://github.com/tianocore/edk2/blob/master/MdePkg/Include/Protocol/SimpleFileSystem.h). MISSING includes open failure. INVALID includes read or format failure. PARSED means size, structure and version checks passed. |

The [parser](radio.c) follows the [Intel firmware record format](https://github.com/torvalds/linux/blob/master/drivers/net/wireless/intel/iwlwifi/fw/file.h)
and checks one observed build. It neither authenticates the contents
nor selects the board-specific records. The probe never enables DMA,
writes the device, runs the firmware on the controller or transmits.
The next useful result is the device's own firmware startup notification.
That needs real hardware, a driver with bounded queues and recovery
when the device fails to respond. Keep local control available throughout.

## Rebuild the kit

```sh
./positron build gate --platform x86-link
python3 -m tools.x86_kit build/operator
python3 -m tools.x86_kit build/thinkpad --runtime
python3 -m tools.x86_radio build/thinkpad-radio
```

Use fresh directories. The first kit contains only the two portable
clients and checksums. The second also copies the installed x86-64
Ubuntu QEMU, loader, libraries, support files and firmware for private
use on this host. The last command checks this board's PCI identity and
the SHA-256 of both installed Intel files. It needs `zstd` for compressed
files. A different board or package version can fail that optional step.
Keep all third-party binaries local.

For a prepared removable FAT32 volume follow the [USB guide](README.md#first-physical-boot)
using `build/x86/link/EFI/BOOT/BOOTX64.EFI` as the source. Put the chosen
kit in `POSITRON/` and the optional `WIFI.UC` and `WIFI.PNV` files in
`EFI/POSITRON/`. The link image also works without those files. After
sync and read-only remount, compare the loader and optional files, run
`sha256sum -c SHA256SUMS` in the kit directory and follow the
[readback bench](../../bench/results/X86-LINK.md#usb-readback).
