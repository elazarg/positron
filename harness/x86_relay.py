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


LINGER = 30  # seconds a parked relay keeps answering when nobody confirmed the final result


class Ledger:
    """One receipt for every command sent to the gate in this boot, by sequence.

    A receipt separates what was asked, what the gate answered and how far the
    acknowledgement to the controller got. `missing` names each piece of
    evidence that could not be obtained or recorded. Receipts live in this
    process. The relay owns the virtual machine, so both end together.
    """

    def __init__(self, session, journal=None):
        self.session = session
        self.records = {}
        self.journal = journal

    def dispatch(self, sequence, command):
        if self.open():
            raise RuntimeError("An earlier command is unresolved. Not sending more work")
        record = dict(session=self.session, sequence=sequence, command=command, outcome="unknown",
                      reply=None, acknowledgement="not sent", missing=[])
        self.records[sequence] = record
        return record

    @staticmethod
    def note(record, what, exc):
        record["missing"].append(f"{what}: {type(exc).__name__}: {exc}"[:200])

    def publish(self, record):
        """Hand a finished receipt to the local journal. Its failure is a gap, not a disconnect."""
        if self.journal:
            try:
                self.journal(json.loads(json.dumps(record)))
            except Exception as exc:
                self.note(record, "journal", exc)

    def open(self):
        """Commands whose effect on the gate is not established."""
        return [record for record in self.records.values() if record["outcome"] != "committed"]

    def gaps(self):
        """Receipts with any missing evidence, including an unsent acknowledgement."""
        return [record for record in self.records.values()
                if record["outcome"] != "committed" or record["missing"] or record["acknowledgement"] == "not sent"]

    def settled(self):
        """True when a controller confirmed the newest command, or there is none."""
        newest = self.records.get(max(self.records, default=0))
        return newest is None or newest["acknowledgement"] == "confirmed"

    def _query(self, message, kind):
        session, sequence = message.get("session"), message.get(kind)
        if (set(message) != {"session", kind} or not isinstance(session, str)
                or type(sequence) is not int or not 1 <= sequence <= 9999):
            raise ValueError("Invalid receipt request")
        return session, sequence, self.records.get(sequence) if session == self.session else None

    def answer(self, message, state):
        """Reply to "what happened to sequence N". Absence is stated, with the reason."""
        session, sequence, record = self._query(message, "receipt")
        if record:
            return dict(record="found", receipt=record)
        if session != self.session:
            reason = "This relay serves a different session. Receipts end with the relay that made them"
        elif sequence >= state["next"]:
            reason = f"No command has been sent with this sequence. NEXT is {state['next']}"
        else:
            reason = "This sequence was used before this relay started keeping receipts"
        return dict(record="none", session=session, sequence=sequence, reason=reason)

    def confirm(self, message):
        _, _, record = self._query(message, "confirm")
        if record and record["outcome"] == "committed":
            record["acknowledgement"] = "confirmed"


class Gate:
    timeout = 5  # seconds to wait for one UART record

    def __init__(self, port):
        self.port = port
        self.buffer = b""
        self.state = self.read(20, boot=True)
        initial = dict(session=self.state["session"], next=1, state="ready", last="boot", value=43)
        if self.state != initial:
            raise ValueError("Missing initial state")
        self.ledger = Ledger(self.state["session"])

    def read(self, seconds=None, boot=False):
        deadline = time.monotonic()+(seconds or self.timeout)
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
        """Send one command once. Whatever happens next is in its receipt."""
        after = expected(self.state, text)
        digits = code(self.state["session"], self.state["next"], text)
        record = self.ledger.dispatch(self.state["next"], text)
        try:
            self.port.sendall(b"!" + digits.encode() + b"\n")
            observed = self.read()
        except (OSError, ValueError) as exc:
            # The gate may have run it. Only a fresh observation can tell.
            self.ledger.note(record, "gate reply", exc)
            raise
        record["reply"] = observed
        if observed != after:
            record["outcome"] = "diverged"
            raise RuntimeError("Gate diverged from prediction")
        record["outcome"] = "committed"
        self.state = observed
        return record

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


