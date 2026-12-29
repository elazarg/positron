"""Continue the same outstanding transfer when the device is still busy."""

import select
import struct
import subprocess
from hashlib import sha256

from . import device, guest
from .guest import require

AUX = guest.RAM + 16
GAP, START = 11, 3
WAKES = range(4, 9)  # 8 is beyond the deadline
STOP = bytes([9] * 8 + [8] * 8)
RESULT = struct.Struct("<II60s")


def plan(port, image, report, table, age, slack):
    """The resident receives no future timing, only a busy observation."""
    code = bytes.fromhex(report["code"])
    inputs = code + table + bytes([age, slack, 0, 0])
    port.poke(guest.TRIAL, inputs + bytes(RESULT.size))
    state = guest.call(port, 1, image.entry, sp=guest.LAB + guest.CELL, a0=guest.TRIAL)
    require(
        state.pc == image.symbols["_planned"] and state.x[10] == 1, "Planning failed"
    )
    output = port.peek(guest.TRIAL, len(inputs) + RESULT.size)
    steps, count, history = RESULT.unpack_from(output, len(inputs))
    require(steps > 0 and count <= 15, "Invalid search counts")
    changes = list(map(list, struct.iter_unpack("4B", history[: 4 * count])))
    replay = bytearray(table)
    for tick, ready, before, after in changes:
        require(tick < 8 and ready < 2, "Invalid witness")
        index = tick + ready * 8
        require(replay[index] == before, "Unexplained repair")
        replay[index] = after
    require(output[: len(inputs)] == code + replay + inputs[-4:], "Unexpected edits")
    return {"table": replay.hex(), "steps": steps, "changes": changes}


def install(port, table):
    require(len(table) == 16, "Unexpected retry table size")
    port.poke(AUX, table)
    require(port.peek(AUX, 16) == table, "Retry table readback mismatch")


def follow(port, controller, age):
    """One pending IRQ. Never transfer on a negative sample or reissue the edge."""
    ready = False
    trace = []
    while True:
        key = age + 8 * ready
        cmd = guest.invoke(port, 0, bytes([key]), table=AUX)
        trace.append([age, int(ready), cmd])
        if cmd == 8 and ready:
            return "read", trace
        if cmd == 9:
            return "stop", trace
        if ready or not age < cmd < 8:
            return "blocked", trace
        ready = controller.wait(cmd - age)
        age = cmd


class Stream:
    """A single driver process acknowledges reports before the model changes."""

    def __init__(self, port, image, report, slack, client):
        self.port, self.image, self.report = port, image, report
        self.client, self.slack = client, slack
        self.events = []
        self.retry = {}

    def forward(self, packet):
        require(self.client.stdin.write(packet) == len(packet), "Short delivery")
        if len(self.events) < 10:  # the final multi-contact report has no output
            require(select.select([self.client.stdout], [], [], 5)[0], "Stalled driver")
            line = self.client.stdout.readline()
            require(line, "Unexpected driver exit")
            self.events.append(list(map(int, line.split())))

    def resume(self, controller, gap, age):
        require(
            not self.retry and (gap, age) == (GAP, START) and len(self.events) == 2,
            "Expected a single miss after two acknowledged packets",
        )
        proposed = plan(self.port, self.image, self.report, STOP, age, self.slack)
        install(self.port, bytes.fromhex(proposed["table"]))
        result, trace = follow(self.port, controller, age)
        require(result != "blocked", "Invalid native command after repair")
        self.retry = {
            "acknowledged": self.events.copy(),
            "plan": proposed,
            "trace": trace,
            "result": result,
        }
        return result == "read", trace[-1][0]

    def finish(self):
        self.client.stdin.close()
        require(
            self.client.wait(5) == 0 and not self.client.stdout.read(), "Driver failed"
        )
        return self.events


def challenges(base):
    """Every other command at each of the sixteen table entries."""
    for index, cmd in enumerate(base):
        for other in range(10):
            if other != cmd:
                yield index, other, base[:index] + bytes([other]) + base[index + 1 :]


def compare(port, image, report, base):
    # Always try the original, even if the resident has replaced it.
    packet, _ = next(device.frames("thinkpad"))
    rows = []
    for index, cmd, original in challenges(base):
        checked = plan(port, image, report, original, START, 1)
        install(port, original)
        outcomes = []
        for wake in WAKES:
            controller = device.Controller({0: wake})
            controller.interrupt(GAP)
            require(not controller.wait(START), "Unexpected ready response")
            result, trace = follow(port, controller, START)
            if result == "read":
                controller.transfer(packet, None)
            outcomes.append([result, trace])
        rows.append([index, cmd, checked["changes"], checked["steps"], outcomes])
    return rows


