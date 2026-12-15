"""Check the x86 launch boundary and witness without requiring a hypervisor."""
import unittest
from unittest.mock import patch

from harness import x86_boot as boot

NONCE = 0x0a0d00feff010203
TRACE = b"""POSITRON X64 1
EXIT 0000000000000001 0000000000000010
GATE 0000000000001000
USER 000000000000002a
FAULT 0000000000000005 0000000000001000
TIMER 000000000000001b
RESUME 000000000000002b
CONTROL 0a0d00feff010203
HALT PASS
"""


class TestX86Boot(unittest.TestCase):
    def test_usb_and_firmware_use_local_files_only(self):
        for mode, cpu in [("kvm", "host"), ("tcg", "max")]:
            args = boot._argv(mode)
            self.assertIn("-nodefaults", args)
            self.assertIn("-no-reboot", args)
            self.assertEqual(args[args.index("-nic")+1], "none")
            self.assertEqual(args[args.index("-accel")+1], mode)
            self.assertEqual(args[args.index("-cpu")+1], cpu)
            self.assertEqual(args[args.index("-machine")+1],
                             "q35,kernel-irqchip=split" if mode == "kvm" else "q35")
            self.assertIn("qemu-xhci,id=xhci", args)
            self.assertIn("usb-storage,bus=xhci.0,drive=stick,removable=on,bootindex=1", args)
            self.assertEqual([args[i+1] for i, a in enumerate(args) if a == "-drive"], [
                "if=pflash,unit=0,format=raw,readonly=on,file=code.fd",
                "if=pflash,unit=1,format=raw,file=vars.fd",
                "if=none,id=stick,format=raw,readonly=on,file=usb.img"])

    def test_refuse_invalid_media_or_options_before_launch(self):
        with patch.object(boot.subprocess, "Popen") as spawn:
            for options in (dict(accel="tcg:kvm"), dict(timeout=0), dict(timeout=float("nan")), {}):
                with self.assertRaises(ValueError):
                    boot.run(b"bad image", **options)
            spawn.assert_not_called()

    def test_partial_records_cannot_signal_success(self):
        prefix = TRACE.split(b"CONTROL")[0]
        self.assertEqual(len(boot._trace(prefix[:-1], None)), 6)
        self.assertEqual(len(boot._trace(prefix, None)), 7)
        self.assertEqual(len(boot._trace(TRACE[:-1], NONCE)), 8)
        self.assertEqual(boot._trace(TRACE, NONCE), TRACE.decode().splitlines())

    def test_reject_premature_stale_or_duplicated_response(self):
        for data, challenge in [(TRACE, None), (TRACE, NONCE+1), (TRACE+TRACE, NONCE),
                                (TRACE+b"FAIL", NONCE), (TRACE.split(b"USER")[0]+b"FAIL\n", None)]:
            with self.assertRaises(ValueError):
                boot._trace(data, challenge)

    def test_require_order_and_checked_machine_values(self):
        with self.assertRaisesRegex(ValueError, "fault address"):
            boot._trace(TRACE.replace(b"1000", b"2000", 1), NONCE)
        for old, new in ((b"1000", b"1001"), (b"0010\n", b"0000\n"),
                         (b"002a", b"002b"), (b"0005", b"0004"), (b"001b", b"0008"),
                         (b"002b", b"0000"), (b"USER", b"TIMER"), (b"HALT PASS", b"HALT")):
            with self.assertRaises(ValueError):
                boot._trace(TRACE.replace(old, new), NONCE)

    def test_screen_requires_complete_nonblank_rgb_data(self):
        header = b"P6\n640 480\n255\n"
        pixels = bytearray(640*480*3)
        blank = header + pixels

        def dot(x, y, color):
            offset = 3 * ((y+32)*640 + x+16)
            pixels[offset:offset+3] = bytes.fromhex(color)

        font = {symbol: rows for rows, symbol in boot.GLYPHS.items()}
        for x, y, text, size, color in [(0, 47, "PASS", 6, "60e6ad"),
                                        (418, 101, f"{NONCE:016X}", 2, "91aabf")]:
            for i, char in enumerate(text):
                for r, row in enumerate(font[char]):
                    for c in range(5):
                        if row & (16 >> c):
                            dot(x+size*(6*i+c), y+size*r, color)
        for i in range(6):
            dot(408+37*i, 79, "60e6ad")
        ppm = header + pixels
        self.assertEqual(boot._screen(ppm, NONCE)["displayed"], f"{NONCE:016x}")
        with self.assertRaises(ValueError):
            boot._screen(ppm, NONCE + 1)
        dot(408, 79, "000000")
        for data in [b"", blank, ppm[1:], ppm[:-1], ppm+b"x", header + pixels]:
            with self.assertRaises(ValueError):
                boot._screen(data, NONCE)
