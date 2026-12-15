"""Learn a cache index from the address stream and push pure decisions into reads."""
from dataclasses import dataclass
from hashlib import sha256
from statistics import median
import struct
import time

from ..decisions import Failure, MASK, Sample, check, compile_rules
from ..optimization import OPS
from .machine import BLOCK, INSTALL, SECTOR

WINDOW = 32
RELATIONS = ("==", "!=", "<", ">=", ">", "<=")


def index(block, mask):
    result = 0
    while mask:
        bit = mask & -mask
        result ^= block >> (bit.bit_length() - 1)
        mask ^= bit
    return result & 511


def conflicts(keys, mask):
    slots = {}
    count = 0
    for key in keys:
        node, revision, block = key
        slot = (node * 131 ^ index(block, mask)) & 511
        count += slots.get(slot) != key
        slots[slot] = key
    # Occupancy breaks ties when every cyclic access still misses.
    return count, -len(slots)


def misses(keys, mask):
    return conflicts(keys, mask)[0]


def search(keys):
    """Grow an XOR expression while a new slice removes observed collisions."""
    compulsory = len(set(keys))
    return grow(lambda mask: conflicts(keys, mask), compulsory)


def grow(evaluate, minimum):
    """Minimize a caller's lexicographic cost over XORs of shifted slices."""
    mask = 1
    loss = evaluate(mask)
    while loss[0] > minimum:
        score, candidate = min((evaluate(mask | 1 << bit), mask | 1 << bit)
                               for bit in range(1, 24))
        if score >= loss:
            break
        mask, loss = candidate, score
    return mask


@dataclass(frozen=True)
class Plan:
    mask: int = 1
    fused: bool = False


class RecordRule:
    """Signed rule inputs are little-endian unsigned readings biased by 32768."""

    def __init__(self, interface, rules, fields, parameter):
        compile_rules(interface, rules)
        if (parameter in fields or set(fields) | {parameter} != set(interface.inputs)
                or any(type(k) is not int or k < 0 or k >= SECTOR or k % 2 for k in fields.values())):
            raise ValueError("Bind every input to an aligned sector word or the parameter")
        self.offsets = tuple(fields.get(k) for k in interface.inputs)
        self.tests = []
        wire = bytearray()
        for left, relation, right, name in rules:
            if left not in fields:
                raise ValueError("The left operand must be a sector word")
            if type(right) is int:
                kind, rhs, other = 2, right+32768, None
            else:
                kind, rhs = (1, 0) if right == parameter else (0, fields[right])
                other = interface.inputs.index(right)
            action = interface.actions.index(name)
            wire.extend(struct.pack("<HBBHH", fields[left], RELATIONS.index(relation), kind, rhs, action))
            self.tests.append((interface.inputs.index(left), OPS[relation], other, right, action))
        self.wire = bytes(wire)

    def values(self, data, arg):
        return tuple((arg if k is None else struct.unpack_from("<H", data, k)[0])-32768
                     for k in self.offsets)

    def reference(self, values):
        for i, test, j, right, action in self.tests:
            if test(values[i], right if j is None else values[j]):
                return action
        return 0


