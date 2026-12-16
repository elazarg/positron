"""Local controller for provider trials, one-off replies and RV64 programs."""
from __future__ import annotations

import argparse
import base64
from collections import deque
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import time
from types import ModuleType

from . import abi
from .machine import MASK
from .workshop import Failure, Program, Reply, number, registers


class Services:
    """Revisable behavior. The session owns the state shared by all revisions."""

    @staticmethod
    def observe(world, task):
        pass

    @staticmethod
    def syscall(world, task):
        return world.syscall(task)

    @staticmethod
    def place(world, ready, free):
        return zip(ready, free)

    @staticmethod
    def settled(world, task, nr, result):
        """The provider wrote `result` to the caller, or None if the frame was replaced."""


def catalog(paths):
    """Pin trusted operator code before exposing the controller connection."""
    implementations = {"initial": Services}
    for path in paths:
        source = path.read_bytes()
        digest = hashlib.sha256(source).hexdigest()
        module = ModuleType("provider_" + digest)
        exec(compile(source, str(path), "exec"), module.__dict__)
        if getattr(module, "ABI", None) != 1 or not all(
                callable(getattr(module, name, None)) for name in ("syscall", "place")):
            raise ValueError(f"{path} must implement provider ABI 1")
        claims = getattr(module, "PROVIDES", ())
        if not isinstance(claims, (list, tuple)) or not all(type(n) is int and n >= 0 for n in claims):
            raise ValueError(f"{path} must declare syscall numbers as integers")
        implementations[digest] = module
    return implementations