def _converse(channel, gate, observe, deadline):
    """Serve one authenticated controller until it leaves or the relay is done."""
    ledger = gate.ledger
    if gate.state["state"] != "parked":
        # A parked gate has halted and answers nothing. Its last record is final.
        try:
            gate.confirm()
        except (OSError, ValueError) as exc:
            raise RuntimeError("Gate state unavailable") from exc
    channel.send(gate.state)
    while True:
        patience = 120
        if gate.state["state"] == "parked":
            if ledger.settled():
                return
            patience = min(patience, deadline() - time.monotonic())
            if patience <= 0:
                return
        channel.set_timeout(patience)
        message = channel.recv()
        if "receipt" in message:
            channel.send(ledger.answer(message, gate.state))
            continue
        if "confirm" in message:
            ledger.confirm(message)
            continue
        text = message.get("command")
        if type(message.get("next")) is not int or message != request(gate.state, text):
            raise ValueError("Stale or invalid decision")
        sequence = gate.state["next"]
        try:
            record = gate.submit(text)
        except (OSError, ValueError, RuntimeError) as exc:
            record = ledger.records.get(sequence)
            if record and record["outcome"] != "committed":
                ledger.publish(record)
                try:
                    channel.send(dict(record="found", receipt=record))
                except (OSError, ValueError):
                    pass
            if isinstance(exc, RuntimeError):
                raise
            raise RuntimeError("Lost gate response. Stopping without retry") from exc
        # The command is committed. Nothing below may hide that or undo it.
        if observe:
            try:
                observe(gate.state)
            except Exception as exc:
                ledger.note(record, "observer", exc)
        try:
            channel.send(gate.state)
        except (OSError, ValueError) as exc:
            ledger.note(record, "acknowledgement", exc)
            raise
        else:
            record["acknowledgement"] = "sent"
        finally:
            ledger.publish(record)


def serve(listener, key, gate, observe=None, stop=None, *, linger=LINGER):
    """A lost controller cannot roll back guest state or implicitly retry work.

    Peers authenticate in the background, each against its own three-second
    deadline, so a silent connection never holds up the controller.

    Every command gets a receipt in `gate.ledger` before it is sent, and a
    controller can ask for it by sequence at any time. After a command is
    committed the relay continues as follows.

    * The local observer fails. The gap goes in the receipt, the result is
      still sent and service continues.
    * The result cannot be sent. The receipt says so and the next connection
      can read it. The command is never sent again.
    * The gate does not answer, or answers something else. The receipt is
      published and offered to the controller, then the relay stops.
    * The gate parks. The relay answers receipt queries until a controller
      confirms the final result or `linger` seconds pass.

    Returns the ledger. Check `gaps()` before calling the run complete.
    """
    parked_until = []

    def deadline():
        if not parked_until:
            parked_until.append(time.monotonic() + linger)
        return parked_until[0]

    with lan.Acceptor(listener, key, 3) as door:
        while not (stop and stop.is_set()):
            if gate.state["state"] == "parked" and (gate.ledger.settled() or time.monotonic() >= deadline()):
                break
            try:
                with door.get(.25) as channel:
                    _converse(channel, gate, observe, deadline)
            except (OSError, ValueError):
                # Only transport and proposal errors are recoverable here.
                continue
    return gate.ledger


def report(ledger):
    """Lines for the local operator about every receipt that is not complete."""
    lines = []
    for record in ledger.gaps():
        what = [f"gate outcome {record['outcome']}"] if record["outcome"] != "committed" else []
        if record["acknowledgement"] == "not sent":
            what.append("result not sent to the controller")
        lines.append(f"NEXT {record['sequence']} {record['command']}: " + "; ".join(what + record["missing"]))
    newest = ledger.records.get(max(ledger.records, default=0))
    if newest and newest["reply"] and newest["reply"]["state"] == "parked" and newest["acknowledgement"] == "sent":
        lines.append(f"NEXT {newest['sequence']} {newest['command']}: final result sent, not confirmed by a controller")
    return lines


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
            if state["state"] == "parked":
                print(f"Parked. Answering receipt queries until a controller confirms, at most {LINGER} s.",
                      file=sys.stderr)

        def journal(record):
            # The state line above already shows a complete command.
            if record["outcome"] != "committed" or record["missing"] or record["acknowledgement"] == "not sent":
                print(json.dumps(dict(receipt=record)), flush=True)

        ledger = None
        try:
            with machine(image, args.accel, bundle=bundle) as gate, lan.listen(args.bind, args.port) as listener:
                ledger = gate.ledger
                ledger.journal = journal
                observe(gate.state)
                address, port = listener.getsockname()
                print(f"Operator ready on {address} port {port}. Ctrl-C stops this virtual machine.", flush=True)
                if args.pair:
                    print("Private pairing code", "-".join(secret[i:i+4] for i in range(0,32,4)), file=sys.stderr)
                serve(listener, key, gate, observe)
        finally:
            # Receipts end with this process. Say what they could not establish.
            problems = report(ledger) if ledger else []
            for line in problems:
                print("Receipt.", line, file=sys.stderr)
        if ledger.gaps():
            parser.exit(1, "Relay stopped with incomplete receipts.\n")
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Relay stopped. {exc}\n")


if __name__ == "__main__":
    main()