class Optimizer:
    """One owner per drive. Only completed requests may trigger a trial."""

    def __init__(self, disk, rule=None, *, placement=True, fusion=True):
        self.placement, self.fusion = placement, fusion
        self.disk, self.rule = disk, rule
        self.active = Plan()
        self.binding = None
        self.calls = 0
        self.trial = None
        self.blocked = set()
        self.window = []

    def note(self, event, **state):
        self.disk.log.note("Kernel " + event, source="controller",
                           state=dict(calls=self.calls, mask=self.active.mask,
                                      fused=self.active.fused, **state))

    def install(self, plan):
        wire = struct.pack("<I", plan.mask) + (self.rule.wire if plan.fused else b"")
        slot, decision = self.disk.request(INSTALL, payload=wire)
        self.active = plan
        self.binding = self.disk.kernel
        self.note("installed", spec=wire.hex(), slot=slot.hex(), decision=decision.hex(),
                  digest=sha256(slot+decision).hexdigest())

    def observe(self, key, elapsed, decision, hit):
        self.calls += 1
        self.window.append((key, elapsed, decision, hit))
        if len(self.window) < WINDOW:
            return
        keys, times, waits, hits = zip(*self.window)
        self.window.clear()
        cost = int(median(times))
        saved = int(median(waits))
        self.note("sample", median_ns=cost, decision_ns=saved, hits=sum(hits))
        if self.trial:
            previous, before = self.trial
            self.trial = None
            if cost * 100 <= before * 95:
                self.note("retained", before_ns=before, after_ns=cost)
            else:
                self.note("outscored", before_ns=before, after_ns=cost)
                self.blocked.add(self.active)
                self.install(previous)
            return

        train, test = keys[:WINDOW//2], keys[WINDOW//2:]
        mask = self.active.mask
        prior = misses(test, mask)
        # Only search if there are avoidable misses. Test on later requests
        # the search never saw before spending a cold-cache transition.
        if self.placement and misses(train, mask) > len(set(train)):
            candidate = search(train)
            if misses(test, candidate) < prior:
                mask = candidate
        fuse = self.active.fused or (self.fusion and self.rule is not None and saved * 5 >= cost)
        proposed = Plan(mask, fuse)
        if proposed != self.active and proposed not in self.blocked:
            self.note("proposed", next_mask=mask, next_fused=fuse, misses=prior,
                      predicted=misses(test, mask), decision_ns=saved, median_ns=cost)
            old = self.active
            self.install(proposed)
            self.trial = old, cost


class Records:
    """A read and a mask-checked action. The independent interpreter may only veto."""

    def __init__(self, disk, interface, rules, fields, parameter, *, placement=True, fusion=True):
        if disk.synthesis or disk.learner:
            raise ValueError("Use a dedicated record drive")
        self.rule = RecordRule(interface, rules, fields, parameter)
        self.optimizer = Optimizer(disk, self.rule, placement=placement, fusion=fusion)
        self.native = disk.workshop.bind_rules(interface, rules)
        self.disk = disk
        self.fused = 0
        self.disabled = False

    def read(self, node, fd, offset, arg, allowed):
        if (type(arg) is not int or not 0 <= arg <= 65535 or offset < 0 or offset % 2
                or offset % BLOCK + SECTOR > BLOCK):
            raise ValueError("Expected an aligned sector within a block and a 16-bit input")
        opt = self.optimizer
        start = time.monotonic_ns()
        hits = self.disk.counters["hits"]
        if opt.binding is not None and opt.binding is not self.disk.kernel and not self.disabled:
            self.disabled = True
            opt.note("superseded", at=opt.calls+1)
        fused = opt.active.fused and not self.disabled
        if fused:
            data, action = self.disk.record(node, fd, offset, arg, spin=25, ready=True)
        else:
            data = self.disk.read(node, fd, offset, SECTOR, binding=opt.binding, spin=25, ready=True)
            if len(data) != SECTOR:
                raise ValueError("Short sector")
        values = self.rule.values(data, arg)
        expected = self.rule.reference(values)
        if fused and (action != expected or not allowed & (1 << action)):
            self.disabled = True
            opt.note("rejected", at=opt.calls+1)
            fused = False
        if fused:
            decision = 0
            self.fused += 1
        else:
            now = time.monotonic_ns()
            words = [len(values), *(v & MASK for v in values)]
            action = check(self.native(words, 25_000), Sample(opt.calls+1, values, allowed))
            if action != expected:
                raise Failure("Record rule disagrees with executable")
            decision = time.monotonic_ns()-now
        if not self.disabled:
            opt.observe((node, self.disk.opens, offset//BLOCK), time.monotonic_ns()-start,
                        decision, self.disk.counters["hits"] > hits)
        return data, action
