"""Check Linux-visible continuity independently of the chosen backing."""
import base64
from contextlib import contextmanager
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import select
import shutil
import stat
import struct
import subprocess
import tempfile
import termios
import time
import unittest
from unittest.mock import patch

from bench.operator import unix_worker
from harness.worlds.unix.assist import request, wait
from harness.worlds.unix.control import propose, send, stage
from harness.worlds.unix.files import INLINE, Tree
from harness.worlds.unix.machine import GATE, RELAY, ROOT
from harness.worlds.unix.workshop import Failure, Guard, Program, Reply
from tests.test_elf import make_elf


def executable(*instructions, address=0x12000):
    body = struct.pack(f"<{len(instructions)}I", *instructions)
    return make_elf([{"paddr": address, "data": body}], entry=address)


def guest_file(binary):
    data = "".join(f"\\{byte:03o}" for byte in binary)
    return f"printf '{data}' > client; chmod +x client"


class WorkshopTests(unittest.TestCase):
    def test_astra_adapter_uses_structured_decisions_and_rejects_refusals_offline(self):
        decision = dict(action="stop", args=[], prediction="No further change.")
        body = dict(status="completed", output=[{"type": "reasoning"},
                    {"type": "message", "content": [{"type": "output_text", "text": json.dumps(decision)}]}])
        with patch.dict(os.environ, OPENAI_API_KEY="test"), patch("urllib.request.urlopen") as api:
            api.return_value = io.BytesIO(json.dumps(body).encode())
            self.assertEqual(unix_worker.astra({"mission": "stop"}), decision)
            request = json.loads(api.call_args.args[0].data)
            self.assertEqual(request["model"], "gpt-6.3-astra")
            self.assertFalse(request["store"])
            self.assertTrue(request["text"]["format"]["strict"])
            body["output"][1]["content"] = [{"type": "refusal"}]
            api.return_value = io.BytesIO(json.dumps(body).encode())
            with self.assertRaises(ValueError):
                unix_worker.astra({"mission": "stop"})

    def test_identity_includes_authority_and_requires_bounded_executable(self):
        code = base64.b64encode(executable(0x73))
        candidate = Program.decode("place,160", code)
        self.assertEqual(Program.decode("160,place", code).digest, candidate.digest)
        self.assertNotEqual(Program.decode("160", code).digest, candidate.digest)
        for keys in ("-1", "160,160", "place,place", "anything", ""):
            with self.assertRaises(ValueError):
                Program.decode(keys, code)
        for binary in (b"bad", executable(0x73, address=0), executable(0x73, address=1 << 20),
                       make_elf([{"paddr": 0x12000, "flags": 4, "data": b"xx"}], entry=0x12000)):
            with self.assertRaises(ValueError):
                Program.decode("160", base64.b64encode(binary))

    def test_owner_guard_matches_selected_bytes_and_shape(self):
        guard = Guard.parse({"result": 0, "index": 1, "size": 4, "bytes": {"1": "4142"}})
        guard.check(Reply(0, 1, b"1AB2"))
        guard.check(Reply(0, 1, b"9AB8"))
        for bad in (Reply(1, 1, b"1AB2"), Reply(0, 0, b"1AB2"), Reply(0, 1, b"1AB"),
                    Reply(0, 1, b"1AC2")):
            with self.assertRaises(Failure):
                guard.check(bad)


