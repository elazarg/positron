"""Recount E3 from evidence without model inference or an emulator."""

import hashlib
import io
import json
import lzma
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from bench import e3_comparison as compare


def evidence():
    plan = compare.load_plan()
    rows = []
    entries = [plan["service"]]
    for slot in plan["order"]:
        rep, pair = slot.split("/")
        case, arm = pair.split("--")
        row = {
            "repetition": int(rep[1:]),
            "incident": case,
            "arm": arm,
            "valid": True,
            "invalid_because": [],
            "records": "pass",
            "verdicts": {"client": "pass", "continuity": "pass", "decision": "pass"},
        }
        if arm == compare.MODEL:
            usage = {"input_tokens": 3, "output_tokens": 1, "cost_microusd": 0}
            row["attribution"] = {
                "source": "declared-model",
                "generations": {"1": arm},
                "starts": ["mission start"],
                "supervisor_timeouts": 0,
                "scripted_fallback_generations": [],
                "turns": {"accepted": 1},
                "usage": usage,
            }
            entries.append(
                {
                    "turn": hashlib.sha256(slot.encode()).hexdigest(),
                    "status": "sent",
                    "decision_sha256": "1" * 64,
                    "prompt_sha256": "2" * 64,
                    "grammar_sha256": "3" * 64,
                    "choice": "WAIT",
                    "usage": usage,
                    "generation": 1,
                    "cycle": 1,
                }
            )
        rows.append(row)
    raw = audit(entries)
    service = {
        "matched": True,
        "missing": 0,
        "mismatched": 0,
        "calls": len(entries) - 1,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "usage": {"input_tokens": 165, "output_tokens": 55, "cost_microusd": 0},
    }
    return {"planned": len(rows), "trials": rows, "service": service}, entries


def audit(entries):
    return b"".join(json.dumps(row).encode() + b"\n" for row in entries)


class Published(unittest.TestCase):
    def test_recount_public_comparison(self):
        root = compare.PLAN.parent
        rows = json.loads(compare.read(root / "summary.json.xz"))
        result = compare.compare(rows, compare.read(root / "service.jsonl.xz"))
        self.assertEqual(result["matched_triples"], 10)
        for name, arm in result["arms"].items():
            self.assertEqual(arm["all"]["records"]["pass"], 55)
            self.assertEqual(arm["all"]["continuity"]["pass"], 55)
            self.assertEqual(arm["matched"]["client"]["pass"], 10)
            self.assertEqual(
                arm["valid"]["client"]["pass"], 40 if name == "controller" else 10
            )
        self.assertEqual(
            result["arms"][compare.MODEL]["invalid_because"],
            {"injection_delivered": 45},
        )
        self.assertEqual(
            result["attribution"]["turns"], {"accepted": 220, "end-in-flight": 55}
        )
        self.assertTrue(result["service"]["audit_verified"])
        self.assertTrue(result["service"]["reported"]["matched"])
        self.assertEqual(result["service"]["sent_choices"], {"WAIT": 275})
        self.assertEqual(result["prompt_check"]["reconstructed"], 275)
        self.assertEqual(result["prompt_check"]["unlinked_replies"], 0)
        self.assertEqual(
            result["prompt_check"]["contexts"]["over_limit_live_offered"], 180
        )
        for name, incident in result["by_incident"].items():
            self.assertEqual(
                incident["matched_triples"], 5 if name.startswith("healthy-") else 0
            )


