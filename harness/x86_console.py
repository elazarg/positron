"""A replaceable relay for a gate that has only a keyboard and a display.

The relay owns nothing. The virtual machine is hosted by `harness.x86_host`
and keeps running when this process is killed. A relay attaches to the
machine's `relay` monitor, reads the display with screenshots and types on
the keyboard, which is what a person at the physical machine does. A second
relay process can attach after the first is gone and continue from what the
display shows and what the journal on disk says.

What is durable, and why:

* The intent, written and synced before the first key of a command is
  typed. Without it a successor that finds digits in the gate's entry
  field cannot tell a person's key from the dead relay's half-typed code.
* The finished receipt. With it a later worker can be told what happened to
  a sequence number without asking the gate, which keeps no history.
* The text of a loaded program. This image never displays it, so the
  journal is the only place a successor can learn what RUN will compute.
* A line every second while the relay lives, so a successor can say how
  long the machine was without a relay.

What is not durable and is read from the machine instead: NEXT, VALUE, the
last operation, its status and the key the gate is holding. A successor
never trusts the journal over the display for these.

Offline policy. With no relay or no worker attached the gate keeps showing
the last world. It holds one key in its entry field and draws it. A second
key pressed while one is held is type-ahead: the relay erases it with
Backspace before completing the first, and journals it by value. If a code
is rejected, every key in that entry is gone and the display says CODE
REJECTED. Each absence is journaled with its start and end.
"""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager, ExitStack
import json
import os
from pathlib import Path
import select
import time

from harness import x86_host, x86_lan as lan, x86_world as world
from harness.rig.qmp import QmpError
from harness.x86_operator import COMPLETED, code, expected, parked
from harness.x86_relay import Journal, Ledger

QCODE = {"\n": "ret", "\b": "backspace"}
POLICY = dict(queue="one key, held in the gate's entry field and shown on its display",
              typeahead="erased by the relay before it completes the held key, journaled by value",
              rejected="every key in a rejected entry is dropped; the display says CODE REJECTED",
              absence="journaled with start and end; the display cannot show that nobody is attached")


class Unreadable(ValueError):
    """The display could not be read as an operator screen."""


def _foreign(entry, typed):
    """The digits in `entry` that are not, in order, the digits of `typed`."""
    extra, at = "", 0
    for digit in entry:
        if at < len(typed) and digit == typed[at]:
            at += 1
        else:
            extra += digit
    return extra


class Console:
    """The gate's keyboard and display through one QMP monitor of a hosted machine."""

    def __init__(self, directory, name="relay", *, pace=.04, hold=20):
        self.directory, self.name = Path(directory), name
        self.pace, self.hold = pace, hold
        self.monitor = x86_host.monitor(directory, name)

    def read(self):
        """One screenshot, decoded. Raises Unreadable when it is not an operator screen."""
        try:
            self.monitor.execute("screendump", filename=f"{self.name}.ppm")
            return world.read_console((self.directory / f"{self.name}.ppm").read_bytes())
        except ValueError as exc:
            raise Unreadable(str(exc)) from exc
        except (QmpError, OSError) as exc:
            raise ConnectionError(f"The machine's monitor failed. {exc}") from exc

    def press(self, keys):
        """Press and release each key in turn: digits, newline for Enter, backspace."""
        for key in keys:
            try:
                self.monitor.execute("send-key", keys=[dict(type="qcode", data=QCODE.get(key, key))],
                                     **{"hold-time": self.hold})
            except (QmpError, OSError) as exc:
                raise ConnectionError(f"The machine's monitor failed. {exc}") from exc
            time.sleep(self.pace)

    def close(self):
        self.monitor.close()


