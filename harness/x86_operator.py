"""Controller for the x86 operator image. Python standard library only."""
from __future__ import annotations

import argparse
from getpass import getpass
import hashlib
import json
from pathlib import Path
import re
import sys

from harness import x86_lan as lan, x86_program as program

OPS = ("boot", "set", "add", "xor", "fault", "spin", "park", "load", "run")
USER_ERRORS = ("divide-error", "invalid-opcode")
ARITHMETIC = ("set", "add", "xor", "run")
STATES = ("ready", "returned", "fault", "preempted", "parked", "rejected", "loaded", *USER_ERRORS)
PORT = 42861


def action(text):
    if isinstance(text, str) and text.startswith("load "):
        program.evaluate(text[5:], 0)
        return 7, text[5:]
    if not isinstance(text, str) or not re.fullmatch(r"(?:set|add|xor) [0-9]{1,3}|fault|spin|park|run", text):
        raise ValueError("Choose set/add/xor 0..999, fault, spin, park, load PROGRAM or run")
    name, _, num = text.partition(" ")
    return OPS.index(name), int(num or 0)


def code(session, sequence, text):
    if (not isinstance(session, str) or not re.fullmatch("[0-9A-Fa-f]{8}", session)
            or type(sequence) is not int or not 1 <= sequence <= 9999):
        raise ValueError("Use eight session hex digits and NEXT from 1 to 9999")
    op, arg = action(text)
    body = program.encode(arg) if op == 7 else ""
    word = 7000 + len(body)//2 if body else op*1000 + arg
    check_digits = (int(session,16) % 10000 + sequence*7919 + word*3571) % 10000
    for digit in body:
        check_digits = (check_digits * 11 + int(digit)) % 10000
    return f"{word:04d}{body}{check_digits:04d}"


def parked(state):
    """The final NEXT can retain a diagnostic instead of the normal PARKED label."""
    return state["state"] == "parked" or state["next"] == 10000


def user_error(predicted, previous_value, observed):
    """The only alternate result consumes NEXT without publishing a new VALUE."""
    return (type(previous_value) is int and 0 <= previous_value < 2**64
            and predicted.get("last") in ARITHMETIC and observed.get("state") in USER_ERRORS
            and observed == dict(predicted, value=previous_value, state=observed["state"]))


def check(state):
    if (not isinstance(state, dict) or set(state) - {"program"} != {"session", "next", "value", "last", "state"}
            or type(state["value"]) is not int or not 0 <= state["value"] < 2**64
            or state["last"] not in OPS or state["state"] not in STATES
            or (state["state"] in USER_ERRORS and (state["last"] not in ARITHMETIC or state["next"] == 1))):
        raise ValueError("Invalid gate state")
    if "program" in state:
        program.evaluate(state["program"], 0)
    elif state["last"] in ("load", "run") or state["state"] == "loaded":
        raise ValueError("Missing resident program")
    if state["next"] == 10000 and type(state["next"]) is int and state["state"] in ("parked", *USER_ERRORS):
        code(state["session"], 9999, "park")
    else:
        code(state["session"], state["next"], "park")
    return state


def expected(before, text):
    check(before)
    if parked(before):
        raise ValueError("Gate parked")
    op, arg = action(text)
    value = before["value"]
    after = before.copy()
    if op == 7:
        after["program"] = arg
    elif op == 8:
        if "program" not in before:
            raise ValueError("Load a program before running it")
        value = program.evaluate(before["program"], value)
    else:
        value = {1:arg, 2:(value+arg) % (1 << 64), 3:value ^ arg}.get(op, value)
    state = {4:"fault", 5:"preempted", 6:"parked", 7:"loaded"}.get(op, "returned")
    after.update(next=before["next"]+1, last=OPS[op],
                 state="parked" if before["next"] == 9999 else state, value=value)
    return after


def request(before, text):
    expected(before, text)
    return dict(session=before["session"], next=before["next"], command=text)


# `rejected` and `withdrawn` are commands known not to have been applied: the gate refused the
# code, or it never received all of it. `unknown` alone means the effect is not established.
COMPLETED = ("committed", "faulted")
OUTCOMES = (*COMPLETED, "diverged", "unknown", "rejected", "withdrawn")
DELIVERY = ("not sent", "sent", "confirmed")


class Unresolved(ValueError):
    """The relay dispatched a command and has no usable gate reply for it."""

    def __init__(self, receipt):
        super().__init__("The command was dispatched and its result is not established. Do not repeat it")
        self.receipt = receipt


