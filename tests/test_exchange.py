"""Check the graph certificates, real final frame bytes, and ownership transitions."""
import json
import os
from pathlib import Path
import random
import shutil
from statistics import median
import struct
import tempfile
import unittest

from bench.control_loop import GATE, machine
from bench.exchange import (FRAME, IMAGE, LANES, RESERVE, SEARCH, SIZE, SLOTS,
                            STREAM, TILES, Exchange, cost, decode, digest, encode, expected,
                            layouts, obstruction, planner_image, reference, tangled)
from bench.exchange_trials import automatic, controls
from harness.transcript.record import BlobStore, decode_bytes, read_jsonl
from harness.transcript.replay import validate

ARCHIVE = Path(__file__).resolve().parents[1] / "bench/results/exchange-v0"


def load(path):
    return json.loads(path.read_text())


def transcript(directory):
    path = directory / "machine/transcript.jsonl"
    return list(read_jsonl(str(path))), BlobStore(str(path) + ".blobs")


class ExchangeTests(unittest.TestCase):
    def test_layout_bounds_precede_machine_access(self):
        self.assertEqual(len(encode(layouts(1))), 384)
        for graphs in (None, [], [1], [[None] * TILES], [layouts(1)[0]] * 9,
                       [[(0, 32)] * TILES], [[(-1, 0)] * TILES], [[(True, 0)] * TILES]):
            with self.assertRaises(ValueError):
                encode(graphs)

    def test_permutations_and_last_read_reuse(self):
        graph = [((d - 1) % TILES, (d + 1) % TILES) for d in range(TILES)]
        # Old tile 1 dies at step 2, just as tile 2 needs saving.
        self.assertEqual(cost(graph, range(TILES)), (31, 2))
        self.assertEqual(cost([(i, i) for i in range(TILES)], range(TILES)), (0, 0))
        for order in ([], [0] * TILES, [255] * TILES, list(range(TILES - 1))):
            with self.assertRaises(ValueError):
                cost(graph, order)

    def test_replacement_really_exceeded_the_schedule_language(self):
        for name in ("replacement", "adapt"):
            graphs = load(ARCHIVE / name / "input.json")["layouts"]
            counts = [obstruction(graph) for graph in graphs]
            for count in counts:
                self.assertEqual(count[:3], [1, 32, 496])
                self.assertEqual(count[-1], 0)
                self.assertLess(len(count), TILES)
            if name == "adapt":
                self.assertEqual(counts, load(ARCHIVE / name / "verdict.json")["blocked_prefixes"])
        self.assertIsNone(obstruction(graphs[0], max_states=1))

    def test_all_archived_frames_and_certificates(self):
        paths = list(ARCHIVE.rglob("machine/transcript.jsonl"))
        self.assertEqual(len(paths), 9)
        for path in paths:
            folder = path.parent.parent
            with self.subTest(trial=folder.name):
                self.assertEqual(validate(str(path)), [])
                commands, blobs = transcript(folder)
                frame = bytearray()
                states = []
                for r in commands:
                    if r.name == "peek" and r.args["addr"] == FRAME + len(frame):
                        frame.extend(decode_bytes(r.result, blobs))
                    if r.name == "peek" and r.args["addr"] == STREAM and r.args["length"] > 512:
                        states.append(decode(decode_bytes(r.result, blobs)))
                final = (load(folder / "final.json") if (folder / "final.json").exists()
                         else load(folder / "verdict.json")["final"])
                graphs = (load(folder / "input.json")["layouts"] if (folder / "input.json").exists()
                          else layouts(final["seed"]))
                if folder.name == "exclusive":
                    graphs = [graphs[2]]
                if folder.name == "cached":
                    graphs = load(folder / "verdict.json")["graphs"]
                self.assertEqual(frame, expected(final["seed"], graphs, final["verified"]))
                self.assertEqual(digest(frame), final["sha256"])
                self.assertEqual((final["error"], final["producer_satp"], final["consumer_satp"]),
                                 (0, 0, 0))
                self.assertEqual(states[-1], {k: final[k] for k in states[-1]})
                for k, (graph, stats) in enumerate(zip(graphs, final["layouts"])):
                    if final["certified"] >> k & 1:
                        copies, peak = cost(graph, stats["order"])
                        self.assertEqual(peak, stats["peak"])
                        self.assertLessEqual(peak, SLOTS)
                        self.assertEqual(copies * stats["inplace"], stats["saves"])

    def test_live_planner_then_reclamation(self):
        folder = ARCHIVE / "live"
        history = load(folder / "history.json")
        by_action = {r["action"]: r for r in history}
        before, after = by_action["before install"]["state"], by_action["reclaimed"]["state"]
        self.assertEqual(before["certified"], 3)
        self.assertGreater(before["verified"], 0)
        self.assertEqual(after["certified"], 63)
        self.assertEqual(by_action["reclaimed"]["fault"]["tval"], RESERVE)
        final = load(folder / "final.json")
        self.assertGreater(final["verified"], after["verified"])
        self.assertGreater(final["tenant_passes"], 0)
        self.assertEqual([s["full"] for s in after["layouts"]], [s["full"] for s in final["layouts"]])

    def test_independent_shadow_answers_and_cutover(self):
        folder = ARCHIVE / "replacement"
        entry = next(r for r in load(folder / "history.json") if r["action"] == "replaced")
        initial = load(folder / "input.json")
        rng = random.Random(initial["seed"] ^ ((1 << 64) - 1))
        self.assertEqual([digest(reference(rng.randbytes(SIZE), graph)) for graph in initial["layouts"]],
                         entry["shadow_sha256"])
        start, end = entry["shadow_window"]
        self.assertGreater(end, start)
        final = load(folder / "final.json")
        self.assertEqual(entry["cutover"] + final["replacement_frames"], final["verified"])
        self.assertEqual(entry["fault"]["tval"], FRAME)

    def test_cold_and_cached_runs_have_no_commands_during_batch(self):
        for name in ("unattended", "cached", "transfer"):
            folder = ARCHIVE / name if name == "transfer" else ARCHIVE / "controls" / name
            result = load(folder / "verdict.json")
            start, end = result["sequence"]
            self.assertEqual(start, end)
            records, blobs = transcript(folder)
            self.assertEqual((records[start-1].name, records[start-1].args["hart"]), ("run", 1))
            first = next(r for r in records[start:] if r.dir == "cmd")
            self.assertEqual((first.name, first.args["addr"]), ("peek", STREAM))
            self.assertEqual(decode(decode_bytes(first.result, blobs))["verified"], 2048)
            if name == "transfer":
                self.assertEqual(result["source_verdict"], digest((ARCHIVE / "adapt/verdict.json").read_bytes()))
                self.assertEqual(result["final"]["replacement_frames"], 2048)
                self.assertFalse(any(r.name == "run" and r.args["hart"] == 2 for r in records))
                self.assertFalse(any(r.name == "sysreg" and r.args.get("value") == RESERVE | 14 for r in records))
                old = load(ARCHIVE / "adapt/input.json")["layouts"]
                self.assertFalse(any(g in old for g in load(folder / "input.json")["layouts"]))
            if name == "cached":
                self.assertEqual(result["reserve"], 0)
                self.assertFalse(any(r.name == "run" and r.args["hart"] == 3 for r in records))
                self.assertFalse(any(s["full"] for s in result["final"]["layouts"]))

    def test_controller_chooses_measured_median(self):
        placement = load(ARCHIVE / "adapt/verdict.json")["placement"]
        rates = {}
        for sp in (4096, 8192):
            samples = [(r["end"] - r["start"]) / r["seconds"] for r in placement["samples"]
                       if r["stack"] == sp]
            self.assertEqual(len(samples), 3)
            rates[sp] = median(samples)
            self.assertEqual(rates[sp], placement["medians"][str(sp)])
        self.assertEqual(max(rates, key=rates.get), placement["selected"])


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(all(p.exists() for p in (GATE, IMAGE, SEARCH, LANES))
                     and shutil.which("qemu-system-riscv64"), "build the exchange images and install QEMU")
