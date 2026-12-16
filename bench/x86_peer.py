"""Second-computer operator for the x86 boot experiment."""
from __future__ import annotations

import argparse
from getpass import getpass
from ipaddress import IPv4Address
import json
from pathlib import Path
import sys

# In the portable kit, import the protocol from the same zipapp as the CLI.
if __name__ == "__main__" and Path(__file__).with_name("operator.pyz").is_file():
    sys.path.insert(0, str(Path(__file__).resolve().with_name("operator.pyz")))

from harness import x86_lan as lan, x86_operator as op, x86_program as program


def qualify(address, port, key, cases, offers):
    """Preview offers against supplied examples, then check native execution."""
    if (not cases or len(cases) > 64 or
            any(type(x) is not int or not 0 <= x <= 999 or type(y) is not int
                or not 0 <= y <= program.MASK for x, y in cases)):
        raise ValueError("Supply 1..64 cases with inputs 0..999 and unsigned 64-bit outputs")
    if len(dict(cases)) != len(cases):
        raise ValueError("Use each input once")
    report = dict(cases=cases, previews=[], actions=[], decision="unchanged")

    def record(action, state):
        report["actions"].append(dict(action=action, **{k:v for k,v in state.items() if k != "session"}))

    def preview(source):
        values = [program.evaluate(source, x) for x, _ in cases]
        matches = values == [y for _, y in cases]
        report["previews"].append(dict(program=source, outputs=values, matches=matches))
        return matches

    with lan.connect(address, port, key, 10) as ch:
        before = op.check(ch.recv())
        record("observe", before)
        resident = before.get("program")
        if resident and preview(resident):
            choice = resident
        else:
            choice = next((p for p in offers if preview(p)), None)
        if choice is None:
            report["decision"] = "declined"
            return report
        if before["next"] + 2*len(cases) + int(choice != resident) > 9999:
            raise ValueError("Insufficient operations before automatic park")
        observed = before
        if choice != resident:
            update = "load " + choice
            pending = op.request(before, update)
            ch.send(pending)
            # Deliberately disconnect before consuming the receipt.
    if choice != resident:
        with lan.connect(address, port, key, 10) as ch:
            observed = op.check(ch.recv())
            if observed != op.expected(before, update):
                raise RuntimeError("Update unresolved. Reobserve before deciding again.")
            record("read back after disconnect", observed)
            report["decision"] = "replaced" if resident else "installed"
            ch.send(pending)
            try:
                ch.recv()
            except ConnectionError:
                pass
            else:
                raise RuntimeError("Stale replacement was accepted")
    with lan.connect(address, port, key, 10) as ch:
        if ch.recv() != observed:
            raise RuntimeError("Gate changed between verification and exercise")
        report["stale_retry_tested"] = choice != resident
        for x, y in cases:
            for command in (f"set {x}", "run"):
                observed = op.transact(ch, observed, command)
                record(command, observed)
            if observed["value"] != y:
                raise RuntimeError("Resident output failed the supplied case")
    return report


def exercise(address, port, key):
    """Exercise a fresh relay with a lost reply and a stale decision."""
    history = []
    with lan.connect(address, port, key, 10) as ch:
        state = op.check(ch.recv())
        if state != dict(session=state["session"], next=1, last="boot", state="ready", value=43):
            raise ValueError("Start a fresh relay for the rehearsal. The current run was left alone.")
        history.append(state)
        for text in ("set 530", "fault", "add 11", "spin", "xor 37"):
            state = op.transact(ch, state, text)
            history.append(state)
        pending = op.request(state, "add 7")
        ch.send(pending)
    with lan.connect(address, port, key, 10) as ch:
        observed = ch.recv()
        if observed != op.expected(state, "add 7"):
            raise RuntimeError("Missing or duplicate work after reconnect")
        history.append(observed)
        # The result was never read. Ask the relay what it did with that sequence.
        try:
            receipt = op.inquire(ch, state["session"], state["next"])
            unused = op.inquire(ch, state["session"], observed["next"])
        except ConnectionError:
            raise RuntimeError("The relay closed a receipt query. Use a relay from this revision") from None
        found = receipt.get("receipt", {})
        if (found.get("outcome"), found.get("command"), found.get("reply")) != ("committed", "add 7", observed):
            raise RuntimeError("The relay holds no matching receipt for the interrupted command")
        if unused["record"] != "none":
            raise RuntimeError("The relay reported a receipt for a sequence that was never used")
        ch.send(pending)
        try:
            ch.recv()
        except ConnectionError:
            pass
        else:
            raise RuntimeError("Old decision was accepted")
    with lan.connect(address, port, key, 10) as ch:
        if ch.recv() != observed:
            raise RuntimeError("Replay changed the gate")
        final = op.transact(ch, observed, f"add {900-observed['value']}")
        if final["value"] != 900:
            raise RuntimeError("Failed to converge")
        history.append(final)
        history.append(op.transact(ch, final, "park"))
    return dict(connections=3, interrupted="add 7", stale_rejected=True, target=900, history=history,
                receipt=dict(sequence=found["sequence"], outcome=found["outcome"],
                             acknowledgement=found["acknowledgement"], missing=found["missing"]))


