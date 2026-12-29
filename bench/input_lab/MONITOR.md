# Watching an input trial

**T** opens the monitor in Input Lab. The lab keeps running.
Read the selected source, the current prompt and the response. **T**
returns to the task. Press **R** to discard this trial and rescan.
On a failed open, capture the evidence before trying another number.

On the [development stick](../dev_cycle/README.md), **WAIT FOR PLUG**
means the binding is armed. **PLUG POLLING** or **PLUG CALLBACK** means
the interface opened. Check the report count separately. **USB READ**
and **USB CALLBACK** identify failures during delivery. Save the trial
before requesting a dashboard return. The controller can check a map
click separately from the trace, which ends at the trial verdict.

![An open refused in a guest](../results/input-lab/v0.13.8/bound-trace.png)

| Observation | What to check next |
| --- | --- |
| No HID I/O collection | Press **I** on the source menu for firmware endpoint metadata. Do not assume a device type from a bus address. |
| `OPEN BY DRIVER`, `BOUND`, `800000000000000F` | An existing driver held the interface and firmware [denied the open](https://uefi.org/specs/UEFI/2.10/07_Services_Boot_Services.html). Try **3** or **4** for a decoded service. For a USB mouse, return with **T** and check for a [local handoff offer](README.md#borrow-a-usb-mouse). |
| MOUSE POLLING or MOUSE CALLBACK | The lab obtained a previously occupied USB mouse. **BOUND** still records the original owner. Check whether reports arrive. |
| STOP MOUSE DRIVER, CHECK RELEASE or MOUSE CHANGED | The handoff stopped before receiving reports. Read the EFI status and the local menu before retrying. |
| Empty polls increase | The lab has no sample to give the rule on those polls. An empty queue and silent hardware can look alike. |
| WAIT, STILL or ERRORS increase | The decoded service reported no new state, an initial or unchanged position, or a failed read. Several services can contribute during one poll. |
| REPORTS increases but the rule declines | Replay the trial to identify the cue, response and refused prediction. |
| A source passes | Use **T** to return, press **Enter** on the verdict and try selecting Processor. That action is outside the recorded trial. |

The bottom counts are firmware handles for Simple Network, PXE, Wi-Fi II,
Bluetooth configuration, Bluetooth LE configuration and a matching USB
Debug Class interface. A plus means at least ten. A question mark means
an incomplete count. A zero does not rule out the underlying hardware.
The optional [Bluetooth observer](../input_radio/README.md) uses a
separate USB interface. Start it locally with **B** on an assisted
stick. The two-file build has no radio software.
The survey neither starts a network nor pairs a radio.

## Read a recording on the ThinkPad

From the repository root, run a saved session with Python and a C compiler.
The first example compares the assignment and all seven transitions
against a fresh execution of the original rule. The second shows why
there was nothing to replay when a driver refused access.

During a live trial the reader prints the number of consumed reports
for this cue and the running total once a complete update arrives.
Until then the byte counts show progress. A silent verdict includes
the cumulative firmware responses so an observer can distinguish
repeated "not ready" replies from stationary data and read errors.

```sh
DATA=bench/results/input-lab/v0.13.8
python3 -m bench.input_lab.monitor --frames "$DATA/peer.frames" --details
python3 -m bench.input_lab.monitor --frames "$DATA/bound.frames"
DATA=bench/results/input-lab/v0.13.16/kvm
python3 -m bench.input_lab.monitor --frames "$DATA/distance-x.frames" --details
python3 -m bench.input_lab.monitor --frames "$DATA/mirror-x.frames"
```

The last pair starts with two possible X fields. In the first trace
only one of them reverses. In the second both reverse and the trial
stops. For **Right and back** and **Down and back** the reader can
follow the question, but only a local **Enter** can complete it.

The [reader](monitor.py) accepts a photo, a movie or an explicitly
selected camera. The optional packages below run on the observer only.
Focus on the whole QR square. For more than one frame, record through
at least one complete cycle, or use **Space** to hold the frame number
and **Space** again to step to the next one. **T** twice resumes automatic
cycling. The input task still runs while the frame number is held.
Record a completed attempt for a stable snapshot.

```sh
uv run --no-project --with pillow --with zxing-cpp python -m bench.input_lab.monitor --pictures bench/results/input-lab/v0.13.8/bound-trace.png
uv run --no-project --with opencv-python-headless --with zxing-cpp python -m bench.input_lab.monitor --video trial.mp4
uv run --no-project --with opencv-python-headless --with zxing-cpp python -m bench.input_lab.monitor --camera 0
```

Add `--save` and a fresh private file path to keep the decoded frames.
The reader refuses to replace an existing file. It never saves camera
pictures. The trace contains pointer reports. Keep real sessions outside
the checkout. Only the QR labelled **Input trace** is intended for this
reader. The native dashboard's pairing QR contains a private key.

## Two-way USB

The **Predator remains a USB host**. The other computer must expose
a general-purpose USB Debug Class serial device. Linux calls this
[xHCI Debug Capability](https://cdn.kernel.org/doc/html/latest/driver-api/usb/usb3-debug-port.html)
or DbC. Hardware, kernel support, port routing and cable all matter.
A port that works with the stick can still lack this role.

Use a [purpose-built SuperSpeed debug cable](https://learn.microsoft.com/en-us/windows-hardware/drivers/debugger/setting-up-a-usb-3-0-debug-cable-connection#cable-requirements)
with no VBUS connection for the A-to-A setup. Never connect two hosts
with an ordinary powered A-to-A cable. USB-C connector shape alone does
not tell us whether a machine can present DbC on that port. The
[guest trial](../results/INPUT-LAB.md#tracing-a-trial) used a simulated
peer and the actual study images. No physical cable result is claimed.

1. On a Linux controller, list `/sys/bus/pci/devices/*/dbc` and
   check the intended port and cable against the controller documentation.
   With a dedicated idle port and the owner's approval, use the kernel
   procedure above for that one controller. Keep its console separate.
2. On the target, **R** then **T** should show **DBC 1**. Confirm
   that the one attached device is the trusted peer. **L** in the trace
   view enables the link. The lab uses [USB bulk I/O](https://uefi.org/specs/UEFI/2.10_A/17_Protocols_USB_Support.html)
   with short timeouts. One full-duplex interface must match the
   [general-purpose diagnostic class](https://www.usb.org/sites/default/files/documents/usb_debug_class_rev_1_0_final_0.pdf),
   subclass 2, protocol 1, with two 1,024-byte bulk endpoints.
3. Run the monitor as a user with access to the resulting terminal.
   Substitute its actual path. Omit `--control` to observe only.
   Type **1** through **4** at the menu, **next** to finish a prompt,
   **reset** to rescan, or **quit** to leave the reader. End each
   command with Enter. Watch for a fresh reply before sending another.

```sh
python3 -m bench.input_lab.monitor --serial /dev/ttyDBC0 --control
```

4. **L** locally stops the link. Leaving the lab also stops it.
   Quitting the reader alone leaves the lab's link enabled. Restore the
   Linux port to its prior state after the test. A disconnect leaves
   the local keyboard in control.

The peer can change the experiment. It has no verb to enable the link,
enter the map, type into a note, reboot or read memory. There is no
authentication or confidentiality on this lab cable. Sequence checks
catch stale input and a CRC detects ordinary corruption. Neither
protects against an untrusted peer.

## Recording boundary

The [recorder](trace.c) stores anonymous layouts, the normalized reports
passed to `feed`, cue changes, keyboard, USB or Bluetooth origin, assignment candidates,
the extra cue, rejection reason and access diagnostics. Each trial starts
fresh. The first verdict ends recording. A click on the map, later loss
of the source, keyboard text, raw firmware internals and unrelated bus
traffic are outside this record. No absolute time is inferred. Repeated
empty polls are counted. Rendering and synchronous I/O can affect
timing. The experiment does not model every instruction in a simulator.

The [observer](observer.c) encodes the same frame for USB, Bluetooth
and the display. Since v0.13.15-lab the [panel](panel.c) requests the
byte offset of its page and calls the [QR renderer](optical.c) locally.
The QR uses version 5-L in byte mode, mask 0,
with [one block](https://www.thonky.com/qr-code-tutorial/error-correction-table)
and [fixed format bits](https://www.thonky.com/qr-code-tutorial/format-version-tables).
Each little-endian 106-byte frame starts with `PSIN01`, three 32-bit
values for trial, current byte length and offset, one byte each for cue
and end state, a saturating 16-bit idle count, up to 80 bytes of data
padded with zeros, then a CRC32. A control is `PSIC01`, trial, cue,
one key and CRC32. The 32-bit trial number is a local correlation hint.
The receiver checks bounds, matching overlapping bytes, completeness and
verdict before reporting replay success. A single frame may describe only
the initial survey or a running attempt. Missing pieces stay unresolved.

The v0.13.16 recorder adds `0xF1` immediately after the anonymous layout
in the byte stream. Each decision then carries one byte for each axis's
candidate count, X then Y, after the total report count. Cues 11 and 12
request a horizontal or vertical return stroke. Either can lead to the
other before the click cue. The 106-byte frame size and previous cue
numbers stay the same. A trace without the marker replays with the
original rule. The [comparison](../results/INPUT-LAB.md#which-field-reverses)
includes both formats.

The [host replay](replay.py) checks a complete trace with a
[small C runner](replay.c) linked to the unchanged estimator and layout
code. It recomputes the USB candidates from the first packet length.
For other sources it takes the anonymous layout as observed. It checks
the cue, reason, chosen candidates, directions, intervention and count
after every decision. The host never reissues a firmware action.

## Bluetooth and timing

Starting with v0.13.9, the [assisted kit](../input_radio/README.md)
can forward the same recorded bytes via Bluetooth. The first source
byte uses bit 6 for a Bluetooth choice and bit 7 for USB. Cue events
131 and 132 identify USB and Bluetooth respectively. They can advance
ordinary cues. Replay rejects either as the end of a return stroke.

A terminal event with measured work may have a 37-byte timing footer.
Byte 0xF0 precedes a 32-bit tick estimate for 1 ms, then four 64-bit
counts for total and worst report processing, shortest start-to-start
spacing within one cue and slowest cue evaluation. Zero spacing means
no pair was observed. Values are little-endian. The clock estimate
uses the shortest of three 1 ms firmware delays. Interrupts, host
scheduling and queued input affect the numbers. The replay checks
the decisions independently of those timings.