class Control:
    """Single writer at dispatch boundaries, with generation-checked trials."""

    def __init__(self, directory, paths, workshop=None, policy=None):
        self.implementations = catalog(paths)
        self.path = directory / "control.sock"
        self.listener = None
        self.revision = 0
        self.active = "initial"
        self.previous = None
        self.expires = 0
        self.changes = []
        self.next_check = 0
        self.workshop = workshop
        self.policy = policy
        self.recent = deque(maxlen=16)
        self.watch = self.held = self.reply = None
        self.delivering = {}
        self.releases = 0
        self.outcomes = deque(maxlen=16)
        self.last_failure = None
        self.committed = ["initial"]

    def __enter__(self):
        if self.workshop or len(self.implementations) > 1:
            self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            self.listener.bind(str(self.path))
            os.chmod(self.path, 0o600)
            self.listener.listen(4)
            self.listener.setblocking(False)
        return self

    def __exit__(self, *exc):
        if self.listener:
            self.listener.close()
            self.path.unlink(missing_ok=True)

    def status(self, world):
        return {
            "revision": self.revision, "active": self.active,
            "available": {digest: list(impl.calls if isinstance(impl, Program)
                                       else getattr(impl, "PROVIDES", ()))
                          for digest, impl in self.implementations.items()},
            "trial_remaining_s": max(0, self.expires - time.monotonic()),
            "tasks": len(world.tasks), "blocked": sum(t.pending for t in world.tasks.values()),
            "syscalls": dict(world.syscalls), "unsupported": dict(world.unimplemented),
            "dispatches": dict(world.dispatches), "migrations": world.migrations,
            "file_spills": world.spills, "free_bytes": world.tree.free(),
            "provider_counts": dict(world.provider_counts),
            "provider_faults": dict(world.fault_counts), "recent_faults": list(world.faults),
            **({"evolution": {**self.evidence(), "recent": list(self.recent),
                              "watch": self.watch, "held": self.question()}}
               if self.workshop else {}),
        }

    def evidence(self):
        return {"layers": list(self.layers()), "outcomes": list(self.outcomes),
                "last_failure": self.last_failure,
                "programs": {k: {"calls": p.calls, "place": p.placement}
                             for k, p in self.implementations.items() if isinstance(p, Program)}}

    def layers(self):
        if self.previous is not None:
            yield self.active
            if not isinstance(self.implementations[self.active], Program):
                return
        yield from reversed(self.committed)

    def observe(self, world, task):
        if not self.workshop:
            return
        request = registers(task)
        self.recent.append(request)
        if self.watch and self.watch["nr"] == request[0]:
            self.held = task
            self.token = secrets.token_hex(8)
            self.since = time.monotonic()
            self.deadline = self.since + self.watch["ms"] / 1000
            self.watch = None

    def question(self):
        if self.held:
            return {"id": self.token, "request": registers(self.held),
                    "remaining_ms": max(0, int((self.deadline - time.monotonic()) * 1000))}

    @staticmethod
    def chosen(reply):
        """Describe a reply without its bytes. Guest data stays out of the record."""
        return dict(value=abi.s64(reply.value), index=reply.index, size=len(reply.data),
                    sha256=hashlib.sha256(reply.data).hexdigest())

    def release(self, world, outcome):
        """End the hold. Every hold reaches this exactly once, whatever the path."""
        task, reply = self.held, self.reply
        self.held = self.reply = None
        self.releases += 1
        event = dict(id=self.token, nr=task.frame[20], outcome=outcome,
                     elapsed_us=int((time.monotonic() - self.since) * 1e6),
                     chosen=self.chosen(reply) if reply else None, delivered=None)
        if outcome == "answered":
            # The choice is a fact now. What the caller received is a later one.
            self.delivering[task.pid] = event
        else:
            self.conclude(world, event)
        return event

    def conclude(self, world, event):
        world.log.note("controller reply", **event)
        self.outcomes.append(event)

    def settled(self, world, task, nr, result):
        event = self.delivering.pop(task.pid, None)
        if event is None:
            return
        chosen, copied = event["chosen"], event.pop("copied", 0)
        if result is None:
            event["outcome"] = "delivery failed"
        else:
            value = abi.s64(result)
            event["delivered"] = dict(value=value, errno=abi.ERRNO_NAMES.get(-value), copied=copied)
            if value != chosen["value"] or copied != chosen["size"]:
                event["outcome"] = "delivery failed"
        self.conclude(world, event)

    def tick(self, world):
        if self.policy:
            self.policy.tick(world)
        now = time.monotonic()
        if self.previous is not None and now >= self.expires:
            self.change(world, "expired", self.previous)
        if self.held and self.held.pid not in world.tasks:
            self.release(world, "caller gone")
        # An accepted answer is delivered at the caller's next step. The
        # deadline bounds the decision, so it cannot retract that answer.
        if self.held and self.reply is None and now >= self.deadline:
            self.release(world, "missed deadline")
        for pid in [pid for pid in self.delivering if pid not in world.tasks]:
            event = self.delivering.pop(pid)
            event.pop("copied", None)
            event["outcome"] = "caller gone"
            self.conclude(world, event)

    def evolve(self, world, args):
        op, _, *params = args
        if op == "watch" and len(params) == 2:
            nr, ms = map(number, params)
            if self.watch or self.held or not 1 <= ms <= 30000:
                raise ValueError("watch pending or budget outside 1–30000 ms")
            self.watch = {"nr": nr, "ms": ms}
        elif op == "answer" and len(params) in (2, 4):
            if not self.held or params[0] != self.token or self.reply:
                raise ValueError("no matching request")
            reply = (Reply(int(params[1])) if len(params) == 2 else
                     Reply(int(params[1]), int(params[2]), bytes.fromhex(params[3])))
            self.workshop.check(self.held.frame[20], reply)
            self.reply = reply
            world.log.note("controller reply chosen", id=self.token, nr=self.held.frame[20],
                           chosen=self.chosen(reply))
        elif op == "cancel" and not params:
            self.watch = None
            if self.held:
                self.release(world, "cancelled")
        elif op == "stage" and len(params) == 2:
            candidate = Program.decode(*params)
            if candidate.digest not in self.implementations and len(self.implementations) >= 64:
                raise ValueError("provider catalog full")
            self.implementations[candidate.digest] = candidate
            world.log.note("staged RV64 provider", digest=candidate.digest, calls=candidate.calls,
                           placement=candidate.placement)
            return {"staged": candidate.digest, "revision": self.revision}
        elif op == "test" and 2 <= len(params) <= 8:
            program = self.implementations.get(params[0])
            nr = number(params[1])
            if not isinstance(program, Program) or nr not in program.calls:
                raise ValueError("expected a staged provider and a declared syscall")
            values = [int(v, 0) & MASK for v in params[2:]]
            words = [nr, 1, 0, 0, *values, *([0] * (6 - len(values)))]
            result = self.invoke(world, program, words, "test")
            if result is None:
                return {"delegate": True}
            return {"result": result.value, "index": result.index, "hex": result.data.hex()}
        else:
            raise ValueError("unknown operation or no pending trial")
        return self.status(world)

    def invoke(self, world, program, words, operation, task=None):
        started = time.monotonic_ns()
        event = dict(digest=program.digest, operation=operation, nr=words[0])
        try:
            result = self.workshop.run(program, words, task)
            if (operation != "test" and self.previous is not None
                    and self.active == program.digest and time.monotonic() >= self.expires):
                raise Failure("trial expired during invocation")
            if isinstance(result, Reply):
                self.workshop.check(words[0], result)
            elif operation == "place" and result is not None:
                _, n, m, *pairs = words
                if result[0] not in pairs[:2*n:2] or result[1] not in pairs[2*n:2*n+m]:
                    raise Failure("invalid placement")
            event["outcome"] = "delegate" if result is None else "returned"
            return result
        except Failure as exc:
            event["outcome"] = str(exc)
            self.last_failure = event
            raise
        finally:
            event["elapsed_us"] = (time.monotonic_ns() - started) // 1000
            self.outcomes.append(event)
            world.provider_counts["rv64_" + operation] += 1
            world.log.note("RV64 provider", **event)

    def dispatch(self, world, operation, words, task=None):
        # A trial overlays the committed stack. Discard a faulty layer and
        # everything which depended on it. Retry only before publishing effects.
        self.tick(world)
        for digest in list(self.layers()):
            impl = self.implementations[digest]
            if not isinstance(impl, Program):
                return impl, None
            if not (impl.placement if operation == "place" else words[0] in impl.calls):
                continue
            try:
                result = self.invoke(world, impl, words, operation, task)
            except Failure:
                if digest != self.active or self.previous is None:
                    del self.committed[self.committed.index(digest):]
                self.change(world, "fault", self.committed[-1])
                continue
            if result is not None:
                return impl, result
        raise RuntimeError("missing base provider")

    def syscall(self, world, task):
        if self.policy:
            return self.policy.syscall(world, task, self.provide)
        return self.provide(world, task)

    def provide(self, world, task):
        self.tick(world)
        if task is self.held:
            if self.reply is None:
                return None
            reply = self.reply
            event = self.release(world, "answered")
            # A bad destination raises here and reaches the caller as EFAULT.
            value = reply.apply(task)
            event["copied"] = len(reply.data)
            return value
        if not self.workshop:
            return self.implementations[self.active].syscall(world, task)
        impl, result = self.dispatch(world, "syscall", registers(task), task)
        if result is None:
            return impl.syscall(world, task)
        try:
            return result.apply(task)
        except OSError as exc:
            # "returned" above describes the program. The caller receives this error.
            event = dict(digest=impl.digest, operation="deliver", nr=task.frame[20],
                         outcome="delivery failed", chosen=self.chosen(result),
                         delivered=dict(value=-abi.guest_errno(exc.errno),
                                        errno=abi.ERRNO_NAMES[abi.guest_errno(exc.errno)], copied=0))
            self.outcomes.append(event)
            world.provider_counts["rv64_undelivered"] += 1
            world.log.note("RV64 provider", **event)
            raise

    def place(self, world, ready, free):
        if not self.workshop:
            yield from self.implementations[self.active].place(world, ready, free)
            return
        while ready and free:
            pairs = [v for pid in ready for v in (pid, world.tasks[pid].last_hart or 0)]
            words = [MASK, len(ready), len(free), *pairs, *free]
            impl, result = self.dispatch(world, "place", words)
            if result is None:
                yield from impl.place(world, ready, free)
                return
            pid, hart = result
            yield pid, hart
            ready = tuple(p for p in ready if p != pid)
            free = tuple(h for h in free if h != hart)

    def change(self, world, action, target):
        if self.held:
            self.release(world, "revision changed")
        self.watch = None
        if action == "keep":
            if isinstance(self.implementations[target], Program):
                self.committed.append(target)
            else:
                self.committed = [target]
        self.active = target
        self.revision += 1
        if action != "try":
            self.previous = None
            self.expires = 0
        event = dict(action=action, revision=self.revision, active=target,
                     calls=sum(world.syscalls.values()))
        world.log.note("provider change", **event)
        self.changes.append(event)

    def request(self, world, args):
        self.tick(world)
        if args == ["status"]:
            return self.status(world)
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            raise ValueError("expected a command array")
        if self.policy and args[:1] == ["fulfill"]:
            try:
                return self.policy.request(world, args[1:], self.workshop)
            except OSError as exc:
                raise ValueError(str(exc)) from exc
        if len(args) < 2 or args[1] != str(self.revision):
            raise ValueError("stale revision")
        if len(args) == 4 and args[0] == "try":
            target, ttl = args[2], int(args[3])
            if self.previous is not None or target not in self.implementations or target == self.active:
                raise ValueError("trial pending or invalid candidate")
            if not 1 <= ttl <= 300:
                raise ValueError("trial must last 1–300 seconds")
            if isinstance(self.implementations[target], Program) and target in self.committed:
                raise ValueError("provider already installed")
            self.previous = self.active
            self.expires = time.monotonic() + ttl
            self.change(world, "try", target)
        elif len(args) == 2 and args[0] in ("keep", "revert") and self.previous is not None:
            self.change(world, args[0], self.active if args[0] == "keep" else self.previous)
        elif self.workshop:
            return self.evolve(world, args)
        else:
            raise ValueError("unknown operation or no pending trial")
        return self.status(world)

    def poll(self, world):
        if not self.listener:
            return Services
        now = time.monotonic()
        self.tick(world)
        if now >= self.next_check:
            self.next_check = now + (.001 if self.workshop else .01)
            try:
                conn, _ = self.listener.accept()
            except BlockingIOError:
                return self
            with conn:
                conn.settimeout(.02)
                try:
                    try:
                        data, _, flags, _ = conn.recvmsg(96 << 10)
                        if flags & socket.MSG_TRUNC:
                            raise ValueError("oversized control packet")
                        args = json.loads(data)
                        result = self.request(world, args)
                    except (ValueError, RecursionError) as exc:
                        result = {"error": str(exc)}
                    conn.sendall(json.dumps(result).encode())
                except OSError:
                    # A lost reply can follow a successful change. Read status
                    # before proposing again, never repeat the operation here.
                    pass
        return self


