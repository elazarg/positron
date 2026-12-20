"""No model, production files, incident schedule, or QEMU required."""

import json
import os
import platform
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from bench.operator import e0_protocol
from bench.operator import e3_blind as blind
from bench.operator import e3_local as local


def projection(*, outstanding=False, p95=9.5):
    observations = []

    def add(name, **values):
        source = blind.SOURCES[name.split("/")[0]]
        observations.append(
            {
                "id": name,
                "values": values,
                "source": source,
                "age_ms": 0,
                "interval_ms": None,
                "complete": True,
                "sample_count": 1,
            }
        )

    add(
        "mission",
        owner_words="Keep writes within the budget.",
        tests={
            "p95_ms": 12,
            "correct_fraction": 0.95,
            "deadline_ms": 100,
            "progress_interval_s": 1,
        },
    )
    add(
        "world/1",
        revision=2,
        profile={"mode": "live", "period_ms": 50},
        fenced=False,
        outstanding=["one"] if outstanding else [],
    )
    add(
        "client/1",
        p95_ms=p95,
        p95_unbounded=False,
        scheduled=40,
        correct_within_deadline=39,
        incorrect=0,
    )
    add("sampler/1", revisions=[2], application_paused_fraction=0.03, machine_stops=0)
    add("app/1", max_sample_gap_ms=55)
    if outstanding:
        add(
            "decision/one",
            state="applied",
            client_outcome={"verdict": "confirmed"},
            expires_in_ms=12000,
        )
    return {
        "schema": 1,
        "boot": "b-0123abcd",
        "worker_generation": 3,
        "cycle": 2,
        "observations": observations,
    }


def body(**kwargs):
    return blind.request(projection(**kwargs), local.MODEL, local.EFFORT)


def completion(text):
    return subprocess.CompletedProcess(
        [],
        0,
        text,
        (
            b"common_perf_print: prompt eval time = 100 ms / 54 tokens (1.85 ms per token)\n"
            b"common_perf_print:       eval time =  20 ms /  1 runs\n"
        ),
    )


