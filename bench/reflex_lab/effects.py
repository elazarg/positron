"""Choose and test interventions on anonymous, action-dependent controllers."""

from hashlib import sha256
from itertools import product
from struct import Struct

from . import device, feedback, guest
from . import effect_audit as audit
from .controllers import TICKS
from .guest import require

PROGRAM = Struct("<16I")


def expected_code(table):
    require(0 <= table < 4096, "Invalid decision table")
    return PROGRAM.pack(
        0x0005C283,
        0x00154303,
        0x006282B3,
        0x00161313,
        0x00C30333,
        0x006282B3,
        0x00129293,
        0x00054303,
        0x0062E2B3,
        (0x1337 if table >= 2048 else 0x337),
        (table << 20) | 0x30313,
        0x005352B3,
        0x0012F293,
        0x00558023,
        0x02550423,
        0x00100073,
    )


class Resident:
    """Build the common search once. Only probe replies depend on the attachment."""

    def __init__(self, port, image, **regs):
        self.port = port
        self.symbols = image.symbols
        self.state = guest.call(port, 1, image.entry, sp=guest.LAB + guest.CELL, **regs)
        require(
            self.state.pc == self.symbols["_ready"], "Planner initialization failed"
        )

    def resume(self, **regs):
        self.state = guest.call(self.port, 1, self.state.pc + 4, **regs)

    def search(self, mode, answer, budget, questions, models):
        if self.state.pc == self.symbols["_selected"]:
            self.resume()
        require(self.state.pc == self.symbols["_ready"], "Planner not ready")
        self.resume(a0=mode)
        probes = []
        while self.state.pc == self.symbols["_observe"]:
            q, known, value = self.state.x[10:13]
            require(q in questions and len(probes) < budget, "Bad experiment")
            require(known < models and not (value & ~known), "Invalid belief")
            require(all(p[0] != q for p in probes), "Repeated experiment")
            result = answer(q)
            probes.append([q, result, known, value])
            self.resume(a0=result)
        require(self.state.pc == self.symbols["_selected"], "Unexpected planner exit")
        addr, known, value, table, cost, w = self.state.x[10:16]
        if not addr:
            require(not any((known, value, table, cost, w)), "Partial refusal")
            return {"probes": probes, "withheld": True}, None
        require(
            guest.STACK <= addr <= guest.LAB + guest.CELL - PROGRAM.size,
            "Bad code address",
        )
        code = self.port.peek(addr, PROGRAM.size)
        require(code == expected_code(table), "Unrecognized callback")
        return {
            "probes": probes,
            "known": known,
            "value": value,
            "table": table,
            "services": cost,
            "extra": w,
        }, code

    def learn(self, intervene, answer, budget=audit.BUDGET):
        choice, code = self.search(
            8 * intervene + budget, answer, budget, range(64 if intervene else 32), 128
        )
        if code is not None:
            w = choice.pop("extra")
            require(w == 255 or w < 32, "Invalid witness")
            choice["witness"] = None if w == 255 else [w & 15, w >> 4, 1 - (w >> 4)]
        return choice, code


def invoke(port, wire, phase, completed):
    result = guest.callback(
        port,
        phase,
        bytes([wire, completed]),
        guest.RAM,
        stop=guest.CODE + PROGRAM.size - 4,
    )
    require(result in (0, 1), "Missing decision")
    return result