class ScreenGate:
    """The gate as a relay sees it through a console, with receipts that survive the relay."""

    settle = 6      # seconds to wait for the display to show the effect of keys already pressed
    attempts = 3    # times to type a code whose digits did not all arrive

    def __init__(self, console, lines=(), *, damaged=False, durable=None, name=None, patience=20):
        self.console = console
        self.dropped = []       # keys this relay erased or lost, for its journal: (keys, reason)
        screen = self.wait(lambda s: True, patience)
        self.state, self.entry = world.core(screen), screen["entry"]
        self.found = dict(self.state, entry=self.entry)
        self.ledger = Ledger.restore(self.state["session"], lines, damaged=damaged, durable=durable, name=name)
        self._quiesce()
        self.resolved = self.ledger.reconcile(self.state, world.CORE)
        self._learn_resident()

    # -- reading ------------------------------------------------------------

    def wait(self, done, seconds=None):
        """Read the display until `done(screen)`. Unreadable frames are retried until the deadline."""
        deadline = time.monotonic() + (self.settle if seconds is None else seconds)
        problem = "no reading"
        while True:
            try:
                screen = self.console.read()
                if done(screen):
                    return screen
                problem = "the display did not change as expected"
            except Unreadable as exc:
                problem = str(exc)
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Gate display: {problem}")
            time.sleep(.02)

    def _entered(self, sequence, typed, seconds=None):
        """Wait until the display shows that the gate consumed an Enter after `typed`.

        An accepted code advances NEXT. A rejected one shows CODE REJECTED and
        clears the entry, and a person may press the next key before this
        relay looks again. So an empty entry is not required: it is enough
        that the status became rejected, or that the entry no longer begins
        with what was typed. If the status said rejected before and the same
        digits are in the entry afterwards, nothing on the display tells the
        two apart, and this times out without claiming either.
        """
        was = self.state["state"]
        return self.wait(lambda s: s["next"] != sequence or (
            s["state"] == "rejected" and (was != "rejected" or not s["entry"].startswith(typed))), seconds)

    def refresh(self):
        """Read the display once. Returns True when the gate changed without this relay."""
        screen = self.console.read()
        changed = world.core(screen) != self.state
        self.state, self.entry = world.core(screen), screen["entry"]
        if changed:
            self._learn_resident()
        return changed

    def _erase(self, keep):
        """Backspace the entry down to its first `keep` digits and see the gate do it.

        The gate consumes its keyboard in order, so once the display shows
        these Backspaces took effect, every key pressed before them has been
        consumed too. An Enter still on its way from a dead relay would have
        run first, and then NEXT or the status has changed instead.
        """
        before, held = self.state["next"], self.entry
        if len(held) <= keep:
            return ""
        self.console.press(["\b"] * (len(held) - keep))
        screen = self.wait(lambda s: s["next"] != before or s["entry"] == held[:keep]
                           or (s["entry"] == "" and s["state"] == "rejected"))
        self.state, self.entry = world.core(screen), screen["entry"]
        return held[keep:] if screen["next"] == before and screen["entry"] == held[:keep] else ""

    def _quiesce(self):
        """After attaching: let anything an earlier relay typed take effect, and clear its leftovers."""
        left = [r for r in self.ledger.open() if r["outcome"] == "unknown"]
        if not left:
            return
        record = left[-1]
        if self.state["next"] != record["sequence"]:
            return
        intent = self.ledger.extra.get(record["sequence"], {})
        time.sleep(.3)   # digits still queued in the emulator arrive well within this
        screen = self.wait(lambda s: True)
        self.state, self.entry = world.core(screen), screen["entry"]
        if self.state["next"] != record["sequence"]:
            return
        held = intent.get("key") if intent.get("origin") == "input" else None
        if held and self.entry[:1] != held:
            self.dropped.append((held, f"held when NEXT {record['sequence']} was dispatched and no longer "
                                       "in the entry when this relay attached"))
        erased = self._erase(1 if held and self.entry[:1] == held else 0)
        foreign = _foreign(erased, code(self.state["session"], record["sequence"], record["command"])[1 if held else 0:])
        if foreign:
            self.dropped.append((foreign, f"in the entry with the unfinished code for NEXT {record['sequence']}"))

    def _learn_resident(self):
        """What the journal can say about the installed program. The display never shows it."""
        known, text = True, None
        for sequence in range(1, min(self.state["next"], 10000)):
            record = self.ledger.records.get(sequence)
            if record is None or record["outcome"] not in COMPLETED:
                known = False       # a load may have happened here unrecorded
            elif record["command"].startswith("load "):
                known, text = True, record["command"][5:]
        self.program = text if known else None
        self.resident = "unknown" if not known else "known" if text else "none"

    def observation(self):
        obs = dict(self.state, input=self.entry[:1] or None, resident=self.resident)
        if self.resident == "known":
            obs["program"] = self.program
        return obs

    # -- acting -------------------------------------------------------------

    def tidy(self):
        """Erase type-ahead: everything in the entry after the first key. Returns what was erased."""
        erased = self._erase(1)
        if erased:
            self.dropped.append((erased, "type-ahead: a key was already held"))
        return erased

    def _predict(self, text):
        before = dict(self.state)
        if self.resident == "known":
            before["program"] = self.program
        elif self.resident == "unknown":
            if text == "run":
                raise ValueError("The resident program is not known to this relay. Load one first")
            before["program"] = "x"   # only so the shared model accepts the state. Never compared
        return world.core(expected(before, text))

    def submit(self, text, origin):
        """Type one command once and read its result from the display.

        With a key held in the entry the code must begin with that key, and
        only the rest is typed. `origin` is `input` then, and `worker` for a
        command no key asked for. The receipt says `committed`, `faulted`, `diverged`,
        `rejected` (the gate refused the code: nothing was applied and the
        held key is gone) or `withdrawn` (the code never reached the gate
        whole). A display that shows no result leaves it `unknown` and raises.
        """
        self.refresh()
        sequence, held = self.state["next"], self.entry[:1]
        if (origin == "input") != bool(held):
            raise ValueError("A held key must be completed, and only a held key can be")
        if len(self.entry) > 1:
            raise ValueError("The entry holds more than one key")
        predicted = self._predict(text)
        digits = code(self.state["session"], sequence, text)
        if held and digits[0] != held:
            raise ValueError("The command does not complete the held key")
        record = self.ledger.dispatch(sequence, text, predicted, origin=origin, key=held or None,
                                      previous_value=self.state["value"])
        try:
            for _ in range(self.attempts):
                self.console.press(digits[len(held):])
                try:
                    screen = self.wait(lambda s: s["next"] != sequence or len(s["entry"]) >= len(digits), 2)
                except TimeoutError:
                    screen = self.wait(lambda s: True)   # fewer digits than typed: a key press was lost
                if screen["next"] != sequence:
                    raise RuntimeError("NEXT changed while a code was being typed and before Enter")
                self.entry = screen["entry"]
                if screen["entry"] == digits:
                    break
                # A key raced in between ours, or one of ours was lost. Keep only the held key.
                foreign = _foreign(screen["entry"], digits)
                self._erase(len(held))
                if foreign:
                    self.dropped.append((foreign, f"pressed while the code for NEXT {sequence} was being typed"))
            else:
                record["outcome"] = "withdrawn"
                record["missing"].append("gate: the code never appeared whole in the entry field")
                self.ledger.finish(record)
                return record
            self.console.press(["\n"])
            screen = self._entered(sequence, digits)
        except (OSError, TimeoutError, ValueError) as exc:
            self.ledger.note(record, "gate display", exc)
            self.ledger.finish(record)
            raise
        observed = world.core(screen)
        record["reply"] = observed
        self.state, self.entry = observed, screen["entry"]
        if observed["next"] == sequence:
            record["outcome"] = "rejected"
            if held:
                self.dropped.append((held, f"the gate rejected the code that completed it at NEXT {sequence}"))
        else:
            record["outcome"] = self.ledger.outcome(sequence, observed)
        self.ledger.finish(record)
        if record["outcome"] == "diverged":
            raise RuntimeError("Gate diverged from prediction")
        self._learn_resident()
        return record

    def void(self):
        """End an entry that has no valid completion. The gate rejects it and shows that.

        Raises TimeoutError when the display cannot show whether it did. Nothing
        was applied either way, and asking again is safe.
        """
        self.refresh()
        sequence, held = self.state["next"], self.entry
        if not held:
            raise ValueError("Nothing to void")
        self.console.press(["\n"])
        screen = self._entered(sequence, held, min(self.settle, 2))
        self.state, self.entry = world.core(screen), screen["entry"]
        if screen["next"] != sequence:
            self._learn_resident()
            raise RuntimeError("The gate accepted an entry that was meant to be void")
        return held


