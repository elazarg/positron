"""The replaceable worker of the hosted x86 world: the simulation on the second computer.

The worker holds no state of the world. VALUE, NEXT and the held key are in
the virtual machine, and the relay sends them as an observation. The worker
answers a held key with the command that completes it. Kill this process at
any point and start another: the successor is sent the same held key and
decides again.

Three sources of a decision share one record format, so a run can be
replayed and checked offline:

* a rule the worker already has (`rule`), or one a predecessor learned and
  left in the journal (`inherited`);
* an adviser, asked when a key has no rule (`adviser`). The adviser is a
  separate process that reads one JSON observation per line and answers
  with one JSON rule. This is where a model adapter attaches. The stand-in
  here (`--advise`) is a script with a delay. No model is run;
* `replay`, which recomputes every decision in a journal from the recorded
  observations and rules and reports any that differ.

A rule is data: the name of a gate command and, for SET, ADD and XOR, a
program in the gate's own straight-line language that computes the operand
from VALUE. The rules below were written apart from `harness.x86_world.step`
and a test compares the two.

Every connection begins with the worker's name and generation. A relay
refuses a generation lower than one it has served, so a worker that was
replaced cannot take the machine back.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import time

from harness import x86_lan as lan, x86_program as program, x86_world as world
from harness.x86_operator import action
from harness.x86_relay import Journal

RULES = {
    "0": dict(void=True),
    "1": dict(command="set", operand="x 3 and"),
    "2": dict(command="add", operand="x 3 and 1 add 4 mul"),
    "3": dict(command="xor", operand="x 3 and dup 1 add 3 and xor"),
    "4": dict(command="fault"),
    "5": dict(command="spin"),
    "6": dict(command="park"),
    "7": dict(command="load", program="x x 3 and 1 add 40 mul add"),
    "8": dict(command="run"),
    "9": dict(void=True),
}


def check_rule(key, rule):
    """Accept only a rule this worker can apply and whose command begins with the key."""
    if key not in world.KEYS or len(key) != 1 or not isinstance(rule, dict):
        raise ValueError("Invalid rule")
    if rule == dict(void=True):
        return rule
    name = rule.get("command")
    if name in ("set", "add", "xor") and set(rule) == {"command", "operand"}:
        program.evaluate(rule["operand"], 0)
    elif name == "load" and set(rule) == {"command", "program"}:
        program.evaluate(rule["program"], 0)
    elif name not in ("fault", "spin", "park", "run") or set(rule) != {"command"}:
        raise ValueError("Invalid rule")
    if str(action("load x" if name == "load" else name + " 0" * (name in ("set", "add", "xor")))[0]) != key:
        raise ValueError("The rule's command does not begin with the key")
    return rule


def apply(rule, obs):
    """The command a rule gives for an observation, or None when the key is void here."""
    if rule.get("void"):
        return None
    name = rule["command"]
    if name in ("set", "add", "xor"):
        operand = program.evaluate(rule["operand"], obs["value"])
        if operand > 999:
            raise ValueError("The rule computed an operand the gate cannot take")
        return f"{name} {operand}"
    if name == "load":
        return "load " + rule["program"]
    if name == "run" and obs["resident"] != "known":
        return None   # nothing to run, or the relay cannot say what would run
    return name


class Adviser:
    """Ask another process for a rule. One JSON line each way, with a deadline."""

    def __init__(self, argv, timeout=30):
        self.argv, self.timeout = argv, timeout
        self.process = None

    def ask(self, obs):
        if self.process is None or self.process.poll() is not None:
            self.process = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.process.stdin.write(json.dumps(dict(observation=obs)) + "\n")
        self.process.stdin.flush()
        ready, _, _ = select.select([self.process.stdout], [], [], self.timeout)
        if not ready:
            self.process.kill()
            raise TimeoutError("The adviser did not answer in time")
        answer = json.loads(self.process.stdout.readline())
        return check_rule(obs["input"], answer.get("rule"))

    def close(self):
        if self.process:
            self.process.stdin.close()
            try:
                self.process.wait(2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
            self.process.stdout.close()


def advise(delay, stream=sys.stdin, out=sys.stdout):
    """The scripted stand-in for a model adapter: wait, then return the rule for the key."""
    for line in stream:
        obs = json.loads(line)["observation"]
        time.sleep(delay)
        print(json.dumps(dict(rule=RULES[obs["input"]])), file=out, flush=True)


def knowledge(records):
    """Rules that earlier workers learned and journaled, newest last."""
    learned = {}
    for record in records:
        if record.get("type") == "learned":
            learned[record["key"]] = check_rule(record["key"], record["rule"])
    return learned


def replay(records):
    """Recompute each journaled decision from its observation and the rules known at that point.

    Returns the decisions that differ. An empty list means the journal is
    enough to reproduce what the workers did.
    """
    tables, observed, differ = {}, {}, []
    learned = {}
    for record in records:
        name = record.get("worker")
        if record.get("type") == "start":
            tables[name] = {key: RULES[key] for key in record["knows"]}
            tables[name].update({key: learned[key] for key in record["inherited"]})
        elif record.get("type") == "learned":
            learned[record["key"]] = record["rule"]
            tables[name][record["key"]] = record["rule"]
        elif record.get("type") == "observation":
            observed[(name, record["next"])] = record["observation"]
        elif record.get("type") == "decision" and record.get("source") != "fault":
            obs = observed.get((name, record["next"]))
            rule = tables.get(name, {}).get(record["input"])
            if obs is None or rule is None or apply(rule, obs) != record.get("command"):
                differ.append(record)
    return differ


class Fenced(Exception):
    """A relay refused this worker's generation: a later worker has the machine."""


