"""Ask a resident to choose probes, freeze its driver, then supply new traffic."""

from hashlib import sha256
from struct import Struct

from . import audit, controllers, device, guest
from .controllers import CHALLENGES, FAMILY, TICKS
from .guest import require

PROGRAM = Struct("<14I")
PAIR = (12, 44)  # same lag and notification, different retention


def expected_code(table):
    """Accept just the bounded callback and its two immediate fields."""
    require(0 <= table <= 65535, "Bad table")
    high, low = divmod(table, 4096)
    return PROGRAM.pack(
        0x0005C283,
        0x00129293,
        0x00054303,
        0x0062E2B3,
        0x0032F313,
        0x00658023,
        0x00361313,
        0x0062E2B3,
        ((high + (low >= 2048)) << 12) | 0x337,
        (low << 20) | 0x30313,
        0x005352B3,
        0x0012F293,
        0x02550423,
        0x00100073,
    )


def learn(port, image, slack, budget, policy, answer):
    state = guest.call(
        port,
        1,
        image.entry,
        sp=guest.LAB + guest.CELL,
        a0=slack,
        a1=budget,
        a2=int(policy == "identify"),
    )
    probes = []
    while state.pc == image.symbols["_observe"]:
        q, live = state.x[10:12]
        require(q < 32 and live and len(probes) < budget, "Invalid probe")
        require(all(row[0] != q for row in probes), "Repeated probe")
        reply = answer(q)
        probes.append([q, reply, live])
        state = guest.call(port, 1, state.pc + 4, a0=reply)
    require(state.pc == image.symbols["_selected"], "Unexpected planner exit")
    addr, live, table, services = state.x[10:14]
    if not addr:
        require(live == table == services == 0, "Partial refusal")
        return {"probes": probes, "withheld": True}, None
    require(
        guest.STACK <= addr <= guest.LAB + guest.CELL - PROGRAM.size,
        "Code outside planner stack",
    )
    code = port.peek(addr, PROGRAM.size)
    require(code == expected_code(table), "Unrecognized callback")
    return {"probes": probes, "live": live, "table": table, "services": services}, code


def invoke(port, wire, phase):
    action = guest.callback(
        port, phase, bytes([wire]), guest.RAM, stop=guest.CODE + PROGRAM.size - 4
    )
    require(action in (0, 1), "Missing service decision")
    return action


def measure(port, code, table):
    transitions = []
    for key in range(16):
        port.poke(guest.RAM, bytes([(key >> 1) & 3]))
        action = invoke(port, key & 1, key >> 3)
        history = port.peek(guest.RAM, 1)[0]
        require((action, history) == (table >> key & 1, key & 3), "Wrong transition")
        transitions.append([action, history])
    return {"sha256": sha256(code).hexdigest(), "transitions": transitions}


def native(port, exe, spec, slack, transitions):
    frames = [p for p, fault in device.frames("thinkpad") if fault is None]
    packets = dict(zip(TICKS, frames, strict=True))
    forwarded = bytearray()
    port.poke(guest.RAM, b"\0")
    row = controllers.episode(
        spec,
        slack,
        TICKS,
        16,
        0,
        lambda bit, phase: invoke(port, bit, phase),
        packets=packets,
        forward=forwarded.extend,
    )
    require(
        row == controllers.replay(spec, slack, transitions, TICKS, 16),
        "Continuous execution disagrees with measured decisions",
    )
    row["forwarded_sha256"] = sha256(forwarded).hexdigest()
    row["intact"] = forwarded == b"".join(frames)
    if row["intact"]:
        # The existing consumer requires all eleven packets, including
        # cancellation on the final multi-contact packet.
        events = device.consume(exe, forwarded)
        require(events == device.expected_events("thinkpad"), "Unexpected class events")
        row["events"] = events
    return row