class NamespaceTests(unittest.TestCase):
    def setUp(self):
        self.tree = Tree(b"fixture")
        self.home = self.tree.home

    def test_old_open_file_survives_replacement_and_spill(self):
        old = self.tree.open(self.home, "file", os.O_CREAT | os.O_RDWR, 0o600)
        old.node.write(0, b"old")
        new = self.tree.create(self.home, "new", stat.S_IFREG | 0o600)
        new.write(0, b"new")
        self.tree.rename((self.home, "new"), (self.home, "file"), 0)
        old.node.write(INLINE, b"!")
        self.assertTrue(old.node.spilled)
        self.assertEqual(old.node.read(0, 4), b"old\0")
        self.assertEqual(old.node.links, 0)
        self.assertIs(self.tree.resolve(self.home, "file"), new)

    def test_renamed_cwd_and_failed_cycle(self):
        sub = self.tree.create(self.home, "one", stat.S_IFDIR | 0o755)
        self.tree.rename((self.home, "one"), (self.home, "two"), 0)
        with self.assertRaises(OSError):
            self.tree.rename((self.home, "two"), (sub, "loop"), 0)
        self.assertEqual(sub.path(), "/home/guest/two")

    def test_absolute_link_stays_in_session(self):
        self.tree.create(self.home, "test", stat.S_IFLNK | 0o777, target="/etc/passwd")
        self.assertTrue(self.tree.resolve(self.home, "../../home/guest/test").read(0, 10).startswith(b"guest:"))
        self.tree.create(self.home, "loop", stat.S_IFLNK | 0o777, target="loop")
        with self.assertRaises(OSError) as error:
            self.tree.resolve(self.home, "loop")
        self.assertEqual(error.exception.errno, errno.ELOOP)


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(GATE.exists() and RELAY.exists() and shutil.which("qemu-system-riscv64")
                     and (ROOT / "build/cache/busybox-riscv64").exists(),
                     "build and launch the Unix world once to cache its userland")