def measure(port, table):
    transitions = []
    for key in range(12):
        mode = key % 6 // 2
        port.poke(guest.RAM, bytes([int(mode > 0)]))
        action = invoke(port, key & 1, key // 6, int(mode == 2))
        memory = port.peek(guest.RAM, 1)[0]
        require(action == memory == table >> key & 1, "Wrong decision or history")
        transitions.append([action, memory])
    return transitions


def native(port, exe, model, slack, ack, transitions, factory):
    frames = [frame for frame, fault in device.frames("thinkpad") if fault is None]
    forwarded = bytearray()
    port.poke(guest.RAM, b"\0")
    row = feedback.episode(
        model,
        slack,
        ack,
        TICKS,
        16,
        0,
        lambda bit, phase, done: invoke(port, bit, phase, done),
        packets=dict(zip(TICKS, frames, strict=True)),
        factory=factory,
        forward=forwarded.extend,
    )
    require(
        row
        == feedback.replay(model, slack, ack, transitions, TICKS, 16, factory=factory),
        "Measured transitions disagree with the continuous stream",
    )
    row.update(device.receipt(exe, frames, forwarded))
    return row


def execute(port, exe, programs, row, code, slack, ack, factory):
    table = row["selection"]["table"]
    model = row["model"]
    key = str(table)
    port.poke(guest.CODE, code)
    try:
        require(port.peek(guest.CODE, len(code)) == code, "Code readback failed")
        if key not in programs:
            programs[key] = {
                "sha256": sha256(code).hexdigest(),
                "transitions": measure(port, table),
            }
        require(sha256(code).hexdigest() == programs[key]["sha256"], "Program changed")
        transitions = programs[key]["transitions"]
        row["native"] = native(port, exe, model, slack, ack, transitions, factory)
    finally:
        guest.withdraw(port)
    row["replay"] = feedback.patterns(model, slack, ack, transitions, factory=factory)


def trial(resident, exe, programs, model, slack, ack, intervene):
    port = resident.port
    choice, code = resident.learn(intervene, lambda q: feedback.probe(model, q))
    row = {
        "model": model,
        "slack": slack,
        "feedback": ack,
        "intervene": intervene,
        "selection": choice,
    }
    if code is not None:
        # The proposal is frozen. Neither member of this pair goes back
        # to the resident or touches the scoring device.
        if choice["witness"] is not None:
            q = choice["witness"][0]
            row["observed"] = [feedback.probe(model, q), feedback.probe(model, q | 32)]
        execute(port, exe, programs, row, code, slack, ack, feedback.Peer)
    require(
        choice == audit.select(model, slack, ack, intervene),
        f"Search disagreement on {model}, slack {slack}, feedback {ack}, intervention {intervene}",
    )
    return row


def run(port, image, exe, *, pair=False):
    checker = guest.load_checker(port, image)
    names = feedback.PAIR if pair else (*feedback.FAMILY, *feedback.EXTRAS)
    programs, refusals, trials = {}, {}, []
    for slack in (0, 1):
        for ack in (0, 1):
            resident = Resident(port, image, a0=slack, a1=ack)
            if not refusals:
                for reason, value in (("missing", 255), ("impossible", 2)):
                    result, code = resident.learn(1, lambda q, v=value: v)
                    require(
                        code is None and len(result["probes"]) == 1, "Expected refusal"
                    )
                    refusals[reason] = result
            for model in names:
                for intervene in (0, 1):
                    trials.append(
                        trial(resident, exe, programs, model, slack, ack, intervene)
                    )
    return {
        "checker": checker,
        "budget": audit.BUDGET,
        "programs": programs,
        "trials": trials,
        "refusals": refusals,
        "stack_changed_bytes_from_top": guest.stack_depth(port),
        "audit": audit.sweep(),
    }


def compare(result):
    """Report the in-family trials. Keep the two longer histories separate."""
    for slack, ack, intervene in product(range(2), repeat=3):
        group = [
            r
            for r in result["trials"]
            if r["model"] in feedback.FAMILY
            and (r["slack"], r["feedback"], r["intervene"]) == (slack, ack, intervene)
        ]
        questions = [p[0] for r in group for p in r["selection"]["probes"]]
        active = [r for r in group if "native" in r]
        pairs = [r for r in active if "observed" in r]
        yield {
            "slack": slack,
            "feedback": ack,
            "intervene": intervene,
            "trials": len(group),
            "withheld": len(group) - len(active),
            "observations": len(questions),
            "calibration_reads": sum(map(audit.reads, questions)),
            "ambiguous": sum(r["selection"]["known"] != 127 for r in active),
            "pairs": len(pairs),
            "wrong": sum(r["observed"] != r["selection"]["witness"][1:] for r in pairs),
            "optimal": sum(
                r["replay"]["services"] == audit.best((r["model"],), slack, ack)[0]
                for r in active
            ),
            "fixture_services": sum(r["native"]["services"] for r in active),
            "fixture_failed": sum(
                not (r["native"]["ok"] and r["native"]["intact"]) for r in active
            ),
            **{
                k: sum(r["replay"][k] for r in active)
                for k in ("streams", "services", "failed", "missed", "late")
            },
        }


def injections(q):
    return [t for t in range(4) if q & (1 << t)]


def explain(result, trace):
    print(
        f"{result['checker']['bytes']} planner bytes, {len(result['programs'])} distinct {PROGRAM.size}-byte handlers"
    )
    print("RV64 trials on modeled devices, with up to four observations each")
    print(
        "slack  feedback  intervene  trials  held  probes  pairs  wrong  fixture reads/fails  replay reads/fails"
    )
    for r in compare(result):
        print(
            f"{r['slack']:3} {r['feedback']:8} {r['intervene']:10} {r['trials']:8} {r['withheld']:5} "
            f"{r['observations']:6} {r['pairs']:6} {r['wrong']:6} "
            f"{r['fixture_services']:11}/{r['fixture_failed']:<5} {r['services']:13}/{r['failed']}"
        )
    for row in result["trials"]:
        m = row["model"]
        s = row["selection"]
        if m in feedback.EXTRAS:
            outcome = "withheld"
            if "native" in row:
                outcome = (
                    f"missed {row['native']['missed']}, late {row['native']['late']}, "
                    f"{row['replay']['failed']} failed replays"
                )
            print(
                f"  {m}, slack {row['slack']}, feedback {row['feedback']}, "
                f"intervention {row['intervene']}, {outcome}"
            )
        elif (
            trace
            and m in feedback.PAIR
            and not row["slack"]
            and row["feedback"]
            and row["intervene"]
        ):
            print(f"  Slot {m}, immediate delivery")
            for q, reply, known, _ in s["probes"]:
                action = "read" if q & 32 else "skip"
                field = "tag" if q & 16 else "wire"
                print(
                    f"    {128 >> known.bit_count():3} possible, inject at {injections(q)}, {action} at 2, {field} {reply} at 3"
                )
            if "native" not in row:
                print("    Withheld")
                continue
            if s["witness"]:
                q, a, b = s["witness"]
                print(
                    f"    Inject at {injections(q)}. Predicted {a} without a read and {b} with one, observed {row['observed']}"
                )
            print(
                f"    {128 >> s['known'].bit_count()} possible, table {s['table']:#05x}, "
                f"{row['native']['services']} requests, {len(row['native']['delivered'])} delivered"
            )
