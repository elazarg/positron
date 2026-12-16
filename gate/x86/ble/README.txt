POSITRON   /   Local keyboard and Bluetooth LE

Use this guide for the BLUETOOTH LE screen. The older START-HERE file
and numeric codes apply only to the separate OPERATOR LINK loader.

The QR and the 32 digits contain the same private key. Never share either.
Do not enter passwords into programs. Bluetooth traffic is unencrypted.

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

At ADVERTISING, run one of these commands in the copied folder on the
other laptop. For local camera input, aim at the QR. Esc cancels.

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
and disconnects the operator. Use Fn with F2 if needed.

To exit, power off, remove the USB and start normally. All work in
POSITRON is volatile. The original numeric loader is EFI/POSITRON/LINK2.EFI
on the prepared stick. Keep that backup intact.
