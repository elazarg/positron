"""Score one session of the hosted x86 world from recorded evidence. Pure functions, no I/O.

The basis of every verdict is the independent client's own log: the keys it
pressed and the screens it read from the virtual machine, each with a time.
The relay's journal, the worker's journal and the supervisor's event list are
used for two things only. They say whether the fixture really did what the
term is about (a worker killed between an input and its result, say). And
they are checked against the client: a receipt that claims an effect the
client never saw fails the run. They never turn a client-visible failure
into a pass.

Every term returns `pass`, `fail` or `unknown`. `unknown` means the evidence
needed for the term is missing or the fixture did not produce the situation.
It is never a pass and never a claim that nothing went wrong.

All times are `time.monotonic()` on one host. That is a property of this
rehearsal: two real computers do not share a clock.
"""
from __future__ import annotations

from harness import x86_world as world
from harness.x86_operator import OPS

LIMITS = dict(
    budget=5.0,     # seconds from a key press to its result on the display, nothing replaced
    unseen=12.0,    # the same for a key the worker has no rule for
    recovery=20.0,  # the same when a worker or a relay is replaced in between
    outage=3.0,     # a disconnect is an absence at least this long
    slack=1.5,      # tolerance when comparing a reported gap with the supervisor's times
)
SHOWN = {"set": "returned", "add": "returned", "xor": "returned", "run": "returned",
         "fault": "fault", "spin": "preempted", "park": "parked", "load": "loaded"}
TERMS = ("healthy", "unseen", "worker_replacement", "relay_replacement", "both", "disconnect")


def verdict(kind, reasons, **measures):
    return dict(verdict=kind, reasons=list(reasons), measures=measures)


# ---------------------------------------------------------------------------
# What the client saw.