class ExchangeBootTests(unittest.TestCase):
    def test_ordinary_case_skips_the_planner(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = automatic(Path(tmp), 19, layouts(19)[:2])
            self.assertNotIn("planner_sha256", result)
            self.assertEqual(result["revocation"]["tval"], RESERVE)

    def test_exclusive_fault_rejection_recovery_and_no_operator(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "controls"
            runs = controls(folder, 4242)
            self.assertEqual(runs["exclusive"], 1)
            self.assertEqual(runs["cached"], runs["unattended"])
            rejection = load(folder / "rejection/verdict.json")
            self.assertEqual(rejection["fault"]["tval"], FRAME)
            self.assertEqual(rejection["final"]["certified"], 63)

    def test_false_acknowledgement_never_reaches_live_stream(self):
        with tempfile.TemporaryDirectory() as tmp, machine(Path(tmp) / "machine") as (rig, _):
            x = Exchange(rig, 59, tangled(59))
            x.boot()
            before = x.wait(lambda r: r["verified"] >= 64)
            with self.assertRaises(ValueError):
                x.reclaim()
            image = planner_image(LANES)
            raw = LANES.read_bytes()
            text = next(s for s in image.segments if s.paddr <= image.entry < s.end)
            pos = raw.index(text.data) + image.entry - text.paddr
            # Claim ticket 1 is done without changing the input.
            code = struct.pack("<3I", 0x00100293, 0x00553423, 0x6f)
            bad = Path(tmp) / "false.elf"
            bad.write_bytes(raw[:pos] + code + raw[pos + len(code):])
            with self.assertRaisesRegex(ValueError, "shadow mismatch"):
                x.replace(bad)
            self.assertEqual(rig.sysreg("pmpshared", hart=3), 0)
            self.assertEqual(rig.sysreg("pmpio", hart=3), 0)
            promotion = x.replace(LANES)
            self.assertGreater(promotion["cutover"], before["verified"])
            self.assertEqual(promotion["fault"]["tval"], FRAME)
            self.assertGreater(x.finish()["replacement_frames"], 0)
