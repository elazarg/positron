"""The E2 runner's plan and its offline paths. No emulator is started here."""

from __future__ import annotations

import contextlib
import gzip
import io
import json
import tempfile
import unittest
from pathlib import Path

from bench import records
from bench import records_verdict as v
from bench.records_cases import CASES, CUTS, FAULTS, ModelRig, run_case, write_trial


class SuiteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.trials = records.suite()

    def named(self, **want: str) -> list[dict]:
        return [t for t in self.trials if all(t[k] == value for k, value in want.items())]

    def test_every_case_is_run_on_the_correct_build(self) -> None:
        run = {t["case"] for t in self.named(build="record-store")}
        self.assertEqual(run, set(records.LIVE_CASES))
        self.assertTrue(all(t["expected"] == v.PASS for t in self.named(build="record-store")))

    def test_every_cut_and_failure_is_run_where_unflushed_writes_are_lost(self) -> None:
        volatile = {t["case"] for t in self.named(build="record-store", backend="nbd-volatile")}
        for name in CUTS:
            self.assertIn(f"cut-{name}", volatile)
        for name in FAULTS:
            self.assertIn(f"failed-{name}", volatile)

    def test_the_defective_build_is_expected_to_fail_exactly_where_it_differs(self) -> None:
        defect = self.named(build=records.DEFECT, backend="nbd-volatile")
        failing = {t["case"] for t in defect if t["expected"] == v.FAIL}
        self.assertEqual(failing, {"cut-before-second-flush", "failed-second-flush"})
        self.assertEqual({t["case"] for t in defect if t["case"].startswith("cut-")},
                         {f"cut-{name}" for name in CUTS})

    def test_the_weaker_backend_is_recorded_as_not_catching_the_defect(self) -> None:
        (trial,) = self.named(build=records.DEFECT, backend="nbd-writethrough")
        self.assertEqual((trial["case"], trial["expected"]), ("cut-before-second-flush", v.PASS))

    def test_trial_names_are_unique_and_every_case_exists(self) -> None:
        names = [records.trial_name(t) for t in self.trials]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(t["case"] in records.LIVE_CASES for t in self.trials))
        self.assertTrue(set(CASES) <= set(records.LIVE_CASES))

    def test_faults_need_a_backend_that_can_inject_them(self) -> None:
        exercised = set()
        for trial in self.trials:
            if trial["case"].startswith(("failed-", "stalled-", "unreadable-")) or (
                    trial["case"].startswith("cut-")
                    and CUTS[trial["case"][4:]] is not None):
                exercised.add(trial["case"].split("-", 1)[0])
                self.assertNotEqual(trial["backend"], "file", trial)
        self.assertEqual(exercised, {"failed", "stalled", "unreadable", "cut"})