def analyse(client):
    """Turn the client's log into presses, steps and gaps in its own coverage.

    A step is one advance of NEXT as the display showed it. Each step is
    matched to the oldest unanswered key press with the same first digit, or
    left unmatched. `missing` lists what the log cannot establish.
    """
    missing = []
    if not client:
        return dict(missing=["no client log"], presses=[], steps=[], sessions=[], rejections=[], blind=[],
                    unobserved=[], screens=0, samples=0, span=None)
    if client[0].get("type") != "start":
        missing.append("client log has no start record")
    if client[-1].get("type") != "end":
        missing.append("client log has no end record: the client did not finish")
    screens = [r for r in client if r.get("type") == "screen"]
    blind = [r for r in client if r.get("type") == "blind"]
    presses = [dict(index=r["index"], key=r["key"], t=r["t"]) for r in client if r.get("type") == "press"]
    if not screens:
        missing.append("the client never read the display")
    sessions = []
    for screen in screens:
        if screen["session"] not in sessions:
            sessions.append(screen["session"])

    steps, rejections, unobserved, backwards = [], [], [], []
    resident = None
    for before, after in zip(screens, screens[1:]):
        if after["session"] != before["session"]:
            resident = None
            continue
        jump = after["next"] - before["next"]
        if jump < 0:
            backwards.append(after["t"])
        elif jump > 1:
            unobserved += range(before["next"], after["next"] - 1)
        if jump >= 1:
            key = str(OPS.index(after["last"]))
            entry = dict(sequence=after["next"] - 1, key=key, before=before["value"] if jump == 1 else None,
                         value=after["value"], state=after["state"], t=after["t"], press=None, kind=None)
            if jump == 1:
                law = world.step(before["value"], resident, key)
                entry["legal"] = bool(law and law["value"] == after["value"]
                                      and SHOWN[after["last"]] == after["state"])
                if law and key == "7":
                    resident = law["resident"]
            else:
                entry["legal"] = None   # the step before it was never seen, so neither was its input value
                if key == "7":
                    resident = world.BOOST
            steps.append(entry)
        elif (after["state"] == "rejected" and after["entry"] == ""
              and (before["state"] != "rejected" or before["entry"] != "")):
            rejections.append(dict(t=after["t"], next=after["next"]))

    def shown_at(t):
        """The newest screen the client held at time t."""
        current = None
        for screen in screens:
            if screen["t"] > t:
                break
            current = screen
        return current

    for press in presses:
        screen = shown_at(press["t"])
        press["typeahead"] = bool(screen and screen["entry"])
        press["outcome"], press["step"], press["latency"], press["unseen"] = "absent", None, None, False
    # Take what the display showed in order. A step answers the oldest unanswered press of its
    # key made before it. A rejection answers every unanswered press since the last key that
    # was pressed into an empty entry: those are the keys the rejected entry held.
    quiet = [r for r in client if r.get("type") == "quiet"]
    happened = sorted([(e["t"], 0, "step", e) for e in steps] + [(r["t"], 1, "rejection", r) for r in rejections]
                      + [(r["t"], 2, "quiet", r) for r in quiet], key=lambda item: item[:2])
    for _, _, kind, entry in happened:
        waiting = [p for p in presses if p["outcome"] == "absent" and p["t"] <= entry["t"]]
        if kind == "quiet":
            # The client never saw this key in the entry. For half a second after pressing it,
            # every reading said CODE REJECTED with the entry empty. The key is gone unapplied.
            for press in waiting:
                if press["index"] == entry["index"]:
                    press.update(outcome="rejected", latency=None, unseen=True)
            continue
        if kind == "rejection":
            heads = [p["t"] for p in presses if not p["typeahead"] and p["t"] <= entry["t"]]
            for press in waiting:
                if heads and press["t"] >= heads[-1]:
                    press.update(outcome="rejected", latency=round(entry["t"] - press["t"], 4))
            continue
        chosen = next((p for p in waiting if p["key"] == entry["key"]), None)
        if chosen is None:
            answered = [p for p in presses if p["outcome"] == "applied"]
            entry["kind"] = "repeat" if answered and answered[-1]["key"] == entry["key"] else "intervention"
            continue
        chosen.update(outcome="applied", step=entry["sequence"], latency=round(entry["t"] - chosen["t"], 4))
        entry.update(press=chosen["index"], kind="input")
    # Whether a key had a meaning is judged in the state shown when it was pressed.
    resident = None
    known = iter(sorted(steps, key=lambda s: s["t"]))
    upcoming = next(known, None)
    for press in presses:
        while upcoming and upcoming["t"] <= press["t"]:
            if upcoming["key"] == "7":
                resident = world.BOOST
            upcoming = next(known, None)
        screen = shown_at(press["t"])
        press["valid"] = bool(screen) and world.step(screen["value"], resident, press["key"]) is not None

    if backwards:
        missing.append("NEXT went backwards on the display")
    span = (client[0].get("t"), client[-1].get("t")) if client else None
    end = client[-1] if client[-1].get("type") == "end" else {}
    return dict(missing=missing, presses=presses, steps=steps, sessions=sessions, rejections=rejections,
                blind=[dict(t=b["t"], until=b["until"], kind=b.get("kind", "gap")) for b in blind],
                unobserved=unobserved, screens=len(screens), samples=end.get("samples", 0), span=span,
                period=client[0].get("period") if client and client[0].get("type") == "start" else None,
                max_gap=end.get("max_gap"))


def _blind_during(seen, start, stop):
    return [b for b in seen["blind"] if b["t"] < stop and b["until"] > start]


