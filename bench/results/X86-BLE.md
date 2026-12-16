# Bluetooth control of a programmable x86 boot image

On 16 December 2026, the same [EFI binary](x86-ble/manifest.json)
left boot services, took over QEMU's xHCI controller and exchanged
commands with a modeled Bluetooth device. The laptop radio has **not**
transmitted or received a POSITRON packet in these tests.

## Measurements

The [controller model](../../bench/ble_usb.py) implements the USB redirection
wire format on a private Unix socket. It returns a full-speed device on
port 14, checks firmware transfers and delivers HCI events and ACL data.
The guest runs the real loader, USB driver, Intel startup sequence,
GATT server, authenticator and interpreter. No debug UART, radio
passthrough, host disks or host network are attached to the VM.

| Boot | Intel Secure Send fragments | USB bulk requests | Operator connections |
|---|---:|---:|---:|
| [TCG, already running](x86-ble/warm.json) | 0 | 475 | 4 |
| [TCG, revision 0](x86-ble/tcg-0.json) | 2,527 | 5,529 | 4 |
| [KVM, revision 0](x86-ble/kvm-0.json) | 2,527 | 5,529 | 4 |
| [TCG, revision 16](x86-ble/tcg-16.json) | 2,729 | 5,933 | 4 |
| [KVM, revision 16](x86-ble/kvm-16.json) | 2,729 | 5,933 | 4 |

Each row is one boot on the same ThinkPad with QEMU 10.2.1. Cold runs
place the EFI and four hash-checked local Intel files in a disposable FAT
tree. The model reassembles the header, public key, signature and body
and compares all four with the selected input. It also compares the DDC
configuration. Thousands of transfers exercise multiple ring wraps.
The model supplies successful firmware events. It cannot validate
device acceptance, timing, firmware behavior or radio delivery.

Each [trial](../../bench/x86_ble.py) read the key from the private virtual
display and checked that the screen hid it after authentication. A wrong
key and a stale sequence failed. The peer disconnected after one fragment,
then checked that a continuation failed and NEXT had not moved. It loaded
296 bytes and attempted two invalid replacements. The original loop still
summed four RAM bytes to 91. The peer lost the first Run reply, reconnected
and repeated the identical request. NEXT advanced once and RAM held 91.

An endless loop yielded with 32,768 and then 65,536 in r0. An instruction
falling off the end of a replacement produced a fault. A further replacement
used the saved byte to paint a rectangle. Three sampled pixels in the QEMU
display matched RGB 5bafff. The last 128 bytes of RAM round-tripped. A loaded
probe read the QEMU xHCI identity. A keyboard event changed the key, the
old key failed and a new operator read the saved result and input. The JSON
field `next` is the final value before local key rotation.

A [sixth boot](x86-ble/interop.json) used Bumble 0.0.236 to generate and
parse ATT messages through the same USB model. It negotiated MTU 23,
discovered three services and three characteristics, then wrote and read
128 verified bytes. Both clients share the application protocol. The
reported durations include the scripted actions after first connection.
They give no estimate of over-the-air throughput. No private key,
Bluetooth address, raw screen or firmware is in the records.

## Reproduce

```sh
./positron build gate --platform x86-ble
./positron bench x86-ble --accel tcg
for accel in tcg kvm; do
  for rev in 0 16; do
    ./positron bench x86-ble --accel "$accel" --revision "$rev"
  done
done
uv run --no-project --with bumble==0.0.236 python -m bench.ble_interop
python3 -m unittest tests.test_x86_ble tests.test_x86_gate
```

The first benchmark requires QEMU with usb-redir and OVMF. The loop also
needs KVM and the [local firmware inputs](../../tools/x86_ble_kit.py).
The optional Bumble check uses only the modeled controller. A failed
earlier run delivered ACL data before the USB interrupt carrying the
connection event. The guest now waits for that event before consuming
the pending ACL data. The bench sends both immediately.

## Physical evidence and open work

The Predator PH315-52 reported Intel USB host 8086:A36D and Bluetooth
8087:0AAA revision 0002 on PCI 00:14.0, USB root port 14, in a read-only
Windows inventory. Recheck locally in PowerShell. Do not publish instance
identifiers or device addresses.

```powershell
Get-PnpDevice -PresentOnly -Class Bluetooth |
  Where-Object { $_.InstanceId -like 'USB*' } |
  Get-PnpDeviceProperty -KeyName DEVPKEY_Device_HardwareIds,DEVPKEY_Device_LocationPaths |
  Select-Object KeyName,Data
Get-CimInstance Win32_PnPEntity |
  Where-Object { $_.PNPClass -eq 'USB' -and $_.PNPDeviceID -like 'PCI*' } |
  Select-Object Name,HardwareID
```

On the ThinkPad the Linux BlueZ adapter completed one four-second
discovery with Bleak 3.1.0 filtered to the POSITRON service. It found
zero matches with the Predator in Windows. This confirms the client could
start discovery. It provides no evidence of delivery or range. To repeat
without printing other devices, run from the source checkout

```sh
uv run --no-project --with bleak==3.1.0 python - <<'PY'
import asyncio
from bleak import BleakScanner
from harness.x86_ble import SERVICE
async def probe():
    devices = await BleakScanner.discover(timeout=4, service_uuids=[SERVICE])
    print(len(devices))
asyncio.run(probe())
PY
```

The USB revision does not select the Intel firmware build. That requires
the controller's Read Version result after reset. The [physical
procedure](../../gate/x86/ble/README.md#first-physical-round-trip) still
needs to establish USB handoff, DMA accessibility, actual endpoint shapes,
firmware revision, advertisement, discovery, transfer, reconnect and
revocation with the Linux Bleak operator. This image inherits firmware
page tables and lacks independent recovery from a privileged driver
failure. It does not establish the isolation of the ring-3 test image.

The implementation follows the [xHCI register and ring specification](https://www.intel.com/content/dam/www/public/us/en/documents/technical-specifications/extensible-host-controler-interface-usb-xhci.pdf),
[Bluetooth USB transport](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/Core_v6.3/out/en/host-controller-interface/usb-transport-layer.html)
and [ATT packet formats](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/Core_v7.0/out/en/host/attributeprotocol-att--specification.html).
The [Linux Intel driver](https://github.com/torvalds/linux/blob/v6.12/drivers/bluetooth/btintel.c)
and [USB transport](https://github.com/torvalds/linux/blob/v6.12/drivers/bluetooth/btusb.c)
provide references for the vendor firmware message layout and endpoint
selection. No third-party driver source or firmware is linked into the image.
