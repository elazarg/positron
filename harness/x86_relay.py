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
from harness.x86_operator import (
    COMPLETED, OPS, PORT, STATES, check, code, expected, pairing_key, parked, request, user_error,
)
from tools import build_x86, x86_media


def parse(data):
    if not re.fullmatch(rb"@[0-9a-f]{12}[0-8][0-8][0-9a-f]{16}(?::[0-9]+)?\n", data):
        raise ValueError("Invalid UART record")
    state = dict(session=data[1:9].decode(), next=int(data[9:13],16),
                 last=OPS[int(data[13:14])], state=STATES[int(data[14:15])],
                 value=int(data[15:31],16))
    if data[31:32] == b":":
        state["program"] = program.decode(data[32:-1].decode())
    return check(state)


LINGER = 30  # seconds a parked relay keeps answering when nobody confirmed the final result
RECEIPT = ("session", "sequence", "command", "outcome", "reply", "acknowledgement", "missing")


class Journal:
    """Receipts on disk, so a later relay process can read what an earlier one did.

    One JSON object per line. Each call returns only after the line is
    flushed and synced: the relay writes its intent here before the first
    byte of a command reaches the gate, so a relay killed at any later point
    leaves a record that the command may have been sent.
    """

    def __init__(self, path):
        self.path = Path(path)
        if not self.path.exists():
            self.path.touch(mode=0o600)
            if hasattr(os, "O_DIRECTORY"):
                fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)

    def __call__(self, record):
        line = json.dumps(record, separators=(",", ":")).encode() + b"\n"
        with self.path.open("a+b") as stream:
            if stream.seek(0, os.SEEK_END):
                stream.seek(-1, os.SEEK_END)
                if stream.read(1) != b"\n":
                    # Preserve the fragment for inspection. Even a complete
                    # JSON value without its terminating LF must stay damaged.
                    line = b" [torn]\n" + line
            stream.write(line)
            stream.flush()
            os.fsync(stream.fileno())

    def close(self):
        """Nothing is held open between lines."""

    @staticmethod
    def load(path):
        """Return the complete lines and whether a damaged or unfinished line was skipped."""
        records, damaged = [], False
        try:
            raw = Path(path).read_bytes()
        except FileNotFoundError:
            return records, damaged
        lines = raw.split(b"\n")
        damaged = bool(lines.pop())  # never apply a record without its terminating LF
        for line in lines:
            if not line:
                continue
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                damaged = True   # a relay killed while writing leaves at most its last line unfinished
                continue
            if isinstance(record, dict):
                records.append(record)
            else:
                damaged = True
        return records, damaged