class UnixBootTests(unittest.TestCase):
    def guest(self, command, harts=3):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "session"
            result = subprocess.run(
                [str(ROOT / "positron"), "world", "unix", "--workdir", str(work),
                 "--harts", str(harts), "--command", command],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=35,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((work / "session.json").read_text())
            self.assertFalse(report["transcript_errors"])
            return result.stdout, report

    def test_pipeline_open_description_and_wait(self):
        command = """
            set -e
            mkdir lab && cd lab
            seq 1 20000 | sort -nr > data
            exec 4<data
            mv data moved && rm moved
            sha256sum <&4 | cut -d' ' -f1
            name=$(pwd)
            (cd /; echo "$name")
            sleep 0.02 & wait
            echo done
        """
        data = "".join(f"{i}\n" for i in range(20000, 0, -1))
        for harts in (1, 3):
            with self.subTest(harts=harts):
                output, report = self.guest(command, harts)
                self.assertEqual(output, hashlib.sha256(data.encode()).hexdigest()
                                 + "\n/home/guest/lab\ndone\n")
                self.assertGreater(report["file_spills"], 0)
                self.assertGreater(report["forks"], 2)
                if harts == 1:
                    self.assertEqual(report["migrations"], 0)
                else:
                    self.assertGreater(report["migrations"], 0)

    def test_independently_created_guest_executable(self):
        # li a0,42 / li a7,93 / ecall. The user creates the ELF in the guest.
        program = struct.pack("<III", 0x02a00513, 0x05d00893, 0x73)
        elf = make_elf([{"paddr": 0x40000, "data": program}], entry=0x40000)
        escaped = "".join(f"\\{byte:03o}" for byte in elf)
        output, _ = self.guest(f"printf '{escaped}' > program; chmod +x program; ./program; echo $?")
        self.assertEqual(output, "42\n")

    def test_live_provider_trial_preserves_an_open_description(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "session"
            plugin = ROOT / "worlds/unix/bulk.py"
            argv = [str(ROOT / "positron"), "world", "unix", "--workdir", str(work),
                    "--allow-provider", str(plugin)]
            with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True) as client:
                def shell(command):
                    print(command, file=client.stdin, flush=True)
                    self.assertTrue(select.select([client.stdout], [], [], 10)[0])
                    return client.stdout.readline()

                try:
                    expected = shell("echo persistent > f; exec 4<f; cat f")
                    self.assertEqual(expected, "persistent\n")
                    before = send(work, ["status"])
                    candidate = propose(before)
                    self.assertEqual(candidate, hashlib.sha256(plugin.read_bytes()).hexdigest())
                    trial = send(work, ["try", "0", candidate, "30"])
                    self.assertEqual(trial["revision"], 1)
                    self.assertEqual(shell("rm f; cat <&4"), expected)
                    observed = send(work, ["status"])
                    self.assertEqual(observed["provider_counts"]["sendfile_bytes"], len(expected))
                    self.assertIsNone(propose(observed))
                    self.assertIn("error", send(work, ["keep", "0"]))
                    self.assertEqual(send(work, ["keep", "1"])["active"], candidate)
                    self.assertEqual(send(work, ["try", "2", "initial", "1"])["revision"], 3)
                    time.sleep(1.1)
                    self.assertEqual(send(work, ["status"])["active"], candidate)
                finally:
                    client.stdin.close()
                    client.wait(timeout=10)
            self.assertEqual(client.returncode, 0)
            report = json.loads((work / "session.json").read_text())
            self.assertEqual([c["action"] for c in report["changes"]], ["try", "keep", "try", "expired"])

    @contextmanager
    def evolving(self, *options):
        with tempfile.TemporaryDirectory() as tmp:
            self.work = Path(tmp) / "world"
            command = [str(ROOT / "positron"), "world", "unix", "--workdir", str(self.work),
                       "--evolve", "--guards", str(ROOT / "worlds/unix/guards.json"), *options]
            with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  bufsize=0) as self.client:
                try:
                    self.assertEqual(self.line("echo ready"), "ready")
                    yield
                finally:
                    self.client.stdin.close()
                    self.client.wait(timeout=15)
            self.assertEqual(self.client.returncode, 0)
            self.report = json.loads((self.work / "session.json").read_text())
            self.assertFalse(self.report["transcript_errors"])

    def line(self, command=None):
        if command:
            self.client.stdin.write((command + "\n").encode())
        self.assertTrue(select.select([self.client.stdout], [], [], 10)[0])
        return self.client.stdout.readline().decode().rstrip("\n")

    def control(self, *args):
        result = send(self.work, list(map(str, args)))
        self.assertNotIn("error", result)
        return result

    def held(self):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            held = self.control("status")["evolution"]["held"]
            if held:
                return held
        self.fail("controller did not see a request")

    def test_one_shot_other_tasks_guard_and_deadline(self):
        with self.evolving():
            self.control("watch", 0, 160, 5000)
            self.assertEqual(self.line("(sleep 0.1; echo concurrent) & uname -r; wait"), "concurrent")
            held = self.held()
            self.assertEqual(held["request"][0], 160)
            answer = ["answer", "0", held["id"], "0", "0"]
            self.assertIn("error", send(self.work, [*answer, "00"]))
            data = bytearray(390)
            data[:5], data[130:134], data[260:267] = b"Linux", b"once", b"riscv64"
            self.control(*answer, data.hex())
            self.assertEqual(self.line(), "once")
            self.assertIn("error", send(self.work, [*answer, data.hex()]))
            self.assertEqual(self.line("uname -r"), "6.0-positron")

            self.control("watch", 0, 160, 350)
            self.client.stdin.write(b"uname -r\n")
            late = self.held()["id"]
            self.assertEqual(self.line(), "6.0-positron")
            self.assertIn("error", send(self.work, ["answer", "0", late, "0"]))
            events = self.control("status")["evolution"]["outcomes"]
            self.assertEqual([e["outcome"] for e in events], ["answered", "missed deadline"])
            self.assertGreaterEqual(events[-1]["elapsed_us"], 350000)

    @unittest.skipUnless(shutil.which("rustc"), "needs the project's RV64 compiler")
    def test_live_postboot_provider_replaces_placement_adds_cpu_and_survives_failure(self):
        with self.evolving():
            # Independent guest client. Exit with getcpu(&cpu, NULL, NULL) or errno.
            client = executable(0xff810513, 0x593, 0x613, 0x0a800893, 0x73, 0x51463,
                                0xff816503, 0x05d00893, 0x73)
            self.assertEqual(self.line(guest_file(client) + "; ./client; echo $?"),
                             str(-errno.ENOSYS & 255))
            self.assertEqual(self.line("echo saved > x; exec 3<x; rm x; uname -r"), "6.0-positron")
            self.assertIn("168", self.control("status")["unsupported"])
            image = self.work / "new.elf"
            subprocess.run(["rustc", "--target", "riscv64imac-unknown-none-elf", "--edition", "2021",
                            "-C", "opt-level=s", "-C", "panic=abort", "-C", "strip=symbols",
                            "worlds/unix/identity.rs", "-o", str(image)], cwd=ROOT, check=True)
            binary = image.read_bytes()
            candidate = stage(self.work, 0, "160,168,place", binary)["staged"]
            preview = self.control("test", 0, candidate, 160)
            self.assertEqual(bytes.fromhex(preview["hex"])[130:138], b"6.8-lab\0")
            self.assertEqual(self.line("uname -r"), "6.0-positron")
            self.control("try", 0, candidate, 60)
            self.assertEqual(self.line("uname -r"), "6.8-lab")
            self.assertEqual(self.line("./client; echo $?"), "1")
            self.control("keep", 1)
            self.assertGreater(self.control("status")["provider_counts"]["rv64_place"], 0)

            # A plausible, structurally valid reply violates the owner's invariant.
            bad = binary.replace(b"riscv64", b"unknown")
            self.assertNotEqual(bad, binary)
            self.assertIn("error", stage(self.work, 1, "160", bad))
            changed = stage(self.work, 2, "160", bad)["staged"]
            self.assertIn("error", send(self.work, ["test", "2", changed, "160"]))
            self.control("try", 2, changed, 10)
            self.assertEqual(self.line("uname -m"), "riscv64")
            after = self.control("status")
            self.assertEqual(after["active"], candidate)
            self.assertIn("guard", after["evolution"]["last_failure"]["outcome"])

            loop = stage(self.work, 4, "160", executable(0x6f))["staged"]
            self.control("try", 4, loop, 10)
            self.control("keep", 5)
            self.assertEqual(self.line("uname -r"), "6.8-lab")
            self.assertEqual(self.line("cat <&3"), "saved")
            state = self.control("status")
            self.assertEqual(state["active"], candidate)
            self.assertEqual(state["evolution"]["last_failure"]["outcome"], "timeout")
        self.assertEqual([c["action"] for c in self.report["changes"]],
                         ["try", "keep", "try", "fault", "try", "keep", "fault"])

    def test_same_address_reloads_and_faults_are_contained(self):
        with self.evolving():
            for number in (5, 9, None, 23):
                code = (executable(number << 20 | 0x513, 0x593, 0x613, 0x73) if number
                        else executable(0x00100073))
                candidate = stage(self.work, 0, "456", code)["staged"]
                result = send(self.work, ["test", "0", candidate, "456"])
                if number:
                    self.assertEqual(result["result"], number)
                else:
                    self.assertEqual(result["error"], "trap 3")
            # A syscall result trying to copy 4097 bytes cannot reach the task.
            large = executable(0x15b7, 0x00158593, 0x613, 0x73)
            bad = stage(self.work, 0, "160", large)["staged"]
            self.control("try", 0, bad, 10)
            self.assertEqual(self.line("uname -m"), "riscv64")
            self.assertEqual(self.control("status")["active"], "initial")
            impossible = stage(self.work, 2, "place", executable(0x513, 0x593, 0x613, 0x73))["staged"]
            self.control("try", 2, impossible, 10)
            self.assertEqual(self.line("echo progress"), "progress")
            self.assertEqual(self.control("status")["active"], "initial")

    def test_controller_defined_request_reads_caller_bytes(self):
        with self.evolving():
            # The new call returns a byte from the pointer in argument zero.
            # Its caller supplies a value unknown to the installed program.
            nr = 456
            reader = executable(0x513, 0x100593, 0x700613, 0x73,  # request one input byte
                                0x54503, 0x593, 0x613, 0x73)    # lbu a0,0(a0) and reply
            digest = stage(self.work, 0, str(nr), reader)["staged"]
            self.control("try", 0, digest, 30)
            for value in (79, 201):
                guest = executable(0xff810513, value << 20 | 0x593, 0x00b50023,
                                   nr << 20 | 0x893, 0x73, 0x05d00893, 0x73)
                self.assertEqual(self.line(guest_file(guest) + "; ./client; echo $?"), str(value))
            self.control("revert", 1)
            self.assertEqual(self.line("./client; echo $?"), str(-errno.ENOSYS & 255))

    def test_external_worker_uses_telemetry_and_supplies_code(self):
        with self.evolving():
            client = executable(0x1c800893, 0x73, 0x05d00893, 0x73)
            self.assertEqual(self.line(guest_file(client) + "; ./client; echo $?"),
                             str(-errno.ENOSYS & 255))
            events = []

            def decide(observation):
                world = observation["world"]
                self.assertNotIn("recent", world)
                if not observation["history"]:
                    self.assertIn("456", world["unsupported"])
                    op, args = "stage", ["456", "1305a002930500001306000073000000"]
                elif len(observation["history"]) == 1:
                    staged = observation["history"][-1]["response"]["staged"]
                    op, args = "test", [staged, "456"]
                else:
                    self.assertEqual(observation["history"][-1]["response"]["result"], 42)
                    op, args = "try", [next(iter(world["programs"])), "10"]
                return {"action": op, "args": args, "prediction": "guest receives 42"}

            unix_worker.run(self.work, "Extend the missing operation.", 3, decide, events.append)
            self.assertEqual(self.line("./client; echo $?"), "42")
            self.assertEqual(len(events), 6)
            self.assertIn("decision_us", events[-1])

    def fulfillment(self, *args):
        return request(self.work, *args)

    def pending(self, expected):
        scene = wait(self.work, 3)
        self.assertIn("pending", scene)
        req, = scene["pending"]
        self.assertEqual(req["kind"], expected, scene)
        return req

    def supply(self, token, kind, path, content, op="supply"):
        return self.fulfillment(op, token, kind, path, base64.b64encode(content).decode())

    def test_unannounced_command_and_deferred_followup(self):
        with self.evolving("--policy", "optimistic", "--patience", "5"):
            name = "trial" + secrets.token_hex(4)
            line = f"echo hit >> hits; echo left | {name} 'two words' | cat"
            self.client.stdin.write((line + "\n").encode())
            req = self.pending("lookup")
            self.assertEqual(req["path"], "/usr/bin/" + name)
            self.assertIn(line, self.fulfillment("scene")["lines"])
            self.assertNotIn(name, json.dumps(self.control("status")))
            self.assertNotIn(name, json.dumps(unix_worker.observe(self.work)))
            self.fulfillment("promise", req["id"], "/home/guest/later")
            script = b'#!/bin/sh\nread v\necho "$v: $1"\ncat later\n'
            self.supply(req["id"], "program", req["path"], script)
            self.assertEqual(self.line(), "left: two words")
            follow = self.pending("promised")
            self.assertNotEqual(req["id"], follow["id"])
            self.assertEqual(follow["cwd"], "/home/guest")
            self.supply(follow["id"], "file", follow["path"], b"second\n")
            self.assertEqual(self.line(), "second")
            self.assertEqual(self.line("wc -l < hits").strip(), "1")
            self.assertEqual(self.line(f"echo right | {name} changed"), "right: changed")
            self.assertEqual(self.line(), "second")
            self.assertEqual(self.line("cat later"), "second")
        self.assertEqual(self.report["fulfillment"]["counts"]["supplied"], 2)
        self.assertEqual(self.report["fulfillment"]["outstanding"], 0)
        self.assertNotIn(name, json.dumps(self.report))

    def test_review_existing_input_and_protect_user_files(self):
        with self.evolving("--policy", "optimistic", "--patience", "5"):
            self.assertEqual(self.line("echo original > file; echo ok"), "ok")
            self.fulfillment("arm")
            self.client.stdin.write(b"echo once >> file; cat file\n")
            req = self.pending("input")
            self.assertEqual(base64.b64decode(self.fulfillment("read", "/home/guest/file")["data"]),
                             b"original\n")
            with self.assertRaisesRegex(ValueError, "occupied"):
                self.supply(req["id"], "file", "/home/guest/file", b"overwritten")
            self.fulfillment("resume", req["id"])
            self.assertEqual(self.line(), "original")
            self.assertEqual(self.line(), "once")
            self.assertEqual(self.line("wc -l <file").strip(), "2")
            self.assertFalse(self.fulfillment("scene")["armed"])
            with self.assertRaisesRegex(ValueError, "stale"):
                self.supply(req["id"], "file", "/home/guest/new", b"late")

    def test_followup_with_expanded_arguments_and_expiry(self):
        with self.evolving("--policy", "optimistic", "--patience", "0.8"):
            name = "view_" + secrets.token_hex(4)
            self.client.stdin.write(f"(cd /proc && cat {name})\n".encode())
            first = self.pending("virtual")
            self.assertEqual(first["path"], "/proc/" + name)
            self.supply(first["id"], "file", first["path"], b"observed\n")
            self.assertEqual(self.line(), "observed")
            self.client.stdin.write(b"arg='p q'; /tmp/absent \"$arg\" 2>/dev/null; echo $?\n")
            req = self.pending("exec")
            self.assertEqual(req["argv"], ["/tmp/absent", "p q"])
            self.assertEqual(self.line(), "127")
            with self.assertRaisesRegex(ValueError, "stale"):
                self.supply(req["id"], "program", req["path"], b"#!/bin/sh\nexit 0\n")
            self.assertEqual(self.line("test ! -e /tmp/absent && echo clean"), "clean")
        self.assertEqual(self.report["fulfillment"]["counts"]["expired"], 1)

    def test_unanticipated_syscall_can_be_answered_without_replay(self):
        with self.evolving("--policy", "optimistic", "--patience", "5"):
            nr = 1024 + secrets.randbelow(1024)
            client = executable(nr << 20 | 0x893, 0x73, 0x05d00893, 0x73)
            self.client.stdin.write((guest_file(client) + "; ./client; echo $?\n").encode())
            req = self.pending("syscall")
            self.assertEqual(req["nr"], nr)
            self.fulfillment("answer", req["id"], "73")
            self.assertEqual(self.line(), "73")
            self.assertEqual(self.control("status")["syscalls"][str(nr)], 1)

    def test_no_observation_endpoint_under_ordinary_evolution(self):
        with self.evolving():
            with self.assertRaises(ValueError):
                self.fulfillment("scene")
            self.assertEqual(self.line("this_should_be_missing 2>/dev/null; echo $?"), "127")

    def test_optimistic_login_replacement_and_interrupt(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.work = Path(tmp) / "world"
            command = [str(ROOT / "positron"), "world", "unix", "--workdir", str(self.work),
                       "--policy", "optimistic", "--patience", "5"]
            master, slave = os.openpty()
            termios.tcsetwinsize(slave, (30, 120))

            def until(marker):
                data = bytearray()
                deadline = time.monotonic() + 10
                while marker not in data:
                    self.assertTrue(select.select([master], [], [], max(0, deadline - time.monotonic()))[0],
                                    bytes(data))
                    data.extend(os.read(master, 4096))
                return bytes(data).replace(b"\r", b"")

            try:
                with subprocess.Popen(command, stdin=slave, stdout=slave, stderr=slave) as console:
                    try:
                        until(b"login: ")
                        user = b"local_" + secrets.token_hex(3).encode()
                        os.write(master, b"../invalid\n")
                        until(b"login: ")
                        os.write(master, user + b"\n")
                        prompt = user + b"@positron:~$ "
                        until(prompt)
                        os.write(master, b"whoami; pwd; echo $USER $LOGNAME $HOME; id -gn\r")
                        home = b"/home/" + user
                        self.assertIn(b"\n".join([user, home, b" ".join([user, user, home]), user]),
                                      until(prompt))
                        self.fulfillment("arm")
                        os.write(master, b"uname -r; /bin/uname -r; type pwd\r")
                        req = self.pending("input")
                        self.supply(req["id"], "replace", "/bin/uname",
                                    b'#!/bin/sh\necho "version $1"\n')
                        observed = until(prompt)
                        self.assertIn(b"version -r\nversion -r\npwd is a shell builtin", observed)
                        self.fulfillment("arm")
                        os.write(master, b"echo wrong > effect\r")
                        cancelled = self.pending("input")
                        os.write(master, b"\x03")
                        until(prompt)
                        self.assertNotIn("effect", self.fulfillment("read", home.decode())["entries"])
                        with self.assertRaisesRegex(ValueError, "stale"):
                            self.fulfillment("resume", cancelled["id"])
                        os.write(master, b"exit\r")
                        self.assertEqual(console.wait(timeout=10), 0)
                    finally:
                        if console.poll() is None:
                            os.write(master, b"\x1d")
                            console.wait(timeout=15)
            finally:
                os.close(slave)
                os.close(master)