class Worker:
    def __init__(self, name, generation, journal, *, knows, adviser=None, think=0.0, fault=None):
        earlier, _ = Journal.load(journal)
        self.name, self.generation = name, generation
        self.adviser, self.think, self.fault = adviser, think, fault
        self.journal = Journal(journal)
        self.table = {key: RULES[key] for key in knows}
        inherited = knowledge(earlier)
        self.inherited = sorted(set(inherited) - set(self.table))
        self.table.update(inherited)
        self.successor = any(r.get("type") == "start" for r in earlier)
        # A decision some worker sent and nobody recorded a result for: ask before deciding anything.
        answered = {(r.get("session"), r.get("next")) for r in earlier if r.get("type") in ("result", "inquiry")}
        owed = [r for r in earlier if r.get("type") == "decision" and (r.get("session"), r["next"]) not in answered]
        self.owed = (owed[-1]["session"], owed[-1]["next"]) if owed else None
        self.faulted = False
        self.write("start", pid=os.getpid(), generation=generation, knows=sorted(knows), inherited=self.inherited,
                   successor=self.successor, think=think, fault=fault)

    def write(self, kind, **fields):
        self.journal(dict(type=kind, worker=self.name, t=time.monotonic(), **fields))

    def decide(self, obs):
        """Return the command for the held key (None for void) and where the rule came from."""
        key = obs["input"]
        source = "inherited" if key in self.inherited else "rule"
        if key not in self.table:
            if self.adviser is None:
                raise LookupError(f"No rule for key {key} and no adviser")
            rule = self.adviser.ask(obs)
            self.table[key] = rule
            self.write("learned", key=key, rule=rule)
            source = "adviser"
        return apply(self.table[key], obs), source

    def converse(self, channel):
        """Serve one connection. Returns when the gate parks; raises on a lost connection."""
        channel.send(dict(worker=self.name, generation=self.generation))
        waiting = obs = None
        while True:
            frame = channel.recv()
            if "fenced" in frame:
                self.write("fenced", by=frame["fenced"])
                raise Fenced
            if "observation" in frame:
                obs = world.check_observation(frame["observation"])
            if "hello" in frame:
                hello = frame["hello"]
                self.write("hello", relay=hello["relay"], lease=hello["lease"], worker_gap=hello["worker_gap"],
                           relay_gap=hello["relay_gap"], resolved=hello["resolved"], unsettled=hello["unsettled"])
                if self.owed:
                    channel.send(dict(session=self.owed[0], receipt=self.owed[1]))
                    continue
            if "record" in frame:
                # What became of a decision whose result never arrived. It is recorded, and then
                # the current observation decides what to do. Nothing is repeated from memory.
                self.write("inquiry", session=self.owed and self.owed[0], next=self.owed and self.owed[1],
                           answer=frame)
                self.owed = None
            if "result" in frame:
                self.write("result", session=frame["result"]["session"], next=frame["result"]["sequence"],
                           outcome=frame["result"]["outcome"], dropped=frame.get("dropped", []))
                done, waiting, self.owed = waiting, None, None
                if (self.fault and self.successor and not self.faulted and done and "command" in done
                        and frame["result"]["outcome"] == "committed" and obs["input"] is None
                        and obs["state"] != "parked"):
                    # Injected fault. `repeat` acts as if the result had been lost and sends the
                    # command again. `meddle` sends a command nobody asked for that leaves VALUE alone.
                    self.faulted = True
                    command = done["command"] if self.fault == "repeat" else "spin"
                    again = world.decision(obs, command)
                    self.write("decision", session=again["session"], next=again["next"], input=None,
                               command=command, source="fault")
                    channel.send(again)
                    waiting = again
                    continue
            if "refused" in frame:
                self.write("refused", reason=frame["refused"])
                waiting, self.owed = None, None
            if "voided" in frame:
                self.write("voided", keys=frame["voided"])
                waiting, self.owed = None, None
            if obs is None:
                continue
            if obs["state"] == "parked":
                self.write("parked", next=obs["next"])
                return
            if obs["input"] is None or waiting or self.owed:
                continue
            self.write("observation", session=obs["session"], next=obs["next"], input=obs["input"], observation=obs)
            command, source = self.decide(obs)
            if self.think:
                time.sleep(self.think)
            answer = world.decision(obs, command)
            self.write("decision", session=obs["session"], next=obs["next"], input=obs["input"],
                       source=source, **({"command": command} if command else {"void": True}))
            self.owed = (obs["session"], obs["next"])
            channel.send(answer)
            waiting = answer

    def run(self, address, port, key, patience=120, stop=None):
        """Connect, serve, and reconnect after a lost relay until the gate parks or patience runs out."""
        last = time.monotonic()
        while True:
            if stop and stop.is_set():
                return "stopped"
            try:
                with lan.connect(address, port, key, 5) as channel:
                    channel.set_timeout(3600)
                    last = time.monotonic()
                    self.converse(channel)
                    return "parked"
            except Fenced:
                return "fenced"
            except (OSError, ValueError) as exc:
                if time.monotonic() - last > patience:
                    self.write("gave up", why=f"{type(exc).__name__}: {exc}"[:160])
                    return "gave up"
                if not isinstance(exc, ConnectionRefusedError):
                    self.write("lost", why=f"{type(exc).__name__}: {exc}"[:160])
                time.sleep(.2)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--advise", action="store_true", help="run as the scripted adviser stand-in on stdin/stdout")
    parser.add_argument("--delay", type=float, default=1.0, help="seconds the stand-in adviser takes per answer")
    parser.add_argument("--address", default="127.0.0.1")
    parser.add_argument("--port", type=int)
    parser.add_argument("--key", type=Path, help="private 32-byte key file shared with the relay")
    parser.add_argument("--journal", type=Path, help="this world's worker records, shared by successive workers")
    parser.add_argument("--name", default=f"worker-{os.getpid()}")
    parser.add_argument("--generation", type=int, default=1)
    parser.add_argument("--knows", default="0123456789", help="keys this worker starts with rules for")
    parser.add_argument("--adviser", help="command line of an adviser process, asked for keys with no rule")
    parser.add_argument("--think", type=float, default=0.0, help="seconds between receiving a key and answering")
    parser.add_argument("--fault", choices=("repeat", "meddle"), help="inject a named fault, for negative controls")
    parser.add_argument("--patience", type=float, default=120, help="seconds to keep looking for a relay")
    args = parser.parse_args(argv)
    if args.advise:
        return advise(args.delay)
    if not (args.port and args.key and args.journal):
        parser.error("--port, --key and --journal are required")
    adviser = Adviser(args.adviser.split()) if args.adviser else None
    try:
        worker = Worker(args.name, args.generation, args.journal, knows=args.knows, adviser=adviser,
                        think=args.think, fault=args.fault)
        ended = worker.run(args.address, args.port, lan.load_key(args.key), args.patience)
        print(json.dumps(dict(worker=args.name, ended=ended)), flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        if adviser:
            adviser.close()


if __name__ == "__main__":
    main()
