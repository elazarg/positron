"""Offline checks of program selection and resumable firmware startup."""

import contextlib
import io
import struct
import unittest
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import patch

from bench import wifi_board as board
from bench import wifi_cache as cache
from bench import wifi_modes as modes
from bench import wifi_programs as programs
from tools import live_x86


class Programs(unittest.TestCase):
    def test_every_option_has_a_title_and_program(self):
        parser = modes.parser("Test")
        self.assertEqual(
            set(modes.MODES),
            {"command", "no-kick", *programs.CONTINUE, *programs.RUNTIME},
        )
        for mode in modes.MODES:
            with self.subTest(mode=mode):
                args = parser.parse_args([f"--{mode}"])
                self.assertEqual(args.mode, mode)
                self.assertTrue(modes.title(args.mode, args.bare))
                self.assertEqual(programs.receive(mode).version, 30)
                self.assertEqual(len(programs.loader(mode).expected), 64)
        args = parser.parse_args(["--bare"])
        self.assertEqual(modes.title(args.mode, args.bare), "Bare control")
        self.assertEqual(programs.receive(None).version, 23)
        self.assertEqual(programs.loader(None).version, 27)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["--bare", "--transfer"])
        with self.assertRaises(ValueError):
            programs.loader("unknown")
        with self.assertRaises(ValueError):
            programs.continuation("command")

    def test_load_program_inputs(self):
        prior = {"generation": 13}
        with patch.object(board, "template") as build:
            programs.loader("transfer-window").build("tmp", prior)
            self.assertEqual(build.call_args.args[2], 70)
            inputs = [p.name for p in build.call_args.kwargs["includes"]]
            self.assertEqual(inputs[0], "wifi_live.h")
            self.assertEqual(inputs[-2:], ["wifi_transfer.h", "wifi_transfer_run.h"])
            self.assertEqual(len(inputs), len(set(inputs)))
            self.assertIs(build.call_args.kwargs["prior"], prior)
            programs.continuation("calibrate").build("tmp", prior)
            self.assertEqual(build.call_args.args[2], 63)


class Cache(unittest.IsolatedAsyncioTestCase):
    async def survey(self, initial, limit, sent):
        image = bytes(cache.SIZE)
        digest = sha256(image).digest()
        raw = live_x86.HEADER.pack(b"POSLIVE1", 15, 1, 0, 0, bytes(32)) + b"x"
        timings = {"bytes": 10, "upload_bytes": 10, "trial_s": 0.01}

        def manifest(mask):
            return struct.pack(
                "<32sQ", digest if mask == cache.ALL else bytes(32), mask
            ), timings

        replies = [manifest(initial)]
        for i in sent:
            data = image[i * cache.CHUNK : (i + 1) * cache.CHUNK]
            replies.append((sha256(data).digest(), timings))
        if sent:
            replies.append(manifest(initial | sum(1 << i for i in sent)))
        op = SimpleNamespace(transport=None, retries=0)
        with (
            patch.object(cache.x86_radio, "checked_input", return_value=image),
            patch.object(cache.wifi_probe, "PREDATOR", ("file", digest.hex())),
            patch.object(board, "ready", return_value={}),
            patch.object(board, "state", return_value=(2, 5, False, 1, False, 2)),
            patch.object(board, "template", return_value=(raw, {})),
            patch.object(board, "signed", return_value=b"signed") as sign,
            patch.object(cache, "compress", return_value=b"payload") as compress,
            patch.object(board, "trial", side_effect=replies) as trial,
        ):
            result = await cache.transfer(None, op, None, "guest", limit=limit)
        self.assertEqual(compress.call_count, len(sent))
        self.assertEqual(sign.call_count, 1 + len(sent))
        self.assertEqual(trial.await_count, len(replies))
        self.assertEqual(result["sent"], sent)
        self.assertEqual(result["dashboard_changes"], [])
        self.assertTrue(result["dashboard_counters_match"])
        self.assertTrue(result["view_selection_and_mouse_preserved"])
        self.assertEqual(result["signed_bytes"], len(replies) * 10)
        self.assertEqual(result["matches"], initial.bit_count() + len(sent))
        return result

    async def test_full_cache_or_check_only_uses_one_manifest(self):
        result = await self.survey(cache.ALL, cache.PARTS, [])
        self.assertTrue(result["whole_verified"])
        result = await self.survey(0, 0, [])
        self.assertFalse(result["whole_verified"])

    async def test_sparse_resume_builds_only_sent_blocks_and_verifies_again(self):
        missing = (1 << 4) | (1 << (cache.PARTS - 1))
        result = await self.survey(cache.ALL ^ missing, 1, [4])
        self.assertFalse(result["whole_verified"])
        result = await self.survey(cache.ALL ^ missing, 2, [4, cache.PARTS - 1])
        self.assertTrue(result["whole_verified"])