def stage(directory, revision, keys, binary):
    return send(directory, ["stage", str(revision), keys, base64.b64encode(binary).decode()])


def send(directory, args):
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as conn:
        conn.settimeout(3)
        conn.connect(str(directory / "control.sock"))
        conn.sendall(json.dumps(args).encode())
        return json.loads(conn.recv(1 << 18))


def propose(status):
    """Suggest a bounded trial using syscall misses and provider claims alone."""
    available = status["available"]
    layers = status.get("evolution", {}).get("layers", [status["active"]])
    active = {nr for layer in layers for nr in available[layer]}
    if status["trial_remaining_s"] > 0:
        return None
    scores = {
        name: sum(status["unsupported"].get(str(n), 0) for n in set(claims) - active)
        for name, claims in available.items() if active.issubset(claims)
        or name in status.get("evolution", {}).get("programs", {})
    }
    candidate = max(scores, key=scores.get, default=None)
    if candidate is None:
        return None
    return candidate if scores[candidate] else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workdir", type=Path)
    parser.add_argument("action", nargs="+",
                        help="status | probe | try REV SHA SECONDS | keep REV | revert REV | "
                             "watch REV NR MS | answer REV ID RESULT [ARG HEX] | cancel REV | "
                             "stage REV KEYS ELF | test REV SHA NR [ARG ...]")
    args = parser.parse_args()
    if args.action[0] == "stage" and len(args.action) == 4:
        _, revision, keys, path = args.action
        result = stage(args.workdir, revision, keys, Path(path).read_bytes())
    elif args.action == ["probe"]:
        status = send(args.workdir, ["status"])
        candidate = propose(status)
        if candidate is None:
            result = {"trial": None, "revision": status["revision"]}
        else:
            result = send(args.workdir, ["try", str(status["revision"]), candidate, "60"])
    else:
        result = send(args.workdir, args.action)
    print(json.dumps(result, indent=2))
    return int("error" in result)


if __name__ == "__main__":
    raise SystemExit(main())
