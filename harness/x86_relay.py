"""Relay a small x86 gate vocabulary to one authenticated controller at a time."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time

from harness import x86_boot, x86_lan as lan, x86_program as program
from harness.x86_operator import OPS, STATES, PORT, check, code, expected, pairing_key, request
from tools import build_x86, x86_media


def parse(data):
    if not re.fullmatch(rb"@[0-9a-f]{12}[0-8][0-6][0-9a-f]{16}(?::[0-9]+)?\n", data):
        raise ValueError("Invalid UART record")
    state = dict(session=data[1:9].decode(), next=int(data[9:13],16),
                 last=OPS[int(data[13:14])], state=STATES[int(data[14:15])],
                 value=int(data[15:31],16))
    if data[31:32] == b":":
        state["program"] = program.decode(data[32:-1].decode())
    return check(state)


class Gate:
    def __init__(self, port):
        self.port = port
        self.buffer = b""
        self.state = self.read(20, boot=True)
        initial = dict(session=self.state["session"], next=1, state="ready", last="boot", value=43)
        if self.state != initial:
            raise ValueError("Missing initial state")

    def read(self, seconds=5, boot=False):
        deadline = time.monotonic()+seconds
        budget = 65536 if boot else 33 + 2*program.LIMIT
        while True:
            if b"\n" in self.buffer:
                record, self.buffer = self.buffer.split(b"\n", 1)
                if boot and not record.startswith(b"@"):
                    continue  # OVMF serial console
                return parse(record + b"\n")
            left = deadline-time.monotonic()
            if left <= 0 or not budget:
                raise TimeoutError("Gate response missing or too long")
            self.port.settimeout(left)
            part = self.port.recv(min(4096, budget))
            if not part:
                raise ConnectionError("Gate stopped")
            budget -= len(part)
            self.buffer += part

    def submit(self, text):
        after = expected(self.state, text)
        digits = code(self.state["session"], self.state["next"], text)
        self.port.sendall(b"!" + digits.encode() + b"\n")
        observed = self.read()
        if observed != after:
            raise RuntimeError("Gate diverged from prediction")
        self.state = observed

    def confirm(self):
        self.port.sendall(b"?")
        if self.read() != self.state:
            raise RuntimeError("Gate changed outside this relay")


@contextmanager
def machine(image, accel="tcg", *, keyboard=False, bundle=None, radio=None):
    """Boot only the provided verified media, with no network or host drive."""
    x86_media.verify(image)
    args = x86_boot._argv(accel, standalone=keyboard)
    ovmf = x86_boot.OVMF
    if bundle is not None:
        ovmf = bundle / "firmware"
        args[:1] = [str(bundle/"lib/ld-linux-x86-64.so.2"), "--library-path", str(bundle/"lib"),
                    str(bundle/"qemu-system-x86_64"), "-L", str(ovmf)]
    if sys.platform == "linux":
        helper = Path(__file__).resolve().parent / "rig/with_parent.py"
        args = [sys.executable, str(helper), str(os.getpid()), *args]
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        work = Path(tmp)
        if radio is None:
            (work/"usb.img").write_bytes(image)
        else:
            # Optional keyboard bench only. Expose a fresh virtual FAT copy
            # of three known files, never the caller's directory or device.
            if not keyboard:
                raise ValueError("Radio fixture requires standalone mode")
            app = work/"stick"/x86_media.PATH
            app.parent.mkdir(parents=True)
            app.write_bytes(x86_media._read_loader(image))
            target = work/"stick/EFI/POSITRON"
            target.mkdir()
            for name in ("WIFI.UC", "WIFI.PNV"):
                with (radio/name).open("rb") as src:
                    (target/name).write_bytes(src.read(2*1024*1024))
            args = [arg.replace("file=usb.img", "file=fat:stick") for arg in args]
        for name in ("code", "vars"):
            data = (ovmf/f"OVMF_{name.upper()}_4M.fd").read_bytes()
            (work/f"{name}.fd").write_bytes(data)
        if not keyboard:
            serial = stack.enter_context(socket.socket(socket.AF_UNIX))
            serial.bind(str(work/"port.sock"))
            serial.settimeout(10)
            serial.listen(1)
        proc = subprocess.Popen(args, cwd=work, stdout=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        try:
            if keyboard:
                yield work
            else:
                port, _ = serial.accept()
                yield Gate(stack.enter_context(port))
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def serve(listener, key, gate, observe=None, stop=None):
    """A lost controller cannot roll back guest state or implicitly retry work.

    Peers authenticate in the background, each against its own three-second
    deadline, so a silent connection never holds up the controller.
    """
    with lan.Acceptor(listener, key, 3) as door:
        while gate.state["state"] != "parked" and not (stop and stop.is_set()):
            try:
                with door.get(.25) as channel:
                    try:
                        gate.confirm()
                    except (OSError, ValueError) as exc:
                        raise RuntimeError("Gate state unavailable") from exc
                    channel.send(gate.state)
                    channel.set_timeout(120)
                    while gate.state["state"] != "parked":
                        decision = channel.recv()
                        text = decision.get("command")
                        if type(decision.get("next")) is not int or decision != request(gate.state, text):
                            raise ValueError("Stale or invalid decision")
                        try:
                            gate.submit(text)
                        except (OSError, ValueError) as exc:
                            raise RuntimeError("Lost gate response. Stopping without retry") from exc
                        if observe:
                            observe(gate.state)
                        channel.send(gate.state)
            except (OSError, ValueError):
                # Only transport and proposal errors are recoverable here.
                continue


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1", help="explicit local interface IPv4")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    parser.add_argument("--bundle", type=Path, help="trusted local copy of the USB runtime")
    keys = parser.add_mutually_exclusive_group(required=True)
    keys.add_argument("--key", type=Path)
    keys.add_argument("--pair", action="store_true", help="display a fresh secret only on the local terminal")
    args = parser.parse_args(argv)
    try:
        if args.key:
            key = lan.load_key(args.key)
        else:
            if not sys.stderr.isatty():
                parser.error("Pairing needs a private terminal")
            secret = secrets.token_hex(16)
            key = pairing_key(secret)
        if args.bundle:
            from hashlib import sha256
            bundle = args.bundle.resolve()
            image = x86_media.build((bundle/"operator.efi").read_bytes())
            if sha256(image).hexdigest() != (bundle/"image.sha256").read_text().strip():
                raise ValueError("Wrong operator image")
        else:
            bundle = None
            image = build_x86.verified_image(link=True)

        def observe(state):
            print(json.dumps(state), flush=True)

        with machine(image, args.accel, bundle=bundle) as gate, lan.listen(args.bind, args.port) as listener:
            observe(gate.state)
            address, port = listener.getsockname()
            print(f"Operator ready on {address} port {port}. Ctrl-C stops this virtual machine.", flush=True)
            if args.pair:
                print("Private pairing code", "-".join(secret[i:i+4] for i in range(0,32,4)), file=sys.stderr)
            serve(listener, key, gate, observe)
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Relay stopped. {exc}\n")


if __name__ == "__main__":
    main()