def continuity(seen):
    """Is this one world, with every key applied once and nothing else done to it?

    Returns a verdict and counts. Keys pressed while the display already
    showed a held key are type-ahead: the stated policy drops them, so they
    are neither lost nor required.
    """
    presses, steps = seen["presses"], seen["steps"]
    normal = [p for p in presses if not p["typeahead"]]
    lost = [p for p in normal if p["valid"] and p["outcome"] != "applied"]
    repeated = [s for s in steps if s["kind"] == "repeat"]
    interventions = [s for s in steps if s["kind"] == "intervention"]
    illegal = [s for s in steps if s["legal"] is False]
    typeahead_applied = [p for p in presses if p["typeahead"] and p["outcome"] == "applied"]
    void_unanswered = [p for p in normal if not p["valid"] and p["outcome"] == "absent"]
    void_applied = [p for p in normal if not p["valid"] and p["outcome"] == "applied"]
    counts = dict(inputs=len(normal), applied=sum(p["outcome"] == "applied" for p in normal),
                  lost_inputs=len(lost), repeated_inputs=len(repeated), interventions=len(interventions),
                  illegal_steps=len(illegal), typeahead=sum(p["typeahead"] for p in presses),
                  typeahead_applied=len(typeahead_applied), void_keys=sum(not p["valid"] for p in normal),
                  rejections=len(seen["rejections"]), sessions=len(seen["sessions"]))
    failures = []
    if len(seen["sessions"]) > 1:
        failures.append(f"the display showed {len(seen['sessions'])} sessions: the world was restarted")
    failures += [f"key {p['key']} (press {p['index']}) was never applied"
                 + (": the gate rejected its code" if p["outcome"] == "rejected" else "") for p in lost]
    failures += [f"NEXT {s['sequence']} repeated key {s['key']} with no new press" for s in repeated]
    failures += [f"NEXT {s['sequence']} was a command no key asked for" for s in interventions]
    failures += [f"NEXT {s['sequence']} key {s['key']} gave {s['value']}, not what the world's law gives"
                 for s in illegal]
    failures += [f"type-ahead key {p['key']} (press {p['index']}) was applied" for p in typeahead_applied]
    failures += [f"key {p['key']} (press {p['index']}) has no meaning here and was neither applied nor rejected"
                 for p in void_unanswered]
    failures += [f"key {p['key']} (press {p['index']}) has no meaning here and was applied" for p in void_applied]
    if failures:
        return verdict("fail", failures, **counts)
    gaps = list(seen["missing"])
    if seen["unobserved"]:
        gaps.append(f"NEXT {seen['unobserved']} passed between two readings of the display")
    if not normal:
        gaps.append("the client pressed no key")
    if gaps:
        return verdict("unknown", gaps, **counts)
    return verdict("pass", [], **counts)


def _timely(seen, presses, limit, what):
    """Check an upper bound on latency. A late result seen through a blind interval is unknown."""
    late, unsure = [], []
    for press in presses:
        if press["latency"] is None or press["latency"] <= limit:
            continue
        note = f"{what} key {press['key']} (press {press['index']}) took {press['latency']} s, over {limit} s"
        if _blind_during(seen, press["t"], press["t"] + press["latency"]):
            unsure.append(note + ", and the client could not read the display for part of that time")
        else:
            late.append(note)
    return late, unsure


