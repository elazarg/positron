POSITRON   /   Local keyboard and Bluetooth LE

Use this guide for the Bluetooth loader. The optional EFI/POSITRON/START.PIX
file supplies the artwork. The top strip remains available without it.
The older START-HERE file
and numeric codes apply only to the separate OPERATOR LINK loader.

The QR and the 32 digits contain the same private key. Never share either.
Do not enter passwords into programs. Bluetooth traffic is unencrypted.
If EFI/POSITRON/AUDIO.KEY exists, the USB drive contains a long-term
pairing secret. Keep the stick private. Never share or image that file.

Copy this BLE folder to the operator laptop before moving the USB drive.
The client needs Python 3.11 or newer, Bluetooth and Bleak. With uv,
run this in the copied folder to prepare the client ahead of time.

  uv run --no-project --with bleak==3.1.0 python ble_control.py --help

Save work and shut down the target normally. Disconnect other USB devices.
Use the one-time UEFI boot menu on the Predator or ThinkPad. The firmware
must already permit this unsigned image. POSITRON resets the USB controller.

LOCAL PAD accepts typing on the built-in keyboard. USB BUFFERS shows the
controller's scratch buffer count. If LINK DOWN appears, record the error,
the previous stage and any HCS1, HCS2 and PAGE values. Try typing locally.
Radio startup stops at that screen. Power off to retry.

At ADVERTISING, run one of these commands in the trusted operator folder.
For a paired Linux laptop with PipeWire, start the listener and wait.
AUTO 12S sends an ultrasonic challenge about two seconds after key setup
and every 12 seconds until authentication. No keypress is needed. Ctrl+Alt+Del
silences it and keeps input local. F2 starts fresh pairing.
F3 requests the four-second signal immediately (20.2 to 21.3 kHz).
You may hear clicks. F5 tries the original ultrasonic timing
with a restart at every note. F4 plays audible tones only when pressed.
The same client accepts all three. The microphone closes
on success or after 30 seconds. Ctrl-C cancels. The QR and manual entry
also work if there is no pairing key or speaker route.

  uv run --no-project --with bleak==3.1.0 --with numpy==2.3.5 python ble_control.py --audio

For local camera input, aim at the QR. Esc cancels.

  uv run --no-project --with bleak==3.1.0 --with opencv-python==5.1.0.95 --with zxing-cpp==3.2.2 python ble_control.py --camera

For manual entry, type the private key at the hidden prompt.

  uv run --no-project --with bleak==3.1.0 python ble_control.py

At ble> try

  load type.seed
  run

When PROGRAM INPUT appears, type on the target. The program echoes your
keys. Press Enter to finish. Type status on the operator to see the count
in r0. The program can use your input and the operator can inspect its
memory. Esc pauses input and returns to LOCAL PAD. F2 replaces the key
and disconnects the operator. It also enables F3 through F5 again on a paired boot.
Use Fn with the function keys if needed. F2 leaves the USB pairing secret intact.

For recoverable replacement on a version 2 loader, finish PROGRAM INPUT
first. In a disposable session try

  version
  replace ready.seed 42
  replace sum.seed 1021
  version
  run

The first trial confirms the startup result 42. The second deliberately
expects the wrong value and rolls back. The hash stays the same and the
latest outcome becomes aborted. Type one key to finish the confirmed
program. The older load command replaces a program immediately.

If the installed program is disposable, load map.seed and issue run six
times. Each run returns one PCI word in r0. The first three are the USB
host identity, class/revision and subsystem. The next three are for 00:14.3.
For the graphical control map and read-only monitor use the source checkout
on the operator. See "Monitor the target" in gate/x86/ble/README.md.

On the build with CTRL ALT DEL in the top strip, hold Ctrl and Alt and
press the dedicated Delete key to enter LOCAL ONLY. The loader revokes
the operator key, stops accepting commands and pauses program input.
The old program and RAM remain on the machine. F2 allows fresh pairing.
The previous controller's notes are lost when that process ends.
This shortcut depends on the working keyboard and radio loop.

On a disposable program slot, use "load screen.seed" and then "run".
Repeat "run" while yielded, until PROGRAM INPUT appears. Each key draws
one stripe. The controller can draw below the protected top strip with
"screen r0" for dimensions and "span r1 r2 64" for up to 64 pixels.

To exit, power off, remove the USB and start normally. All work in
POSITRON is volatile. For the earlier numeric operator, see the rebuild
instructions in gate/x86/OPERATOR.md and use a separate drive.
