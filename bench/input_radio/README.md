# Watch the input trial over Bluetooth

Input Lab v0.13.16 has two stand-alone configurations. The [control](../input_lab/README.md)
runs from two files with no radio software. The **assisted** stick adds
an EFI parent and a private observer key. Its parent starts the entire
control application from memory. Both configurations use the same
`MOUSE.DRV`, including the same local rule. The assisted configuration
knows two Intel radio products. Only the control is suitable for a
claim about the whole boot having no device-specific support.

[Return strokes](../results/INPUT-LAB.md#which-field-reverses) use the same
frame size as [the panel comparison](../results/INPUT-LAB.md#the-panel-renders-the-trace)
and add candidate counts to the trace. Update the monitor with the lab.
[The earlier guest comparison](../results/INPUT-RADIO.md) includes a cold radio,
a warm radio, a local stop, loss of the radio, failed starts and a faster
input sequence. The [physical run](../results/INPUT-RADIO.md#on-the-predator)
also used the ThinkPad to select sources and advance a cue.

The [paired development stick](../dev_cycle/README.md) uses a third
configuration for rapid experiments. It starts the observer automatically
inside a signed one-use trial. With no mouse present, **2** can request
a new plug. Only this configuration supports a return to the dashboard
from the controller. Use [dev_cycle watch](../dev_cycle/README.md#follow-the-trial-onto-the-map)
to follow the trial through the map and back to the menu. The local
handoff keys remain local.

## On the two machines

1. Boot the assisted stick with **F12**. Leave external pointers unplugged
   for a pad trial. At **BT OFF**, try **T** twice to check the local
   trace. Press **B** once to begin. The top right shows the step until
   **BT ADVERTISING**. If the display stalls, note the last label and
   number. Power off before trying again. **A** starts the alternative
   event path from **BT OFF**. Either key stops a running link.
   **Esc** leaves the lab and stops the link. If the lab borrowed the
   mouse, the first **Esc** shows the driver return result and leaves
   the observer available. After returning from the map with **R**, use
   **B** to start it again.
2. On the ThinkPad, from the repository root, take one snapshot or keep
   following the session. The controller uses a separate key installed
   with this study. No audio, microphone or dashboard pairing is involved.

   ```sh
   uv run --no-project --with bleak==3.1.0 python -m bench.input_radio.monitor
   uv run --no-project --with bleak==3.1.0 python -m bench.input_radio.monitor --watch
   ```

3. For interactive control, use `--control` in place of `--watch`. Enter
   `1` through `4` to pick a source from the menu, `next` to complete a cue,
   `reset` to discard the trial or `quit` to disconnect the observer.
   **Right and back** and **Down and back** require a local **Enter**.
   The equivalent single source request is `--action 3`. A console operator can
   still press the local keys. The first authenticated observation puts
   **BT MONITOR LIVE** on the screen. A request refers to the observed
   trial and cue. Watch the **next** observation for its effect. After a
   disconnect read the current state before repeating any command.
   The monitor allows three reconnect attempts in total after the first
   connection. Use `--reconnects 0` to stop at the first interruption.
   A reconnect authenticates again and requests the missing pages.
   The monitor never automatically repeats a cue. If the reply was lost,
   a changed screen alone cannot tell you who advanced the cue. Check the
   recorded origin in the trace. A failed message check ends the run.
4. Run the [same cues](../input_lab/README.md#run-it-on-a-pc) as in
   the control. First try the raw pad, then relative and absolute
   firmware services. A refused open should be captured before starting
   another trial. Try the external mouse separately. A working decoded
   pointer cannot establish that the rule learned raw contacts.
   If **2** offers a [mouse handoff](../input_lab/README.md#borrow-a-usb-mouse),
   only the keyboard can accept it with **H** or **J**. This starts a
   new trial. The controller can read the outcome and advance cues.
   A remote reset discards the trial and requests the mouse back for
   firmware. Read the return result on the local menu.
5. Use **T** for the local [trace and QR frames](../input_lab/MONITOR.md).
   The counts there are firmware protocols. **BT 0** and **BLE 0** can
   coexist with a live observer using the USB interface. A display
   recording provides a second way to check the transcript.
   For a repeat without the observer, press **B** to turn it off and
   **R** to reset. For the stricter comparison, boot the two-file control.

![Guest with a verified observer](../results/input-radio/v0.13.10/live.png)

Use `--save` with a new private path outside the checkout to record
frames, and `--details` to print the pointer reports. The live trace
ends at the first verdict. Let it finish transferring before resetting
or leaving the lab. Large traces can take time. No disk log survives a
power cycle. A partial recording describes only what was received.
The message authenticator covers requests and replies. **The radio
traffic is unencrypted.** Use invented movements in a suitable lab.
The stick holds a copy of the private key. Protect it and keep real
session files private.

| Display | Meaning |
| --- | --- |
| BT OFF | The local experiment is available. Use B for polling or A for callbacks. |
| BT USB INTERFACE | The hex number counts firmware USB interfaces inspected. |
| BT OPEN INTERFACE | Opening the selected interface by driver. Mode 1 polls, mode 2 requests events. |
| BT COMMAND or WAIT EVENT | Sending a radio command or waiting for its reply. The hex number is the command opcode. |
| BT SEND BLOCK or WAIT BLOCK | Uploading firmware. The value marks the last displayed block, updated at the first two and then every 128. |
| BT NO RADIO | No supported controller interface was visible through firmware USB I/O. |
| BT BUSY or BT MULTIPLE | The observer could not bind one free interface. The other driver stays in place. |
| BT NO EVENTS | The interrupt transfer did not start. |
| BT NEEDS TRACE.KEY | The file on the boot volume was absent, unreadable or invalid. |
| BT ERROR followed by a number | Record the eight hex digits. For example, 00000421 means missing or invalid-sized firmware for the second legacy revision. |
| BT STOP UNCONFIRMED or BT RELEASE FAILED | The trial stopped accepting requests. Hardware cleanup is uncertain. Power off before retrying. |

## Reproduce in guests

Use the [ordinary prerequisites](../../worlds/portable/README.md#try-it)
and QEMU with USB redirection. Run with a new output directory. The
optional `--accel tcg` needs no KVM. Without `--firmware`, the guests
exercise the ready radio and failed starts. For the full experiment
supply the locally installed [six pinned Intel files](../../tools/x86_ble_kit.py).
The files can also be compressed with Zstandard. They stay out of Git.

```sh
python3 -m unittest tests.test_input_lab tests.test_input_monitor tests.test_input_radio
python3 -m bench.input_radio.run --output build/input-ready
python3 -m bench.input_radio.run --firmware /lib/firmware/intel --output build/input-radio
python3 -m bench.input_lab.monitor --frames build/input-radio/kvm/radio.frames --details
python3 -m bench.input_radio.handoff --firmware /lib/firmware/intel --output build/input-handoff
python3 -m bench.input_lab.monitor --frames build/input-handoff/kvm/monitor/radio.frames
```

The [handoff exercise](handoff.py) starts with an occupied mouse in
each guest. It tests polling with the two-file lab, callbacks with a
live observer, then an unsuccessful driver return. The guest checks
motion after return through a second interface fed by the old driver.
The physical stick never carries this test driver.

## Switch an installed study

Start with the existing [reversible study installation](../input_lab/README.md#switch-a-paired-lab-stick)
and its original private backup. Set `USB` to the mounted removable
POSITRON volume and `SAVE` to that backup. Only the dedicated study
medium is supported. The update creates a private
`~/.config/positron/input-observer.key` if needed, respecting
`XDG_CONFIG_HOME`. It keeps the dashboard credentials in the backup.
It installs `EFI/BOOT/TRACE.KEY` and both public files after checking the previous inventory. For a different
private key path use the same `--key-file` with all three programs.

```sh
python3 -m bench.input_radio.provision update "$USB" "$SAVE"
python3 -m bench.input_radio.provision check "$USB" "$SAVE"
python3 -m bench.input_radio.run --firmware /lib/firmware/intel --readback "$USB" \
    --backup "$SAVE" --output build/input-radio-copy
```

The readback checks all three files, then gives the two public files
and a new throwaway key to each guest. Safely eject after verification.
To go back to the clean study, use
`python3 -m bench.input_lab.volume update "$USB" "$SAVE"`. To return to the paired v0.13.6 kit, use
`python3 -m bench.input_lab.volume restore "$USB" "$SAVE"` instead.
Both operations remove the observer key from the file listing. FAT
deletion does not securely erase old sectors.

## What crosses the boundary

The [parent](main.c) uses the boot volume for its key and publishes
a private protocol on its own handle. The [workspace](../input_lab/observer.c)
offers a callback to read one encoded trace page and validates one
16-byte control at a time. A busy or absent radio leaves keyboard
operation and QR observation available. The code shares a firmware
address space. The separation is testable at the build and API levels
and gives no memory isolation guarantee.

The [USB adapter](usb.c) binds only a matching free interface through
[EFI USB I/O](https://uefi.org/specs/UEFI/2.10/17_Protocols_USB_Support.html).
Firmware keeps the host controller. The observer uses the
[Bluetooth USB transport](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/Core-61/out/en/host-controller-interface/usb-transport-layer.html)
for HCI events, control and data. **B** asks for synchronous interrupt reads. **A** uses an
interrupt callback that only queues data. Operation labels help locate
a stall. Deadlines enforced between firmware calls cannot interrupt a
call that never returns. The [foreground loop](hci.c) reuses the existing Intel image
selection and verification, ATT service and authentication code.
It has no native host-controller driver, operator VM or update function.

The observer uses the existing [POS1 challenge](../../harness/x86_ble.py)
with a fresh nonce per connection and the independent study key.
Requests use the existing signed envelope, sequence from zero, offset
zero. Operation 0x80 asks for two little-endian 32-bit fields giving
the trial and byte offset. A new trial or invalid offset returns page
zero. Operation 0x81 carries one `PSIC01` control. Replies carry the
next sequence, a zero status byte, one 106-byte `PSIN01` frame and the
16-byte reply tag. The frame describes state before any requested
action runs. Reconnection starts a new connection sequence and leaves
the trial intact.