def trial(port, image, exe, programs, name, slack, policy):
    spec = FAMILY[name] if isinstance(name, int) else CHALLENGES[name]
    selection, code = learn(
        port, image, slack, audit.LIMIT, policy, lambda q: controllers.probe(spec, q)
    )
    row = {"controller": name, "slack": slack, "policy": policy, "selection": selection}
    if code is not None:
        table = selection["table"]
        key = str(table)
        port.poke(guest.CODE, code)
        require(port.peek(guest.CODE, len(code)) == code, "Bad driver readback")
        try:
            if key not in programs:
                programs[key] = measure(port, code, table)
            program = programs[key]
            require(program["sha256"] == sha256(code).hexdigest(), "Changed driver")
            transitions = program["transitions"]
            row["native"] = native(port, exe, spec, slack, transitions)
        finally:
            guest.withdraw(port)
        row["replay"] = controllers.patterns(spec, slack, transitions)
    require(
        selection == audit.select(spec, slack, audit.LIMIT, policy),
        f"Independent search disagrees on {name}, slack {slack}, {policy}",
    )
    return row


def refusals(port, image):
    results = {}
    for reason, reply in (("missing", 255), ("impossible", 2)):
        selection, code = learn(
            port, image, 0, audit.LIMIT, "task", lambda q, value=reply: value
        )
        require(code is None and len(selection["probes"]) == 1, "Expected refusal")
        results[reason] = selection
    return results


def run(port, image, exe, *, pair=False):
    checker = guest.load_checker(port, image)
    names = PAIR if pair else (*audit.START, *CHALLENGES)
    programs = {}
    trials = [
        trial(port, image, exe, programs, name, slack, policy)
        for name in names
        for slack in (0, 1)
        for policy in ("task", "identify")
    ]
    return {
        "checker": checker,
        "budget": audit.LIMIT,
        "programs": programs,
        "trials": trials,
        "refusals": refusals(port, image),
        "stack_changed_bytes_from_top": guest.stack_depth(port),
        "audit": audit.sweep(),
    }


def explain(result, trace):
    print(
        f"{result['checker']['bytes']} planner bytes, {len(result['programs'])} distinct {PROGRAM.size}-byte drivers"
    )
    print("Host audit over the whole family")
    print("slack  probes allowed   services per 8192 contexts (total probes)")
    print("                       task         identify      best fixed")
    for slack in (0, 1):
        for budget in range(result["budget"] + 1):
            row = [
                f"{r['services']:4} ({r['probes']:3})"
                for r in result["audit"]["curves"]
                if r["slack"] == slack and r["budget"] == budget
            ]
            print(f"  {slack}          {budget}          " + "    ".join(row))
    print("RV64 trials with up to four probes")
    for slack in (0, 1):
        print(f"  Slack {slack}")
        for policy in ("task", "identify"):
            rows = [
                r
                for r in result["trials"]
                if isinstance(r["controller"], int)
                and r["slack"] == slack
                and r["policy"] == policy
            ]
            active = [r for r in rows if "native" in r]
            ok = sum(r["native"]["ok"] and r["native"]["intact"] for r in active)
            failed = sum(r["replay"]["failed"] for r in active)
            ambiguous = sum(r["selection"]["live"].bit_count() > 1 for r in active)
            print(
                f"  {policy:8} {ok}/{len(rows)} native streams correct, "
                f"{len(rows) - len(active)} withheld, {failed} replay failures, "
                f"{ambiguous} ambiguous"
            )
    for r in result["trials"]:
        name = r["controller"]
        if name in CHALLENGES:
            outcome = "withheld"
            if "native" in r:
                n = r["native"]
                outcome = f"missed {n['missed']}, late {n['late']}, {r['replay']['failed']} failed replays"
            print(f"  {name}  slack {r['slack']}  {r['policy']}  {outcome}")
        elif trace and name in PAIR and r["policy"] == "task":
            s = r["selection"]
            spec = FAMILY[name]
            print(f"  {spec.buffer}, slack {r['slack']}")
            for q, reply, belief in s["probes"]:
                signal = "wire" if q < 16 else "tag"
                ticks = [t for t in range(4) if q & (1 << t)]
                print(
                    f"    {belief.bit_count():2} possible, inject at {ticks}, observe {signal} {reply}"
                )
            if "live" in s:
                print(
                    f"    {s['live'].bit_count():2} possible, table {s['table']:#06x}, "
                    f"{r['native']['services']} service requests"
                )