class Ledger:
    """One receipt for every command sent to the gate in this boot, by sequence.

    A receipt separates what was asked, what the gate answered and how far the
    acknowledgement to the controller got. `missing` names each piece of
    evidence that could not be obtained or recorded.

    Without `durable` the receipts live in this process and end with it. With
    it, the intent is on disk before dispatch and the finished receipt after,
    and `restore` plus `reconcile` let a successor process continue: see
    `reconcile` for what a successor can and cannot establish.
    """

    def __init__(self, session, journal=None, *, durable=None, name=None):
        self.session = session
        self.records = {}
        self.journal = journal
        self.durable = durable
        self.name = name
        self.attempts = []      # commands that were dispatched and are known not to have been applied
        self.predicted = {}     # sequence -> the state the relay expected, for a successor to compare
        self.extra = {}         # sequence -> whatever else the dispatching relay journaled with its intent
        self.damaged = False    # the durable journal had a line that could not be read

    def _write(self, kind, record, **extra):
        self.durable(dict(type=kind, relay=self.name, t=time.monotonic(), **record, **extra))

    def dispatch(self, sequence, command, predicted=None, **extra):
        """Open a receipt. With a durable journal, a failed write refuses the command before dispatch."""
        if self.open():
            raise RuntimeError("An earlier command is unresolved. Not sending more work")
        record = dict(session=self.session, sequence=sequence, command=command, outcome="unknown",
                      reply=None, acknowledgement="not sent", missing=[])
        if self.durable:
            self._write("intent", record, predicted=predicted, **extra)
        self.records[sequence] = record
        self.predicted[sequence] = predicted
        self.extra[sequence] = extra
        return record

    @staticmethod
    def note(record, what, exc):
        record["missing"].append(f"{what}: {type(exc).__name__}: {exc}"[:200])

    def finish(self, record, **extra):
        """Put the receipt as it now stands on disk. Failure is a gap named in the receipt."""
        if self.durable:
            try:
                self._write("receipt", record, **extra)
            except Exception as exc:
                self.note(record, "durable journal", exc)
        if record["outcome"] in ("rejected", "withdrawn") and self.records.get(record["sequence"]) is record:
            # Known not applied. The gate still expects this sequence number.
            del self.records[record["sequence"]]
            self.attempts.append(record)

    def publish(self, record):
        """Hand a finished receipt to the local journal. Its failure is a gap, not a disconnect."""
        if self.journal:
            try:
                self.journal(json.loads(json.dumps(record)))
            except Exception as exc:
                self.note(record, "journal", exc)
        if self.durable:
            self.finish(record)

    @classmethod
    def restore(cls, session, lines, *, damaged=False, **options):
        """Rebuild the receipts of this boot from journal lines. Other boots are not this ledger's."""
        ledger = cls(session, **options)
        ledger.damaged = damaged
        for line in lines:
            if line.get("type") not in ("intent", "receipt") or line.get("session") != session:
                continue
            record = {name: line.get(name) for name in RECEIPT}
            sequence = record["sequence"]
            if line["type"] == "intent":
                ledger.predicted[sequence] = line.get("predicted")
                ledger.extra[sequence] = {k: v for k, v in line.items()
                                          if k not in (*RECEIPT, "type", "relay", "t", "predicted")}
                ledger.records[sequence] = record
            elif record["outcome"] in ("rejected", "withdrawn"):
                ledger.records.pop(sequence, None)
                ledger.attempts.append(record)
            else:
                ledger.records[sequence] = record
        return ledger

    def outcome(self, sequence, state, fields=None):
        predicted = self.predicted[sequence]
        if state == predicted or (fields and all(k in state and k in predicted and state[k] == predicted[k]
                                                for k in fields)):
            return "committed"
        if user_error(predicted, self.extra[sequence].get("previous_value"), state):
            return "faulted"
        return "diverged"

    def reconcile(self, state, fields=None):
        """Settle receipts a dead relay left open, against a state just read from the gate.

        Call this only with a reading taken after everything the earlier
        relay sent has been consumed by the gate. NEXT then decides:

        * NEXT is still the receipt's sequence. The gate accepted nothing
          for it, so the command was not applied: `withdrawn`.
        * NEXT is one more and the state equals the journaled prediction.
          The command was applied: `committed`, with the successor's own
          reading as the reply and a note that the original reply was lost.
        * A user execution error with matching identity and the journaled
          prior value is `faulted`. Another changed result is `diverged`.
        * Anything else, or no journaled prediction: the receipt stays
          `unknown` and blocks further commands, with the reason added.

        Returns one line per receipt it looked at.
        """
        resolved = []
        for record in self.open():
            sequence, predicted = record["sequence"], self.predicted.get(record["sequence"])
            how = None
            if record["outcome"] != "unknown":
                continue   # an earlier relay already recorded a divergence
            if state["next"] == sequence:
                record["outcome"] = "withdrawn"
                how = "NEXT did not advance"
            elif state["next"] == sequence + 1 and predicted:
                record["outcome"] = self.outcome(sequence, state, fields)
                record["reply"] = dict(state)
                record["missing"].append("gate reply: lost with the earlier relay. This state was read back by its successor")
                how = "NEXT advanced by one and " + {
                    "committed": "the state matches the prediction",
                    "faulted": "execution stopped with a user error and the old value",
                    "diverged": "the state differs from the prediction",
                }[record["outcome"]]
            else:
                why = f"NEXT is {state['next']}" + ("" if predicted else " and no prediction was journaled")
                record["missing"].append(f"successor: cannot settle sequence {sequence}. {why}")
                how = why
            resolved.append(dict(sequence=sequence, command=record["command"], outcome=record["outcome"], how=how))
            if record["outcome"] != "unknown":
                self.finish(record, settled_by=self.name)
        return resolved

    def gaps_before(self, upto):
        """Sequences below `upto` without a known gate result."""
        return [n for n in range(1, upto) if self.records.get(n, {}).get("outcome") not in COMPLETED]

    def open(self):
        """Commands whose effect on the gate is not established."""
        return [record for record in self.records.values() if record["outcome"] not in COMPLETED]

    def gaps(self):
        """Receipts with any missing evidence, including an unsent acknowledgement."""
        return [record for record in self.records.values()
                if record["outcome"] not in COMPLETED or record["missing"] or record["acknowledgement"] == "not sent"]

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
        if record is None and session == self.session:
            # The newest attempt that is known not to have been applied.
            record = next((r for r in reversed(self.attempts) if r["sequence"] == sequence), None)
        if record:
            return dict(record="found", receipt=record)
        if session != self.session:
            reason = "This relay serves a different session. Receipts end with the boot that made them"
        elif sequence >= state["next"]:
            reason = f"No command has been sent with this sequence. NEXT is {state['next']}"
        else:
            reason = "This sequence was used and no receipt for it reached this relay's records"
        return dict(record="none", session=session, sequence=sequence, reason=reason)

    def confirm(self, message):
        _, _, record = self._query(message, "confirm")
        if record and record["outcome"] in COMPLETED:
            record["acknowledgement"] = "confirmed"
            if self.durable:
                self.finish(record)