def serve(listener, key, gate, journal, stop=None, *, name=None, tick=.04, beat=1.0, linger=5.0, gap=None,
          fence=0):
    """Serve the newest authenticated worker until the gate parks or `stop` is set.

    The relay pushes an observation whenever the display or the held key
    changes. A decision must repeat the session, NEXT and held key of the
    current observation. Anything else is refused and journaled, and changes
    nothing: that covers a late reply from a worker that was replaced. A new
    authenticated connection replaces the old one, which is closed unread.
    Each worker gives a generation first. One lower than `fence`, the highest
    this machine's relays have served, is turned away.
    """
    ledger = gate.ledger
    channel, fresh, pushed, lease, intro = None, None, None, 0, None
    without_worker = time.monotonic()
    blind_since = None
    last_beat = 0.0
    parked_at = None

    @contextmanager
    def connections():
        try:
            yield
        finally:
            if channel:
                channel.close()
            if fresh and fresh is not channel:
                fresh.close()

    def write(record, **fields):
        journal(dict(type=record, relay=name, t=time.monotonic(), **fields))

    def flush_dropped():
        told = [dict(keys=keys, reason=reason) for keys, reason in gate.dropped if keys]
        for item in told:
            write("dropped", **item)
        gate.dropped.clear()
        return told

    def send(frame):
        nonlocal channel, without_worker, pushed
        if channel is None:
            return False
        try:
            channel.send(frame)
            return True
        except (OSError, ValueError) as exc:
            channel.close()
            channel, pushed, without_worker = None, None, time.monotonic()
            write("worker", event="lost", lease=lease, why=f"{type(exc).__name__}: {exc}"[:120])
            return False

    def refuse(reason, message):
        write("refused", lease=lease, reason=reason,
              decision={k: message.get(k) for k in ("session", "next", "input", "command", "void")})
        send(dict(refused=reason, observation=gate.observation()))

    def handle(message):
        nonlocal parked_at
        if "receipt" in message or "confirm" in message:
            try:
                if "receipt" in message:
                    send(ledger.answer(message, gate.state))
                else:
                    ledger.confirm(message)
            except ValueError as exc:
                refuse(str(exc), message)
            return
        gate.refresh()
        if len(gate.entry) > 1:
            gate.tidy()
        obs = gate.observation()
        text, void = message.get("command"), message.get("void")
        if (set(message) not in ({"session", "next", "input", "command"}, {"session", "next", "input", "void"})
                or type(message.get("next")) is not int
                or ("command" in message and not isinstance(text, str))
                or ("void" in message and (void is not True or message.get("input") is None))):
            return refuse("Not a decision", message)
        if any(message[k] != obs[k] for k in ("session", "next", "input")):
            return refuse("Stale decision: it does not answer what the machine shows now", message)
        if ledger.open():
            return refuse("An earlier command is unresolved. Not sending more work", message)
        if parked(obs):
            return refuse("Gate parked", message)
        if void:
            try:
                keys = gate.void()
            except ValueError as exc:
                return refuse(str(exc), message)
            write("void", keys=keys, lease=lease)
            flush_dropped()
            send(dict(voided=keys, observation=gate.observation()))
            return
        try:
            record = gate.submit(text, "input" if obs["input"] else "worker")
        except ValueError as exc:
            if ledger.records.get(obs["next"], {}).get("outcome") == "unknown":
                raise RuntimeError(str(exc)) from exc   # it was dispatched: not a refusal
            return refuse(f"Refused before dispatch. {exc}", message)
        dropped = flush_dropped()
        if send(dict(result=record, dropped=dropped, observation=gate.observation())):
            record["acknowledgement"] = "sent"
        else:
            ledger.note(record, "acknowledgement", ConnectionError("the worker's connection was gone"))
        ledger.finish(record)

    with lan.Acceptor(listener, key, 3) as door, connections():
        while not (stop and stop.is_set()):
            now = time.monotonic()
            if now - last_beat >= beat:
                write("alive")
                last_beat = now
            fresh = None
            while True:
                try:
                    newer = door.get(0)
                except TimeoutError:
                    break
                if fresh:
                    fresh.close()
                fresh = newer
            try:
                changed = gate.refresh()
                if blind_since is not None:
                    write("sight", blind_from=blind_since)
                    blind_since = None
                if changed:
                    write("external", state=gate.state)   # somebody typed a whole code at the keyboard
                if len(gate.entry) > 1:
                    gate.tidy()
            except Unreadable as exc:
                if blind_since is None:
                    blind_since = now
                    write("blind", why=str(exc)[:120])
            except TimeoutError as exc:
                write("blind", why=str(exc)[:120])
            dropped = flush_dropped()
            if fresh:
                # A worker says who it is first. One that was replaced cannot take the machine back.
                try:
                    fresh.set_timeout(2)
                    intro = fresh.recv()
                    if (set(intro) != {"worker", "generation"} or not isinstance(intro["worker"], str)
                            or type(intro["generation"]) is not int):
                        raise ValueError("Expected a worker's name and generation")
                    if intro["generation"] < fence:
                        write("refused", lease=lease, decision=None,
                              reason=f"Stale worker generation {intro['generation']}; serving {fence}")
                        try:
                            fresh.send(dict(fenced=dict(generation=fence, relay=name)))
                        except (OSError, ValueError):
                            pass
                        fresh.close()
                        fresh = None
                except (OSError, ValueError) as exc:
                    fresh.close()
                    write("refused", lease=lease, reason=f"{exc}"[:160], decision=None)
                    fresh = None
            if fresh:
                if channel:
                    channel.close()
                    write("worker", event="superseded", lease=lease)
                    without_worker = now
                lease += 1
                fence = intro["generation"]
                channel, pushed, fresh = fresh, None, None
                absence = dict(kind="worker", to=now, pending=gate.entry[:1] or None, **{"from": without_worker})
                write("gap", **absence)
                write("worker", event="attached", lease=lease, worker=intro["worker"], generation=fence)
                without_worker = None
                hello = dict(relay=name, lease=lease, policy=POLICY, resolved=gate.resolved,
                             unsettled=[r["sequence"] for r in ledger.open()], damaged=ledger.damaged,
                             worker_gap=absence, relay_gap=gap)
                if send(dict(hello=hello, observation=gate.observation())):
                    pushed = gate.observation()
            obs = gate.observation()
            if channel and (obs != pushed or dropped):
                if send(dict(observation=obs, dropped=dropped)):
                    pushed = obs
            if parked(gate.state):
                parked_at = parked_at or now
                if now - parked_at >= linger:
                    break
            if channel is None:
                time.sleep(tick)
                continue
            ready, _, _ = select.select([channel], [], [], tick)
            if not ready:
                continue
            try:
                channel.set_timeout(5)
                message = channel.recv()
            except (OSError, ValueError) as exc:
                channel.close()
                channel, pushed, without_worker = None, None, time.monotonic()
                write("worker", event="lost", lease=lease, why=f"{type(exc).__name__}: {exc}"[:120])
                continue
            try:
                handle(message)
            except Unreadable as exc:
                refuse(f"The display cannot be read right now. {exc}"[:160], message)
            except (TimeoutError, RuntimeError) as exc:
                # A command was dispatched and its effect is not established, or the gate
                # did what was not predicted. Say so and keep answering questions.
                unsettled = ledger.open()
                write("stopped" if unsettled else "trouble", why=f"{type(exc).__name__}: {exc}"[:200],
                      unsettled=[r["sequence"] for r in unsettled])
                if unsettled:
                    send(dict(result=unsettled[-1], dropped=flush_dropped(), observation=gate.observation()))
                else:
                    # Every decision gets an answer. A worker left waiting would hold the world still.
                    refuse(f"Not established. {exc}"[:160], message)
    return ledger