def card(session):
    """Print a plan for manual comparison. Never record predictions as observations."""
    state = dict(session=session, next=1, last="boot", state="ready", value=43)
    lines = ["Only start at READY with NEXT 1 and VALUE ending in 2B.",
             "Type eight digits and Enter on the ThinkPad. Check each result.",
             "", "  ACTION      CODE          EXPECTED NEXT    HEX    STATUS"]
    for text, status in [("add 8", "RETURNED"), ("repeat", "CODE REJECTED"),
                         ("fault", "FAULT RECOVERED"), ("spin", "TIMER PREEMPTED"),
                         ("add 1", "RETURNED")]:
        if text != "repeat":
            digits = op.code(session, state["next"], text)
            state = op.expected(state, text)
        lines.append(f"  {text:<11} {digits[:4]} {digits[4:]} {state['next']:>17}    "
                     f"{state['value']:02X}     {status}")
    lines += ["", "Stop on a mismatch and photograph the screen.",
              "Use operator.html for more commands with the NEXT actually shown."]
    return "\n".join(lines)


def destination(value, default):
    host, separator, port = value.strip().partition(":")
    address = str(IPv4Address(host or default))
    if not separator:
        return address, op.PORT
    if not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError("Use a TCP port from 1 to 65535")
    return address, int(port)


def menu():
    print("POSITRON  /  x86-64 operator\n")
    print("1   USB boot       Show a keyboard test for a new session")
    print("2   Linux relay    Control the virtual machine interactively")
    print("3   Linux relay    Rehearse reconnect and park a fresh virtual machine")
    choice = input("\nChoose 1, 2 or 3 > ").strip()
    if choice == "1":
        print("On the ThinkPad, boot the USB and look for OPERATOR LINK.")
        print(card(input("Enter SESSION from the ThinkPad screen (8 hex digits) > ").strip()))
    elif choice in ("2", "3"):
        path = Path(__file__).with_name("relay.txt")
        default = str(IPv4Address(path.read_text(encoding="ascii").strip())) if path.is_file() else ""
        if default:
            print(f"On the ThinkPad running Linux, run ./positron link serve --bind {default} --accel kvm --pair")
            print(f"Press Enter to connect to {default} on port {op.PORT}.")
        address, port = destination(input("Relay IPv4 address, optional :port > "), default)
        if choice == "2":
            op.main(["connect", address, "--port", str(port)])
        else:
            result = exercise(address, port, op.pairing_key(getpass("Relay pairing code > ")))
            for state in result["history"]:
                print(f"{state['last']:>8}   {state['state']:<10}   value {state['value']}")
            print("Reconnected, rejected the stale command and parked at 900.")
    else:
        raise ValueError("Unknown choice")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--card", metavar="SESSION")
    mode.add_argument("--rehearse", metavar="ADDRESS", help="operate and park a fresh hosted VM")
    mode.add_argument("--qualify", metavar="ADDRESS", help="test programs on a VM, changing VALUE and testing stale retry")
    parser.add_argument("--case", action="append", default=[], metavar="INPUT=OUTPUT")
    parser.add_argument("--offer", action="append", default=[], metavar="PROGRAM")
    parser.add_argument("--port", type=int, default=op.PORT)
    parser.add_argument("--pair-stdin", action="store_true", help="read a pairing code from a private pipe")
    args = parser.parse_args()
    if (args.case or args.offer) and not args.qualify:
        parser.error("--case and --offer require --qualify")
    if args.pair_stdin and (not (args.rehearse or args.qualify) or sys.stdin.isatty()):
        parser.error("--pair-stdin requires --rehearse or --qualify and a private pipe")
    try:
        if args.card is not None:
            print(card(args.card))
        elif args.rehearse or args.qualify:
            secret = sys.stdin.readline() if args.pair_stdin else getpass("Relay pairing code > ")
            key = op.pairing_key(secret)
            if args.qualify:
                cases = [tuple(map(int, pair.split("="))) for pair in args.case]
                print(json.dumps(qualify(args.qualify, args.port, key, cases, args.offer)))
            else:
                print(json.dumps(exercise(args.rehearse, args.port, key)))
        else:
            menu()
    except (EOFError, OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Operator stopped. {exc}\n")


if __name__ == "__main__":
    main()