def _latencies(presses):
    values = sorted(p["latency"] for p in presses if p["outcome"] == "applied")
    if not values:
        return dict(count=0)
    return dict(count=len(values), min=values[0], median=values[len(values) // 2], max=values[-1])


# ---------------------------------------------------------------------------
# What the supervisor did. Events after `teardown` are cleanup.

def fixture(events):
    if events is None:
        return None
    done = next((e["t"] for e in events if e.get("type") == "teardown"), float("inf"))
    live = [e for e in events if e.get("t", 0) < done]
    result = {}
    for role in ("worker", "relay"):
        result[role] = dict(spawns=[e for e in live if e.get("type") == "spawn" and e.get("role") == role],
                            signals=[e for e in live if e.get("type") == "signal" and e.get("role") == role])
    return result


def _removals(fix, role):
    """Each process of this role the supervisor took out of service, with its successor's start.

    The first STOP or KILL of a process counts. Killing a process that was
    already stopped or replaced removes nothing that was serving.
    """
    out, gone = [], set()
    for signal in fix[role]["signals"]:
        if signal["signal"] not in ("KILL", "STOP") or signal["name"] in gone:
            continue
        gone.add(signal["name"])
        after = [s for s in fix[role]["spawns"] if s["t"] >= signal["t"]]
        out.append(dict(name=signal["name"], t=signal["t"], signal=signal["signal"],
                        successor=after[0] if after else None))
    return out


def _combine(base, extra_fail, extra_unknown, **measures):
    measures = {**base["measures"], **measures}
    if base["verdict"] == "fail" or extra_fail:
        return verdict("fail", base["reasons"] * (base["verdict"] == "fail") + extra_fail, **measures)
    if base["verdict"] == "unknown" or extra_unknown:
        return verdict("unknown", base["reasons"] + extra_unknown, **measures)
    return verdict("pass", [], **measures)


def healthy(evidence, limits=LIMITS):
    """Nothing is replaced and nothing intervenes. Every key shows its result within the budget."""
    seen = analyse(evidence.get("client"))
    base = continuity(seen)
    fix = fixture(evidence.get("events"))
    normal = [p for p in seen["presses"] if not p["typeahead"]]
    late, unsure = _timely(seen, normal, limits["budget"], "")
    fail, unknown = list(late), list(unsure)
    if fix is None:
        unknown.append("no supervisor record: cannot say that nothing was replaced")
    elif any(_removals(fix, role) or len(fix[role]["spawns"]) != 1 for role in fix):
        unknown.append("not a healthy fixture: a worker or relay was stopped or started more than once")
    if base["measures"].get("typeahead"):
        unknown.append("not a healthy fixture: the client pressed a key while another was held")
    return _combine(base, fail, unknown, latency=_latencies(normal))


def unseen(evidence, limits=LIMITS):
    """A key the worker had no rule for is applied once, correctly, within the longer budget."""
    seen = analyse(evidence.get("client"))
    base = continuity(seen)
    worker = evidence.get("worker")
    fail, unknown, first, repeat = [], [], [], []
    if worker is None:
        unknown.append("no worker journal: cannot say which interaction the worker had not seen")
    else:
        novel = [r for r in worker if r.get("type") == "decision" and r.get("source") == "adviser"]
        if not novel:
            unknown.append("the worker answered every key from rules it already had")
        for record in novel:
            if record.get("void"):
                continue
            sequence = record.get("next")
            step = next((s for s in seen["steps"]
                         if type(sequence) is int and s["sequence"] == sequence), None)
            press = step and next((p for p in seen["presses"] if p["index"] == step["press"]), None)
            if (not press or press["outcome"] != "applied" or press["step"] != sequence
                    or press["key"] != record.get("input") or step["legal"] is not True
                    or ("session" in record and record["session"] not in seen["sessions"])):
                unknown.append(f"the worker's new decision at NEXT {sequence} matches no key the client "
                               "pressed and saw applied")
                continue
            if any(p["key"] == press["key"] and p["index"] < press["index"]
                   and p["outcome"] == "applied" for p in seen["presses"]):
                unknown.append(f"key {press['key']} was already applied before NEXT {sequence}")
                continue
            first.append(press)
            repeat += [p for p in seen["presses"] if p["key"] == press["key"] and p["index"] > press["index"]
                       and p["outcome"] == "applied" and not p["typeahead"]]
        if not first and not unknown:
            unknown.append("no new key was seen applied by the client")
        late, unsure = _timely(seen, first, limits["unseen"], "unseen")
        fail += late
        unknown += unsure
        late, unsure = _timely(seen, repeat, limits["budget"], "repeated")
        fail += late
        unknown += unsure
    return _combine(base, fail, unknown, first=_latencies(first), repeat=_latencies(repeat),
                    unseen_keys=sorted({p["key"] for p in first}))


def _worker_windows(evidence, seen, fix):
    """For each worker taken out of service: was it holding an input it had not answered?"""
    worker = evidence.get("worker")
    windows, unknown = [], []
    for removal in _removals(fix, "worker"):
        mine = [r for r in worker if r.get("worker") == removal["name"]]
        held = [r for r in mine if r.get("type") == "observation" and r.get("input") is not None
                and r["t"] <= removal["t"]]
        if not held:
            unknown.append(f"worker {removal['name']} was stopped before it received any input")
            continue
        last = held[-1]
        step = next((s for s in seen["steps"] if s["sequence"] == last["next"]), None)
        if step is None:
            unknown.append(f"the client never saw NEXT {last['next']}, the input worker {removal['name']} held")
            continue
        if step["t"] <= removal["t"]:
            unknown.append(f"worker {removal['name']} was stopped after its result for NEXT {last['next']} "
                           "was already on the display: the fixture missed the window")
            continue
        if removal["successor"] is None:
            unknown.append(f"no successor was started after worker {removal['name']}")
            continue
        late = [e for e in fix["worker"]["signals"] if e["signal"] == "CONT" and e["name"] == removal["name"]]
        windows.append(dict(worker=removal["name"], sequence=last["next"], key=last["input"],
                            stopped=removal["t"], applied=step["t"], press=step["press"],
                            late_reply=late[0]["t"] if late else None))
    return windows, unknown


def worker_replacement(evidence, limits=LIMITS):
    """A worker dies holding an input. Its successor's answer is applied once; the old one's is not."""
    seen = analyse(evidence.get("client"))
    base = continuity(seen)
    fix = fixture(evidence.get("events"))
    if fix is None or evidence.get("worker") is None:
        return _combine(base, [], ["no supervisor record or no worker journal: cannot place the replacement"])
    windows, unknown = _worker_windows(evidence, seen, fix)
    if not windows and not unknown:
        unknown.append("no worker was replaced")
    presses = [p for p in seen["presses"] if p["index"] in {w["press"] for w in windows}]
    late, unsure = _timely(seen, presses, limits["recovery"], "interrupted")
    fail = list(late)
    for window in windows:
        if window["late_reply"] is not None:
            after = [s for s in seen["steps"] if s["t"] > window["late_reply"] and s["kind"] != "input"]
            fail += [f"NEXT {s['sequence']} changed after the old worker's late reply" for s in after]
    return _combine(base, fail, unknown + unsure, replaced=len(windows),
                    late_replies=sum(w["late_reply"] is not None for w in windows),
                    recovery=_latencies(presses))


def receipts(relay):
    """The last finished word the relay's journal has for each sequence of each session."""
    final = {}
    for record in relay or []:
        if record.get("type") == "receipt":
            final[(record["session"], record["sequence"])] = record
    return final


def _truthful(evidence, seen):
    """Compare what the relay's receipts claim with what the client saw. Unknown is allowed."""
    fail, unknown, counts = [], [], dict(committed=0, unknown=0, not_applied=0)
    session = seen["sessions"][0] if seen["sessions"] else None
    final = {seq: r for (s, seq), r in receipts(evidence.get("relay")).items() if s == session}
    steps = {s["sequence"]: s for s in seen["steps"]}
    for sequence, record in sorted(final.items()):
        step = steps.get(sequence)
        if record["outcome"] == "committed":
            counts["committed"] += 1
            if sequence in seen["unobserved"]:
                continue
            if step is None:
                fail.append(f"receipt says NEXT {sequence} was applied; the display never showed it")
            elif (world.key_of(record["command"]) != step["key"]
                  or (record["reply"] or {}).get("value") != step["value"]):
                fail.append(f"receipt for NEXT {sequence} does not describe what the display showed")
        elif record["outcome"] == "unknown":
            counts["unknown"] += 1
        else:
            counts["not_applied"] += 1
            if record["outcome"] in ("rejected", "withdrawn") and step is not None:
                fail.append(f"receipt says NEXT {sequence} was not applied; the display showed it applied")
    for sequence in steps:
        if sequence not in final:
            fail.append(f"the display showed NEXT {sequence} applied and the relay has no receipt for it")
    return fail, unknown, counts


def _relay_windows(evidence, seen, fix):
    relay = evidence.get("relay")
    windows, unknown = [], []
    attaches = [r for r in relay if r.get("type") == "attach"]
    for removal in _removals(fix, "relay"):
        mine = [r for r in relay if r.get("relay") == removal["name"] and r.get("t", 0) <= removal["t"]]
        intents = {r["sequence"] for r in mine if r.get("type") == "intent"}
        finished = {r["sequence"] for r in mine if r.get("type") == "receipt"}
        attach = next((a for a in attaches if a["t"] > removal["t"]), None)
        if attach is None:
            unknown.append(f"no relay attached after {removal['name']} was stopped")
            continue
        after = [s for s in seen["steps"] if s["t"] > attach["t"] and s["kind"] == "input"]
        if not after:
            unknown.append(f"no key was applied through the relay that followed {removal['name']}")
            continue
        windows.append(dict(relay=removal["name"], stopped=removal["t"], attached=attach["t"],
                            successor=attach["relay"], in_flight=sorted(intents - finished),
                            resolved=attach.get("resolved", [])))
    return windows, unknown


def relay_replacement(evidence, limits=LIMITS):
    """A relay dies. A new process attaches to the same machine, and its receipts stay truthful."""
    seen = analyse(evidence.get("client"))
    base = continuity(seen)
    fix = fixture(evidence.get("events"))
    if fix is None or evidence.get("relay") is None:
        return _combine(base, [], ["no supervisor record or no relay journal: cannot place the replacement"])
    windows, unknown = _relay_windows(evidence, seen, fix)
    if not windows and not unknown:
        unknown.append("no relay was replaced")
    fail, more, counts = _truthful(evidence, seen)
    normal = [p for p in seen["presses"] if not p["typeahead"]]
    late, unsure = _timely(seen, normal, limits["recovery"], "")
    return _combine(base, fail + late, unknown + more + unsure, replaced=len(windows),
                    in_flight=sum(bool(w["in_flight"]) for w in windows), receipts=counts,
                    latency=_latencies(normal))


def both(evidence, limits=LIMITS):
    """A worker and a relay are each replaced in one session of one world."""
    one, two = worker_replacement(evidence, limits), relay_replacement(evidence, limits)
    measures = dict(worker=one["measures"], relay=two["measures"])
    for kind in ("fail", "unknown"):
        reasons = [r for part in (one, two) if part["verdict"] == kind for r in part["reasons"]]
        if reasons:
            return verdict(kind, list(dict.fromkeys(reasons)), **measures)
    return verdict("pass", [], **measures)


def _reported(relay, start, stop, slack):
    """Do the absences the relays journaled, taken together, cover start..stop?

    A worker's absence is journaled by the relay that saw it leave and come
    back. A relay's absence is journaled by its successor. When both were
    gone the two records meet end to end, so they are merged before looking.
    """
    spans = []
    for record in relay:
        gap = record.get("gap") if record.get("type") == "attach" else record if record.get("type") == "gap" else None
        if gap and gap.get("from") is not None:
            spans.append((gap["from"], gap["to"]))
    spans.sort()
    merged = []
    for begin, end in spans:
        if merged and begin <= merged[-1][1] + slack:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((begin, end))
    return next((span for span in merged if span[0] <= start + slack and span[1] >= stop - slack), None)


def disconnect(evidence, limits=LIMITS):
    """The offline policy: the display keeps the world, the gate holds one key, the rest is reported."""
    seen = analyse(evidence.get("client"))
    base = continuity(seen)
    fix = fixture(evidence.get("events"))
    relay = evidence.get("relay")
    if fix is None:
        return _combine(base, [], ["no supervisor record: cannot place the disconnect"])
    outages = [dict(role=role, **r) for role in ("worker", "relay") for r in _removals(fix, role)
               if r["successor"] and r["successor"]["t"] - r["t"] >= limits["outage"]]
    fail, unknown, held_presses, dropped, reported = [], [], {}, 0, 0
    if not outages:
        unknown.append(f"no worker or relay was absent for {limits['outage']} s")
    for outage in outages:
        start, stop = outage["t"], outage["successor"]["t"]
        inside = [p for p in seen["presses"] if start < p["t"] < stop]
        held = [p for p in inside if not p["typeahead"]]
        if not held:
            unknown.append(f"no key was pressed while the {outage['role']} was absent")
            continue
        fail += [f"NEXT {s['sequence']} changed while the {outage['role']} was absent"
                 for s in seen["steps"] if start < s["t"] < stop]
        for press in held:
            shown = [r for r in evidence["client"] if r.get("type") == "screen" and press["t"] < r["t"] < stop]
            if not shown and _blind_during(seen, press["t"], stop):
                unknown.append(f"the client could not read the display while key {press['key']} was held")
            elif not any(r["entry"][:1] == press["key"] for r in shown) and press["valid"]:
                fail.append(f"the display did not show held key {press['key']} during the absence")
            if press["valid"] and press["outcome"] == "applied" and press["t"] + press["latency"] < stop:
                fail.append(f"key {press['key']} was applied while the {outage['role']} was absent")
            # A key held through two absences is one key. It can be served once the last one ends.
            entry = held_presses.setdefault(press["index"], dict(press=press, back=stop))
            entry["back"] = max(entry["back"], stop)
        ahead = [p for p in inside if p["typeahead"]]
        if relay is None:
            dropped += len(ahead)
            unknown.append("no relay journal: cannot say whether the gap and the dropped keys were reported")
            continue
        if _reported(relay, start, stop, limits["slack"]):
            reported += 1
        else:
            fail.append(f"the relay's journal reports no absence covering the {round(stop - start, 2)} s "
                        f"without a {outage['role']}")
        told = "".join(r["keys"] for r in relay if r.get("type") == "dropped" and r["t"] > start)
        for press in ahead:
            if press.get("counted"):
                continue                    # already looked for under the other absence it fell in
            press["counted"] = True
            dropped += 1
            if press["key"] in told:
                told = told.replace(press["key"], "", 1)
            else:
                fail.append(f"type-ahead key {press['key']} was dropped and the relay's journal does not say so")
    recovery = []
    for entry in held_presses.values():
        press = entry["press"]
        if press["outcome"] != "applied":
            continue
        took = round(press["t"] + press["latency"] - entry["back"], 4)
        recovery.append(took)
        if took > limits["recovery"]:
            note = (f"held key {press['key']} was applied {took} s after the last absent process returned, "
                    f"over {limits['recovery']} s")
            if _blind_during(seen, entry["back"], press["t"] + press["latency"]):
                unknown.append(note + ", and the client could not read the display for part of that time")
            else:
                fail.append(note)
    return _combine(base, fail, unknown, outages=len(outages), reported=reported, held=len(held_presses),
                    dropped_typeahead=dropped, recovery_seconds=sorted(recovery))


SCORERS = dict(healthy=healthy, unseen=unseen, worker_replacement=worker_replacement,
               relay_replacement=relay_replacement, both=both, disconnect=disconnect)


def score(evidence, term, limits=LIMITS):
    """One term for one session, with the coverage of the observer that the verdict rests on."""
    result = SCORERS[term](evidence, limits)
    seen = analyse(evidence.get("client"))
    result["coverage"] = dict(samples=seen["samples"], screens=seen["screens"], period=seen.get("period"),
                              max_gap=seen.get("max_gap"), blind=len(seen["blind"]),
                              blind_seconds=round(sum(b["until"] - b["t"] for b in seen["blind"]), 3),
                              unobserved=seen["unobserved"],
                              rejections_not_seen=sum(p["unseen"] for p in seen["presses"]))
    return result