def attach(directory, journal_path, name):
    """Attach to a hosted machine as relay `name`. Returns the gate, the journal and the attach record."""
    lines, damaged = Journal.load(journal_path)
    earlier = [line["t"] for line in lines if isinstance(line.get("t"), (int, float)) and line.get("relay") != name]
    with ExitStack() as cleanup:
        journal = cleanup.enter_context(closing(Journal(journal_path)))
        console = cleanup.enter_context(closing(Console(directory, "relay")))
        gate = ScreenGate(console, lines, damaged=damaged, durable=journal, name=name)
        now = time.monotonic()
        gap = dict(kind="relay", to=now, **{"from": max(earlier)}) if earlier else None
        gate.fence = max((line.get("generation", 0) for line in lines if line.get("type") == "worker"), default=0)
        record = dict(type="attach", relay=name, pid=os.getpid(), t=now, wall=time.time(), found=gate.found,
                      resolved=gate.resolved, unsettled=[r["sequence"] for r in gate.ledger.open()],
                      resident=gate.resident, damaged=damaged, gap=gap,
                      unrecorded=gate.ledger.gaps_before(gate.state["next"]))
        journal(record)
        for keys, reason in gate.dropped:
            journal(dict(type="dropped", relay=name, t=now, keys=keys, reason=reason))
        gate.dropped.clear()
        cleanup.pop_all()
        return gate, journal, record