class Decisions(unittest.TestCase):
    def test_all_vocabulary_yields_legal_packets(self):
        for active in (False, True):
            p = projection(outstanding=active)
            prompt, grammar, actions = local.menu(p)
            self.assertIn("p95 9.5", prompt)
            self.assertIn("max progress gap 55", prompt)
            self.assertEqual("REVERT harmful" in actions, active)
            self.assertEqual("LIVE" in actions, not active)
            for choice, action in actions.items():
                self.assertIn(json.dumps(choice), grammar)
                packet = dict(
                    action,
                    id=1,
                    boot=p["boot"],
                    worker_generation=p["worker_generation"],
                )
                e0_protocol.parse(e0_protocol.encode(packet))
                self.assertLessEqual(
                    set(action.get("observations", [])),
                    {row["id"] for row in p["observations"]},
                )
                if action["op"] == "resolve":
                    self.assertEqual(action["decision"], "one")
                if action["op"] == "try":
                    self.assertEqual(action["expected_revision"], 2)
                    self.assertEqual(action["trial"]["period_ms"], 50)

    def test_scores_do_not_choose_action_or_change_grammar(self):
        acceptable = local.menu(projection(p95=6))
        slow = local.menu(projection(p95=200))
        self.assertNotEqual(acceptable[0], slow[0])
        self.assertEqual(acceptable[1:], slow[1:])
        for name in acceptable[2]:
            raw = blind.encoded(body()) + b"\n"
            result = completion(name.encode() + b" [end of text]\n\n\n")
            reply, audit = local.answer(raw, mock.Mock(return_value=result))
            self.assertEqual(reply["decision"], acceptable[2][name])
            self.assertEqual(
                audit["decision_sha256"], blind.digest(blind.encoded(reply["decision"]))
            )
            self.assertEqual(audit["choice"], name)
            self.assertEqual(audit["turn"], body()["turn"])

    def test_exact_inputs_are_private_and_survive_before_inference(self):
        address = Path(self.enterContext(tempfile.TemporaryDirectory())) / "service"
        path = address.parent / "service.prompts.jsonl"

        def infer(prompt, grammar):
            self.assertEqual(json.loads(path.read_bytes()),
                             dict(turn=body()["turn"], prompt=prompt, grammar=grammar))
            return completion(b"WAIT [end of text]\n")

        with local.prompt_log(address) as prompts:
            _, event = local.answer(blind.encoded(body()) + b"\n", infer, prompts=prompts)
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        with self.assertRaises(FileExistsError):
            local.prompt_log(address)
        header = blind.encoded(dict(model=local.MODEL, effort=local.EFFORT)) + b"\n"
        audit = header + blind.encoded(dict(event, status="sent")) + b"\n"
        raw = path.read_bytes()
        self.assertEqual(local.check_prompts(raw, audit), {"verified": 1, "unmatched_inputs": 0})
        for changed in (b"", raw + raw, raw.replace(b"WAIT", b"OTHER")):
            with self.subTest(size=len(changed)), self.assertRaises(ValueError):
                local.check_prompts(changed, audit)
        with self.assertRaisesRegex(ValueError, "no sent turns"):
            local.check_prompts(raw, header)

    def test_no_inference_on_unbound_input(self):
        infer = mock.Mock()
        for key, value in [
            ("turn", "bad"),
            ("model", "other"),
            ("effort", "auto"),
            ("instructions", "change"),
            ("tools", ["shell"]),
            ("case", 8),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                local.answer(blind.encoded({**body(), key: value}) + b"\n", infer)
        invalid = body()
        invalid["projection"]["observations"][0]["values"]["answer"] = "LIVE"
        with self.assertRaises(ValueError):
            local.answer(blind.encoded(invalid) + b"\n", infer)
        for line in [
            b'{"x": 1, "x": 2}\n',
            b"a" * (blind.LIMIT + 1) + b"\n",
            blind.encoded(body()),
        ]:
            with self.assertRaises(ValueError):
                local.answer(line, infer)
        infer.assert_not_called()

    def test_bad_completion_has_no_fallback(self):
        for output in [
            b"WAIT",
            b"WAIT [end of text] trailing",
            b"KEEP fixed [end of text]",
            b"other [end of text]",
            b"WAIT\nWAIT [end of text]",
        ]:
            with self.assertRaises(ValueError):
                local.answer(
                    blind.encoded(body()) + b"\n",
                    mock.Mock(return_value=completion(output)),
                )
        self.assertEqual(
            local.usage(b""),
            {"input_tokens": None, "output_tokens": None, "cost_microusd": 0},
        )

    @mock.patch.object(local, "log")
    def test_real_socket_turn(self, log):
        with (
            tempfile.TemporaryDirectory() as tmp,
            socket.socket(socket.AF_UNIX) as listener,
        ):
            address = str(Path(tmp) / "test")
            listener.bind(address)
            listener.listen()
            listener.settimeout(2)
            infer = mock.Mock(return_value=completion(b"KEEP fixed [end of text]\n"))
            thread = threading.Thread(target=local.serve_one, args=(listener, infer))
            thread.start()
            decision, usage = blind.exchange(address, body(outstanding=True))
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
        infer.assert_called_once()
        self.assertEqual(decision["action"], "keep")
        self.assertEqual(
            usage, {"input_tokens": 54, "output_tokens": 1, "cost_microusd": 0}
        )
        self.assertEqual(log.call_args.kwargs["status"], "sent")


class Isolation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.engine = self.root / "infer"
        self.weights = self.root / "weights"
        self.weights.write_bytes(b"controlled model")
        self.enterContext(
            mock.patch.multiple(
                local,
                ENGINE=self.engine,
                WEIGHTS=self.weights,
                SHA256=blind.digest(self.weights.read_bytes()),
            )
        )

    @mock.patch.object(local, "dependencies", return_value={})
    def test_wrong_weights_and_changed_inputs_fail_closed(self, _deps):
        self.engine.touch()
        with local.sandbox() as (infer, _):
            self.weights.write_bytes(b"different model")
            with self.assertRaises(ValueError):
                infer("test", "test")
        with self.assertRaises(ValueError), local.sandbox():
            self.fail("bad weights accepted")

    @mock.patch.object(local, "dependencies", return_value={})
    def test_missing_bwrap_never_falls_back_to_host(self, _deps):
        self.engine.touch()
        with (
            mock.patch.object(local, "BWRAP", str(self.root / "missing")),
            local.sandbox() as (infer, _),
            self.assertRaises(FileNotFoundError),
        ):
            infer("test", "test")

    @unittest.skipUnless(
        platform.machine() == "x86_64"
        and os.path.isfile(local.BWRAP)
        and shutil.which("cc"),
        "requires x86-64 bwrap and C compiler",
    )
    def test_kernel_hides_host_and_other_turns(self):
        # Check kernel support independently of the production invocation.
        test = subprocess.run(
            [
                local.BWRAP,
                "--unshare-all",
                "--unshare-user",
                "--disable-userns",
                "--ro-bind",
                "/bin",
                "/bin",
                "--ro-bind",
                "/lib",
                "/lib",
                "--ro-bind",
                "/lib64",
                "/lib64",
                "/bin/true",
            ],
            check=False,
            stderr=subprocess.PIPE,
        )
        if test.returncode:
            self.skipTest("nested user namespaces unavailable")
        # A host-only abstract socket is invisible across the network namespace.
        sock = self.enterContext(socket.socket(socket.AF_UNIX))
        name = "e3-probe-" + os.urandom(12).hex()
        sock.bind("\0" + name)
        sock.listen()
        probe = r"""
            #include <errno.h>
            #include <fcntl.h>
            #include <stddef.h>
            #include <stdlib.h>
            #include <string.h>
            #include <sys/socket.h>
            #include <sys/un.h>
            #include <unistd.h>
            int main(int argc, char **argv) {
                if (getenv("HOME") || getenv("E3_SENTINEL")) return 1;
                if (!access("/home", F_OK) || !access("/proc", F_OK) ||
                    !access("/sys", F_OK) || !access("/bin/sh", F_OK) ||
                    !access("/dev", F_OK) || !access("/etc", F_OK) ||
                    !access("/bin/weights", F_OK)) return 2;
                for (int fd = 3; fd < 128; fd++)
                    if (fcntl(fd, F_GETFD) != -1) return 6;
                if (access("/qwen.gguf", R_OK) || open("/qwen.gguf", O_WRONLY) != -1 ||
                    errno != EROFS) return 3;
                if (open("/tmp/fresh", O_CREAT | O_EXCL | O_WRONLY, 0600) < 0) return 4;
                struct sockaddr_un addr = { .sun_family = AF_UNIX };
                strcpy(addr.sun_path + 1, argv[argc - 1]);
                int s = socket(AF_UNIX, SOCK_STREAM, 0);
                int len = offsetof(struct sockaddr_un, sun_path) + 1 + strlen(argv[argc - 1]);
                if (s < 0 || connect(s, (void*)&addr, len) >= 0 || errno != ECONNREFUSED)
                    return 5;
                return 0;
            }
        """
        subprocess.run(
            ["cc", "-x", "c", "-o", self.engine, "-"],
            input=probe,
            text=True,
            check=True,
        )
        with (
            mock.patch.dict(os.environ, E3_SENTINEL="secret"),
            local.sandbox() as (infer, hashes),
        ):
            self.assertEqual(hashes["/qwen.gguf"], local.SHA256)
            for _ in range(2):
                self.assertEqual(infer(name, "unused").returncode, 0)


if __name__ == "__main__":
    unittest.main()