def check_receipt(reply, session, sequence):
    """Validate the relay's answer about one sequence number.

    `record` is "found" with a receipt, or "none" with a reason. A receipt
    names the command, the gate's reply if one arrived, and how far the
    acknowledgement got: "sent" means the relay wrote it to the connection,
    "confirmed" means a controller said it has it. `missing` lists every
    piece of evidence the relay failed to obtain or record.
    """
    if not isinstance(reply, dict) or reply.get("record") not in ("found", "none"):
        raise ValueError("Invalid receipt reply")
    if reply["record"] == "none":
        if (set(reply) != {"record", "session", "sequence", "reason"} or not isinstance(reply["reason"], str)
                or (reply["session"], reply["sequence"]) != (session, sequence)):
            raise ValueError("Invalid receipt reply")
        return reply
    receipt = reply.get("receipt")
    if (set(reply) != {"record", "receipt"} or not isinstance(receipt, dict)
            or set(receipt) != {"session", "sequence", "command", "outcome", "reply", "acknowledgement", "missing"}
            or (receipt["session"], receipt["sequence"]) != (session, sequence)
            or receipt["outcome"] not in OUTCOMES or receipt["acknowledgement"] not in DELIVERY
            or not isinstance(receipt["missing"], list)
            or not all(isinstance(item, str) for item in receipt["missing"])
            or (receipt["outcome"] == "unknown" and receipt["reply"] is not None)
            or (receipt["outcome"] in (*COMPLETED, "diverged") and receipt["reply"] is None)):
        raise ValueError("Invalid receipt")
    action(receipt["command"])
    if receipt["reply"] is not None:
        state = check(receipt["reply"])
        if receipt["outcome"] == "faulted" and (
                state["state"] not in USER_ERRORS or state["last"] != receipt["command"].split()[0]
                or state["session"] != session or state["next"] != sequence + 1):
            raise ValueError("Invalid user fault receipt")
        if receipt["outcome"] == "committed" and state["state"] in USER_ERRORS:
            raise ValueError("User fault reported as success")
    return reply


def inquire(channel, session, sequence):
    """Ask what happened to one sequence number. This never changes the gate."""
    code(session, sequence, "park")
    channel.send(dict(session=session, receipt=sequence))
    return check_receipt(channel.recv(), session, sequence)


def confirm(channel, session, sequence):
    """Tell the relay this controller holds the result of one sequence number."""
    code(session, sequence, "park")
    channel.send(dict(session=session, confirm=sequence))


def transact(channel, before, text):
    channel.send(request(before, text))
    result = channel.recv()
    if isinstance(result, dict) and "record" in result:
        raise Unresolved(check_receipt(result, before["session"], before["next"]).get("receipt"))
    prediction = expected(before, text)
    if check(result) != prediction and not user_error(prediction, before["value"], result):
        raise ValueError("Unexpected result. Read current state before deciding what to do next")
    if parked(result):
        # A parked gate accepts nothing more. The relay keeps answering receipt
        # queries until some controller says it holds the final result.
        try:
            confirm(channel, before["session"], before["next"])
        except OSError:
            pass  # An earlier relay has already gone. A current one waits out its limit.
    return result


def pairing_key(secret):
    clean = secret.strip().replace("-", "").lower()
    if not re.fullmatch("[0-9a-f]{32}", clean):
        raise ValueError("Expected 32 hexadecimal pairing digits")
    return hashlib.sha256(b"positron-x86-v1" + bytes.fromhex(clean)).digest()


def emit(state):
    print(json.dumps(state, separators=(",", ":")), flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    local = modes.add_parser("code", help="compute a code for the physical keyboard")
    local.add_argument("session")
    local.add_argument("sequence", type=int)
    local.add_argument("command", nargs="+")
    link = modes.add_parser("connect", help="connect to a Linux relay on the operator LAN")
    link.add_argument("address")
    link.add_argument("--port", type=int, default=PORT)
    link.add_argument("--key", type=Path, help="shared binary key file, otherwise prompt for pairing")
    group = link.add_mutually_exclusive_group()
    group.add_argument("--command", action="append", help="issue one command, may be repeated")
    group.add_argument("--json", action="store_true", help="read one tagged JSON decision per line")
    group.add_argument("--status", action="store_true")
    group.add_argument("--receipt", type=int, metavar="NEXT",
                       help="ask what happened to the command sent with this NEXT, then exit")
    args = parser.parse_args(argv)
    try:
        if args.mode == "code":
            value = code(args.session, args.sequence, " ".join(args.command).lower())
            print(" ".join(value[i:i+4] for i in range(0, len(value), 4)))
            return
        key = lan.load_key(args.key) if args.key else pairing_key(getpass("Relay pairing code > "))
        with lan.connect(args.address, args.port, key, 10) as ch:
            state = check(ch.recv())
            emit(state)
            if args.status:
                return
            if args.receipt is not None:
                emit(inquire(ch, state["session"], args.receipt))
                return
            if args.command:
                for text in args.command:
                    state = transact(ch, state, text)
                    emit(state)
                return
            if not args.json:
                print("set N | add N | xor N | load PROGRAM | run | fault | spin | park | quit", file=sys.stderr)
            while not parked(state):
                try:
                    raw = input("" if args.json else "operator > ")
                except EOFError:
                    return
                if args.json:
                    decision = json.loads(raw, object_pairs_hook=lan._pairs)
                    if not isinstance(decision, dict) or not isinstance(decision.get("command"), str):
                        raise ValueError("Expected a decision object")
                    text = decision["command"]
                    if type(decision.get("next")) is not int or decision != request(state, text):
                        raise ValueError("Stale or invalid decision")
                else:
                    text = raw.strip().lower()
                    if text == "quit":
                        return
                    try:
                        expected(state, text)
                    except ValueError as exc:
                        print(exc, file=sys.stderr)
                        continue
                state = transact(ch, state, text)
                emit(state)
    except (OSError, ValueError, EOFError) as exc:
        parser.exit(1, f"Connection or decision failed. {exc}. Reconnect and check state before retrying.\n")


if __name__ == "__main__":
    main()