def changed_start(port, image, report, base):
    # The busy branch at four is unreachable when polling at three, five
    # and seven. Try an admitted read at that index with a different start.
    proposal = base[:4] + bytes([8]) + base[5:]
    require(
        not plan(port, image, report, proposal, START, 1)["changes"],
        "Expected admission",
    )
    controller = device.Controller({0: 6})
    controller.interrupt(GAP)
    require(not controller.wait(4), "Expected a pending report")
    install(port, proposal)
    result, before = follow(port, controller, 4)
    require(result == "blocked" and before == [[4, 0, 8]], "Guard missed early request")
    revised = plan(port, image, report, proposal, 4, 1)
    install(port, bytes.fromhex(revised["table"]))
    result, after = follow(port, controller, 4)
    require(result == "read", "Could not resume the same transfer")
    packet, _ = next(device.frames("thinkpad"))
    controller.transfer(packet, None)
    return {"wake": 6, "blocked": before, "plan": revised, "read": after}


def run(port, image, report, states, exe, trial, *, mutations):
    checker = guest.load_checker(port, image)
    trials = []
    code = bytes.fromhex(report["code"])
    primary = bytes(report["delays"])
    require(primary[GAP] == START and states[GAP] == 7, "Expected the missed change")
    try:
        for slack in (0, 1):
            for wake in WAKES:
                with subprocess.Popen(
                    [exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0
                ) as client:
                    stream = Stream(port, image, report, slack, client)
                    try:
                        native = trial(
                            port, {**states, GAP: wake}, report, "thinkpad", exe, stream
                        )
                    finally:
                        if client.poll() is None:
                            client.kill()
                require((wake == 8) == ("expired" in native), "Unexpected expiry")
                require(port.peek(guest.CODE, len(code)) == code, "Handler changed")
                require(port.peek(guest.RAM, 16) == primary, "Calibration changed")
                trials.append(
                    {"slack": slack, "wake": wake, **stream.retry, "native": native}
                )
        base = bytes.fromhex(trials[-1]["plan"]["table"])
        changed = changed_start(port, image, report, base)
        edits = compare(port, image, report, base) if mutations else []
    finally:
        install(port, bytes(16))
        guest.withdraw(port)
    return {
        "checker": checker,
        "probes": report["probes"],
        "review": report["review"],
        "code_sha256": sha256(code).hexdigest(),
        "delays": report["delays"],
        "trials": trials,
        "changed_start": changed,
        "mutations": edits,
    }


def score(rows, *, screened):
    admitted = failed = polls = reads = lost = late = blocked = 0
    for _, _, changes, _, cases in rows:
        if screened and changes:
            continue
        admitted += 1
        correct = True
        for (result, trace), wake in zip(cases, WAKES, strict=True):
            age = trace[-1][0]
            polls += len(trace) - 1
            blocked += result == "blocked"
            reads += result == "read"
            if wake == 8:
                correct &= result == "stop" and age == 7
            else:
                lost += result != "read"
                late += result == "read" and age > wake + 1
                correct &= result == "read" and wake <= age <= wake + 1
        failed += not correct
    return admitted, failed, polls, reads, lost, late, blocked


def explain(result, trace):
    print(f"Pending checker {result['checker']['bytes']} bytes")
    for row in result["trials"]:
        checks = [t for t, _, _ in row["trace"][1:]]
        print(
            f"  slack {row['slack']}, wake {row['wake']}, checks {checks}, {row['result']}"
        )
        if trace and row["wake"] == WAKES.start:
            for age, ready, actual, expected in row["plan"]["changes"]:
                status = "ready" if ready else "busy"
                print(
                    f"    At tick {age} while {status}, replace {actual} with {expected}."
                )
    changed = result["changed_start"]
    print(
        f"Starting at tick 4 exposed a premature read. Repaired and read at tick {changed['read'][-1][0]}."
    )
    for screened, name in [(False, "direct"), (True, "screened")]:
        kept, wrong, polls, reads, lost, late, blocked = score(
            result["mutations"], screened=screened
        )
        print(
            f"{name} {kept} admitted, {wrong} failed, {polls} extra checks, {reads} reads, "
            f"{lost} lost, {late} late, {blocked} blocked commands"
        )
