# Display experiment on the Predator

## Windows

Windows reported the Philips PHL 273V5 on HDMI at 1920 × 1080. The PnP
parent of PHLC0D2 was the GTX 1660 Ti. The internal AUO82ED panel had
the Intel UHD 630 as its parent. The Philips EDID started with the
standard header followed by `41 0c d2 c0`. The [loader](../../gate/x86/outputs.h)
checks these four bytes and the base block checksum.

`cargo xtask display-test` selected PHLC0D2, presented the sum through
100 (5050) and through 101 (5151) with GDI and closed automatically.
The operator verified both results in guest RAM and registers. The test
checks the presentation API's return value. It cannot measure physical
light output. Use `cargo xtask display` to keep the window open.

## UEFI

Build with [the display instructions](../../gate/x86/README.md#display-build).
Run `python -m unittest tests.test_x86_gate` with x86-64 Clang available
to exercise discovery with synthetic handles, overlapping framebuffers,
undersized storage and valid, truncated or corrupt EDID.

The Windows run used Rust 1.97.1, Clang and LLD 21.1.8 and QEMU 11.1.94
with a matching pair of 4 MiB OVMF firmware files from the QEMU 9 package.
To reproduce, substitute local firmware paths for CODE and VARS. Use the
QEMU monitor for screenshots after boot.

```sh
qemu-system-x86_64 -machine q35 -cpu max,hypervisor=off -m 256 \
  -nodefaults -display none -monitor stdio -serial none -nic none \
  -device VGA -device secondary-vga,id=other \
  -drive if=pflash,format=raw,readonly=on,file=CODE \
  -drive if=pflash,format=raw,snapshot=on,file=VARS \
  -drive if=none,id=usb,readonly=on,format=raw,file=build/x86/display/positron.img \
  -device qemu-xhci -device usb-storage,drive=usb
```

The recorded run used `-qmp stdio` in place of `-monitor stdio`. After
`qmp_capabilities`, issue `screendump` with a PNG filename and format
`png` for the default output. Repeat with device `other` and head 0.
Both captures showed PASS, result 43, 1280 × 800 and two framebuffers.
Both PNGs had SHA-256
`8309b44e4456338936555f366759e2ef4972e373898d283fe55caf9daa2d4f7a`.
A single VGA device also passed with one framebuffer.

This establishes CPU drawing after the firmware handoff on two emulated
adapters. Predator firmware exposure, HDMI power-up, physical unplug and
independent NVIDIA mode setting remain unverified.