def main(argv=None):
    parser = argparse.ArgumentParser(description="Attach a relay to a hosted keyboard-and-display gate.")
    parser.add_argument("directory", type=Path, help="machine directory made by harness.x86_host start")
    parser.add_argument("--journal", type=Path, required=True, help="receipts on disk, shared by successive relays")
    parser.add_argument("--key", type=Path, required=True, help="private 32-byte key file shared with the worker")
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--name", default=f"relay-{os.getpid()}")
    args = parser.parse_args(argv)
    gate = None
    try:
        key = lan.load_key(args.key)
        gate, journal, record = attach(args.directory, args.journal, args.name)
        with closing(gate.console), closing(journal), lan.listen(args.bind, args.port) as listener:
            print(json.dumps(dict(ready=args.name, port=listener.getsockname()[1], attach=record)), flush=True)
            ledger = serve(listener, key, gate, journal, name=args.name, gap=record["gap"], fence=gate.fence)
        if ledger.open():
            parser.exit(1, "Relay stopped with unsettled receipts.\n")
    except KeyboardInterrupt:
        if gate is not None and gate.ledger.open():
            parser.exit(1, "Relay interrupted with unsettled receipts.\n")
        parser.exit(130, "Relay interrupted.\n")
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        parser.exit(1, f"Relay stopped. {exc}\n")


if __name__ == "__main__":
    main()