class OfflineTests(unittest.TestCase):
    """Archived evidence is rescored by `--verify` without a machine."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def trial(self, name: str, case: str, expected: str, **options) -> Path:
        folder = self.root / "run" / name
        rig = ModelRig(folder, **options)
        outcome = run_case(case, rig)
        rig.close()
        outcome["result"].update(trial=name, backend="model", expected=expected)
        write_trial(folder, outcome)
        return folder

    def verify(self) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            status = records.verify(self.root / "run")
        return status, out.getvalue()

    def test_control_a_stored_verdict_is_reproduced_from_the_evidence(self) -> None:
        self.trial("good", "healthy", v.PASS)
        self.trial("caught", "cut-before-second-flush", v.FAIL, early_ack=True)
        status, text = self.verify()
        self.assertEqual(status, 0, text)
        self.assertIn("ok  good: stored pass, rescored pass", text)
        self.assertIn("ok  caught: stored fail, rescored fail", text)

    def test_all_published_boot_sequences_and_their_early_prefixes(self) -> None:
        archive = Path(__file__).resolve().parents[1] / "bench/results/operator-e2"
        folders = sorted(f.parent for f in archive.glob("*/verdict.json"))
        self.assertEqual(len(folders), 126)
        passes = prefixes = 0
        for folder in folders:
            result = records.rescore(folder)
            self.assertTrue(result["terms_agree"], folder)
            self.assertEqual(result["rescored"], result["stored"], folder)
            if result["stored"] != v.PASS:
                continue
            passes += 1
            client = records.stored_log(folder)
            required = json.loads((folder / "verdict.json").read_text())["required"]
            evidence = {k: json.loads((folder / f"{k}.json").read_text())
                        for k in ("media", "timeline")}
            final_boot = len(evidence["timeline"]["boots"])
            end = next(i for i, r in enumerate(client) if r["boot"] == final_boot)
            # Include the entire penultimate boot and every earlier cut,
            # including the middle of boot 2 in the 13-boot random trials.
            for n in range(end + 1):
                trial = v.compute({**evidence, "client": client[:n]}, required)
                self.assertEqual(trial["verdict"], v.UNKNOWN, (folder, n, trial["failed"]))
                prefixes += 1
        self.assertEqual((passes, prefixes), (120, 2744))

    def test_counterexample_an_edited_verdict_is_reported(self) -> None:
        folder = self.trial("caught", "cut-before-second-flush", v.FAIL, early_ack=True)
        stored = json.loads((folder / "verdict.json").read_text())
        stored["verdict"] = v.PASS
        (folder / "verdict.json").write_text(json.dumps(stored))
        status, text = self.verify()
        self.assertEqual(status, 1)
        self.assertIn("BAD caught", text)

    def test_counterexample_an_edited_client_log_changes_the_rescored_verdict(self) -> None:
        folder = self.trial("good", "healthy", v.PASS)
        log = folder / "client.jsonl"
        lines = log.read_text().splitlines()
        # The last read of a stored record: say it returned different bytes.
        victim = max(i for i, line in enumerate(lines)
                     if json.loads(line).get("kind") == "get"
                     and json.loads(line).get("status") == "ok")
        record = json.loads(lines[victim])
        record["sha256"] = "0" * 64
        lines[victim] = json.dumps(record)
        log.write_text("\n".join(lines) + "\n")
        self.assertEqual(records.rescore(folder)["rescored"], v.FAIL)
        self.assertEqual(self.verify()[0], 1)

    def test_missing_evidence_a_trial_without_its_client_log_is_unknown(self) -> None:
        folder = self.trial("good", "healthy", v.PASS)
        (folder / "client.jsonl").unlink()
        self.assertEqual(records.rescore(folder)["rescored"], v.UNKNOWN)
        self.assertEqual(self.verify()[0], 1)

    def test_an_unexpected_verdict_fails_verification_even_when_it_is_reproduced(self) -> None:
        self.trial("surprise", "cut-before-second-flush", v.PASS, early_ack=True)
        status, text = self.verify()
        self.assertEqual(status, 1)
        self.assertIn("stored fail, rescored fail, expected pass", text)

    def test_an_empty_folder_does_not_verify(self) -> None:
        (self.root / "run").mkdir()
        self.assertEqual(self.verify()[0], 1)

    def test_the_archive_can_be_verified_and_holds_transcripts_compressed(self) -> None:
        folder = self.trial("good", "healthy", v.PASS)
        boot = folder / "boot-1"
        (boot / "transcript.jsonl.blobs").mkdir(parents=True)
        (boot / "transcript.jsonl").write_text('{"seq": 0}\n')
        (boot / "transcript.jsonl.seal").write_bytes(b"seal")
        (boot / "transcript.jsonl.blobs" / "abc").write_bytes(b"blob")
        (self.root / "run" / "summary.json").write_text("{}\n")
        archive = self.root / "archive"
        records.archive(self.root / "run", archive)
        self.assertFalse((archive / "good" / "disk.img").exists())
        with gzip.open(archive / "good" / "boot-1" / "transcript.jsonl.gz", "rt") as handle:
            self.assertEqual(handle.read(), '{"seq": 0}\n')
        self.assertEqual((archive / "blobs" / "abc").read_bytes(), b"blob")
        self.assertEqual((archive / "good" / "boot-1" / "transcript.jsonl.seal").read_bytes(),
                         b"seal")
        self.assertTrue((archive / "summary.json").is_file())
        self.assertTrue((archive / "good" / "client.jsonl.gz").is_file())
        self.assertFalse((archive / "good" / "client.jsonl").exists())
        self.assertEqual(records.rescore(archive / "good")["rescored"], v.PASS)

    def test_the_archive_keeps_transcripts_for_the_first_repetition_only(self) -> None:
        for name in ("good-run1", "good-run2", "good-run12"):
            boot = self.trial(name, "healthy", v.PASS) / "boot-1"
            boot.mkdir()
            (boot / "transcript.jsonl").write_text('{"seq": 0}\n')
        archive = self.root / "archive"
        records.archive(self.root / "run", archive)
        self.assertTrue((archive / "good-run1" / "boot-1" / "transcript.jsonl.gz").is_file())
        for name in ("good-run2", "good-run12"):
            self.assertFalse((archive / name / "boot-1").exists())
            self.assertEqual(records.rescore(archive / name)["rescored"], v.PASS)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(records.verify(archive), 0)


class CommandTests(unittest.TestCase):
    def run_main(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                status = records.main(list(argv))
            except SystemExit as exc:
                status = int(exc.code or 0)
        return status, out.getvalue()

    def test_the_list_names_every_trial_and_what_is_expected_of_it(self) -> None:
        status, text = self.run_main("--list")
        self.assertEqual(status, 0)
        self.assertEqual(len(text.splitlines()), len(records.suite()))
        self.assertIn("cut-before-second-flush@nbd-volatile@early-ack: expected fail", text)

    def test_the_model_run_passes_every_case_and_says_it_is_a_model(self) -> None:
        status, text = self.run_main("--model")
        self.assertEqual(status, 0, text)
        self.assertEqual(len(text.splitlines()), len(CASES))
        self.assertTrue(all("(host model)" in line for line in text.splitlines()))

    def test_running_needs_a_fresh_folder(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "old").write_text("x")
            self.assertEqual(self.run_main("--workdir", folder, "--case", "healthy")[0], 2)
        self.assertEqual(self.run_main("--case", "healthy")[0], 2)

    def test_the_command_is_registered(self) -> None:
        text = (Path(records.REPO) / "harness" / "cli.py").read_text()
        self.assertIn('"records": "bench.records"', text)
        self.assertIn('"records": "harness.worlds.records"', text)


if __name__ == "__main__":
    unittest.main()