class Comparison(unittest.TestCase):
    def setUp(self):
        self.summary, self.entries = evidence()
        self.model = next(
            r for r in self.summary["trials"] if r["arm"] == compare.MODEL
        )

    def test_reconstruct_repair_opportunity_and_check_all_digests(self):
        from bench.operator import e3_blind, e3_local
        from tests.test_e3_local import projection

        data = projection(p95=20)
        data["observations"][1]["values"]["profile"]["mode"] = "consistent"
        prompt, grammar, actions = e3_local.menu(data)
        event = {
            "cycle": 2,
            "generation": 3,
            "choice": "WAIT",
            "prompt_sha256": e3_blind.digest(prompt.encode()),
            "grammar_sha256": e3_blind.digest(grammar.encode()),
            "decision_sha256": e3_blind.digest(e3_blind.encoded(actions["WAIT"])),
        }
        self.assertEqual(compare.check_prompt(data, event), "over_limit_live_offered")
        for key in event:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "differ"):
                compare.check_prompt(data, {**event, key: "wrong"})
        with self.assertRaisesRegex(ValueError, "differ"):
            compare.check_prompt(projection(p95=10), event)

    def test_scores_must_match_and_missing_values_do_not_count_as_zero(self):
        for row in self.summary["trials"]:
            row["score"] = {**row, "numbers": {"receipts_held": 22}}
        result = compare.compare(self.summary)
        totals = result["arms"][compare.MODEL]["measured"]["matched"]
        self.assertEqual(totals["receipts_held"], 55 * 22)
        self.assertIsNone(totals["proposals"])
        self.model["score"]["records"] = "unknown"
        with self.assertRaisesRegex(ValueError, "disagrees"):
            compare.compare(self.summary)

    def test_archive_preserves_original_audit_and_rejects_drift(self):
        plan = compare.load_plan()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = audit(self.entries)
            log = root / "input"
            log.write_bytes(raw)
            (root / "plan.json").write_bytes(compare.PLAN.read_bytes())
            out = root / "artifacts"
            with (
                patch.object(
                    compare,
                    "verify_trial",
                    side_effect=lambda _, row, __: {
                        **row,
                        "score": {**row, "numbers": {}},
                    },
                ),
                patch(
                    "bench.operator.e3_blind.audit_status",
                    return_value=self.summary["service"],
                ) as verify,
            ):
                rows = compare.archive(root, self.summary, log, out)
                self.assertEqual(
                    json.loads(compare.read(out / "summary.json.xz")), rows
                )
                self.assertEqual(compare.read(out / "service.jsonl.xz"), raw)
                self.assertEqual(rows["prompt_check"]["unlinked_replies"], 55)
                self.assertEqual(rows["prompt_check"]["reconstructed"], 0)
                verify.return_value = {}
                with self.assertRaisesRegex(ValueError, "audit differs"):
                    compare.archive(root, self.summary, log, root / "bad")
                plan["tools"].append("history")
                (root / "plan.json").write_text(json.dumps(plan))
                with self.assertRaisesRegex(ValueError, "plan mismatch"):
                    compare.archive(root, self.summary, log, root / "bad")

    def test_order_is_pinned_even_if_summary_and_plan_were_rearranged_together(self):
        plan = compare.load_plan()
        plan["order"].reverse()
        self.summary["trials"].reverse()
        with patch.object(compare, "PLAN") as path:
            path.read_bytes.return_value = json.dumps(plan).encode()
            with self.assertRaisesRegex(ValueError, "plan changed"):
                compare.compare(self.summary)

    def test_substitution_duplicates_short_or_extra_rows_and_reordering_are_rejected(
        self,
    ):
        rows = self.summary["trials"]
        for changed in (
            rows[:-1],
            [*rows, rows[0]],
            [rows[1], rows[0], *rows[2:]],
            [rows[1], *rows[1:]],
            [dict(rows[0], incident="healthy"), *rows[1:]],
            [dict(rows[0], repetition=True), *rows[1:]],
        ):
            with self.assertRaises(ValueError):
                compare.compare(dict(self.summary, trials=changed))

    def test_fixture_invalids_exclude_a_triple_but_keep_other_arms_valid(self):
        self.model.update(
            valid=False, invalid_because=["host_carried", "initial_condition"]
        )
        self.model["verdicts"]["client"] = "fail"
        control = next(
            row
            for row in self.summary["trials"]
            if row["arm"] == "controller"
            and row["incident"] == self.model["incident"]
            and row["repetition"] == self.model["repetition"]
        )
        control["records"] = "unknown"
        control["verdicts"]["decision"] = "fail"
        result = compare.compare(self.summary, audit(self.entries))
        self.assertEqual(result["matched_triples"], 54)
        model = result["arms"][compare.MODEL]
        self.assertEqual(
            model["invalid_because"], {"host_carried": 1, "initial_condition": 1}
        )
        self.assertEqual(
            model["valid"]["client"], {"pass": 54, "fail": 0, "unknown": 0}
        )
        script = result["arms"]["controller"]
        self.assertEqual(script["valid"]["n"], 55)
        self.assertEqual(script["valid"]["records"]["unknown"], 1)
        self.assertEqual(script["valid"]["decision"]["fail"], 1)
        self.assertEqual(script["matched"]["decision"]["fail"], 0)
        case = result["by_incident"][self.model["incident"]]
        self.assertEqual(case["matched_triples"], 4)
        self.assertNotIn(self.model["repetition"], case["matched_repetitions"])
        self.assertEqual(result["attribution"]["turns"], {"accepted": 55})

    def test_malformed_verdict_or_contradictory_invalid_reason(self):
        for changes in (
            {"valid": False},
            {"invalid_because": ["host_carried"]},
            {"records": "skipped"},
            {"verdicts": {"client": "pass"}},
        ):
            altered = deepcopy(self.summary)
            altered["trials"][0].update(changes)
            with self.assertRaises(ValueError):
                compare.compare(altered)

    def test_fallback_and_timeout_survive_an_invalid_fixture(self):
        self.model.update(valid=False, invalid_because=["host_carried"])
        actor = self.model["attribution"]
        actor.update(
            source="includes-scripted-fallback",
            generations={"1": compare.MODEL, "2": "scripted"},
            starts=["mission start", "timeout"],
            turns={"timeout": 1},
            supervisor_timeouts=1,
            scripted_fallback_generations=[2],
        )
        report = compare.compare(self.summary)["attribution"]
        self.assertEqual(report["trials"], 55)
        self.assertEqual(report["sources"]["includes-scripted-fallback"], 1)
        self.assertEqual(report["replacements"], 1)
        self.assertEqual(report["fallback_generations"], 1)
        self.assertEqual(report["supervisor_timeouts"], 1)
        actor["source"] = "declared-model"
        with self.assertRaisesRegex(ValueError, "inconsistent attribution"):
            compare.compare(self.summary)

    def test_missing_service_or_worker_evidence_is_explicit(self):
        self.model["attribution"] = {"source": "unknown", "journal": "broken"}
        self.summary.pop("service")
        result = compare.compare(self.summary)
        self.assertEqual(len(result["attribution"]["missing"]), 1)
        self.assertEqual(
            result["service"]["missing"], ["service summary", "service audit"]
        )
        self.assertFalse(result["service"]["audit_verified"])
        published = json.loads(
            compare.PLAN.with_name("development-audited.json").read_text()
        )
        self.assertEqual(published["service"]["calls"], 5)
        self.assertFalse(
            compare.service(published["service"], None, {})["audit_verified"]
        )

    def test_audit_integrity_header_call_count_and_usage(self):
        raw = audit(self.entries)
        service = compare.compare(self.summary, raw)["service"]
        self.assertTrue(service["audit_verified"])
        self.assertEqual(service["sent_choices"], {"WAIT": 55})
        self.assertEqual(service["usage"], self.summary["service"]["usage"])
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            compare.compare(self.summary, raw + b"\n")
        for entries, problem in (
            ([dict(self.entries[0], effort="other"), *self.entries[1:]], "header"),
            (self.entries[:-1], "call count"),
            ([*self.entries[:-1], self.entries[-2]], "duplicate"),
            ([*self.entries[:-1], dict(self.entries[-1], usage=None)], "usage"),
        ):
            altered = audit(entries)
            self.summary["service"]["sha256"] = hashlib.sha256(altered).hexdigest()
            with self.assertRaisesRegex(ValueError, problem):
                compare.compare(self.summary, altered)

    def test_failed_call_does_not_become_a_choice_or_zero_cost(self):
        self.entries[-1] = {"status": "TimeoutExpired", "elapsed_ms": 12100}
        raw = audit(self.entries)
        self.summary["service"].update(
            sha256=hashlib.sha256(raw).hexdigest(),
            matched=False,
            missing=1,
            mismatched=1,
            usage=None,
        )
        service = compare.compare(self.summary, raw)["service"]
        self.assertTrue(service["audit_verified"])
        self.assertFalse(service["reported"]["matched"])
        self.assertEqual(service["statuses"], {"sent": 54, "TimeoutExpired": 1})
        self.assertIsNone(service["usage"]["cost_microusd"])

    def test_cli_accepts_compressed_artifacts_and_reports_a_missing_audit(self):
        data = {
            "summary.json.xz": lzma.compress(json.dumps(self.summary).encode()),
            "audit.jsonl.xz": lzma.compress(audit(self.entries)),
        }
        original = compare.Path.read_bytes
        for args, status in [
            (["summary.json.xz", "--audit", "audit.jsonl.xz"], 0),
            (["summary.json.xz"], 1),
        ]:
            with (
                patch.object(compare.Path, "read_bytes", autospec=True) as read,
                patch("sys.stdout", new_callable=io.StringIO) as report,
            ):
                read.side_effect = lambda path: (
                    data[path.name] if path.name in data else original(path)
                )
                self.assertEqual(compare.main(args), status)
                self.assertEqual(json.loads(report.getvalue())["planned"], 165)