class Gate:
    timeout = 5  # seconds to wait for one UART record

    def __init__(self, port, *, durable=None, name=None):
        self.port = port
        self.buffer = b""
        self.state = self.read(20, boot=True)
        initial = dict(session=self.state["session"], next=1, state="ready", last="boot", value=43)
        if self.state != initial:
            raise ValueError("Missing initial state")
        self.ledger = Ledger(self.state["session"], durable=durable, name=name)
        self.resolved = []

    @classmethod
    def attach(cls, port, lines=(), *, damaged=False, durable=None, name=None, patience=20):
        """Take over a gate that is already running, from its UART and an earlier relay's journal.

        The gate consumes its UART in order. `?` makes it drop any unfinished
        code and report, so the reply to a `?` sent now comes after the
        result of anything an earlier relay sent. A result the earlier relay
        never read may arrive first, so ask again after the first answer and
        keep the last one: every answer describes the state after everything
        earlier was consumed. A gate that is still booting discards input,
        so the question is repeated each second.

        A parked or stopped gate answers nothing. After `patience` seconds
        this raises, and every receipt the journal left open stays unknown.
        """
        gate = cls.__new__(cls)
        gate.port, gate.buffer = port, b""
        deadline = time.monotonic() + patience
        while True:
            port.sendall(b"?")
            try:
                gate.read(min(1, patience), boot=True)
                break
            except TimeoutError:
                if time.monotonic() >= deadline:
                    raise
        port.sendall(b"?")
        gate.state = gate.read(boot=True)
        try:
            while True:       # answers to questions asked while it booted, or after a stale result
                gate.state = gate.read(.3, boot=True)
        except TimeoutError:
            pass
        gate.ledger = Ledger.restore(gate.state["session"], lines, damaged=damaged, durable=durable, name=name)
        gate.resolved = gate.ledger.reconcile(gate.state)
        return gate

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
        record = self.ledger.dispatch(self.state["next"], text, after, previous_value=self.state["value"])
        try:
            self.port.sendall(b"!" + digits.encode() + b"\n")
            observed = self.read()
        except (OSError, ValueError) as exc:
            # The gate may have run it. Only a fresh observation can tell.
            self.ledger.note(record, "gate reply", exc)
            raise
        record["reply"] = observed
        record["outcome"] = self.ledger.outcome(record["sequence"], observed)
        self.ledger.finish(record)
        if record["outcome"] == "diverged":
            raise RuntimeError("Gate diverged from prediction")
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
    if not parked(gate.state):
        # A parked gate has halted and answers nothing. Its last record is final.
        try:
            gate.confirm()
        except (OSError, ValueError) as exc:
            raise RuntimeError("Gate state unavailable") from exc
    channel.send(gate.state)
    while True:
        patience = 120
        if parked(gate.state):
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
            if record and record["outcome"] not in COMPLETED:
                ledger.publish(record)
                try:
                    channel.send(dict(record="found", receipt=record))
                except (OSError, ValueError):
                    pass
            if isinstance(exc, RuntimeError):
                raise
            raise RuntimeError("Lost gate response. Stopping without retry") from exc
        # The gate consumed this sequence. Preserve its result even if delivery fails.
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
            if parked(gate.state) and (gate.ledger.settled() or time.monotonic() >= deadline()):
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
    if newest and newest["reply"] and parked(newest["reply"]) and newest["acknowledgement"] == "sent":
        lines.append(f"NEXT {newest['sequence']} {newest['command']}: final result sent, not confirmed by a controller")
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1", help="explicit local interface IPv4")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    parser.add_argument("--bundle", type=Path, help="trusted local copy of the USB runtime")
    parser.add_argument("--attach", type=Path, metavar="DIRECTORY",
                        help="serve a machine started with `python3 -m harness.x86_host start DIRECTORY --uart`. "
                             "It keeps running when this relay stops")
    parser.add_argument("--journal", type=Path, help="receipts on disk for the next relay. Required with --attach")
    keys = parser.add_mutually_exclusive_group(required=True)
    keys.add_argument("--key", type=Path)
    keys.add_argument("--pair", action="store_true", help="display a fresh secret only on the local terminal")
    args = parser.parse_args(argv)
    if bool(args.attach) != bool(args.journal) or (args.attach and args.bundle):
        parser.error("--attach needs --journal and no --bundle")
    try:
        if args.key:
            key = lan.load_key(args.key)
        else:
            if not sys.stderr.isatty():
                parser.error("Pairing needs a private terminal")
            secret = secrets.token_hex(16)
            key = pairing_key(secret)
        if args.attach:
            bundle = image = None
        elif args.bundle:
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
            if parked(state):
                print(f"Parked. Answering receipt queries until a controller confirms, at most {LINGER} s.",
                      file=sys.stderr)

        def journal(record):
            # The state line above already shows a complete command.
            if record["outcome"] != "committed" or record["missing"] or record["acknowledgement"] == "not sent":
                print(json.dumps(dict(receipt=record)), flush=True)

        @contextmanager
        def attached():
            """A running machine and the journal of whoever served it before."""
            from harness import x86_host
            lines, damaged = Journal.load(args.journal)
            with x86_host.serial(args.attach) as port:
                try:
                    gate = Gate.attach(port, lines, damaged=damaged, durable=Journal(args.journal),
                                       name=f"relay-{os.getpid()}")
                except TimeoutError:
                    # Parked or stopped. Nothing here can say what the open commands did.
                    for line in lines:
                        if line.get("type") == "intent" and not any(
                                other.get("type") == "receipt" and other.get("sequence") == line["sequence"]
                                and other.get("session") == line["session"] for other in lines):
                            print(f"Receipt. NEXT {line['sequence']} {line['command']}: gate outcome unknown; "
                                  "the gate does not answer", file=sys.stderr)
                    raise RuntimeError("The gate does not answer. It is parked or stopped") from None
                for item in gate.resolved:
                    print(f"Receipt. NEXT {item['sequence']} {item['command']}: {item['outcome']} "
                          f"({item['how']}), settled from the earlier relay's journal", file=sys.stderr)
                yield gate

        ledger = None
        interrupted = False
        try:
            with (attached() if args.attach else machine(image, args.accel, bundle=bundle)) as gate, \
                    lan.listen(args.bind, args.port) as listener:
                ledger = gate.ledger
                ledger.journal = journal
                observe(gate.state)
                address, port = listener.getsockname()
                print(f"Operator ready on {address} port {port}. "
                      + ("The virtual machine keeps running when this relay stops." if args.attach
                         else "Ctrl-C stops this virtual machine."), flush=True)
                if args.pair:
                    print("Private pairing code", "-".join(secret[i:i+4] for i in range(0,32,4)), file=sys.stderr)
                serve(listener, key, gate, observe)
        except KeyboardInterrupt:
            interrupted = True
        finally:
            # Without --attach receipts end with this process. Say what they could not establish.
            problems = report(ledger) if ledger else []
            for line in problems:
                print("Receipt.", line, file=sys.stderr)
        if problems:
            parser.exit(1, "Relay stopped with incomplete receipts.\n")
        if interrupted:
            parser.exit(130, "Relay interrupted.\n")
    except KeyboardInterrupt:
        parser.exit(130, "Relay interrupted.\n")
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Relay stopped. {exc}\n")


if __name__ == "__main__":
    main()
