"""Ask one question of several indistinguishable hosted workspace histories."""

import unittest
from collections import Counter
from itertools import combinations

from bench.control_language import scope


class Scope(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = list(scope.histories())
        cls.report = scope.summarize(cls.rows)

    def answers(self, **facts):
        return scope.ask(self.rows, facts)["answers"]

    def test_every_ambiguous_record_permits_all_three_contents(self):
        self.assertEqual(len(self.rows), 208)
        by_facts = scope.groups(self.rows, tuple(self.rows[0]["facts"]), "contents")
        self.assertEqual(Counter(map(len, by_facts.values())), {1: 64, 3: 48})
        self.assertEqual(self.report["visible"], 112)
        self.assertEqual(self.report["unresolved_contents"], 48)
        self.assertEqual(self.report["shortest"]["contents"], [])
        for check in ("unchecked", "unavailable", "in progress"):
            for reply in (False, True):
                for stopped in (False, True):
                    answers = self.answers(
                        issued=True,
                        observation=check,
                        returned=reply,
                        cancelled=stopped,
                    )
                    self.assertEqual(
                        answers["contents"],
                        {
                            "possible": ["empty", "match", "other"],
                            "sufficient_additions": [],
                        },
                    )
                    self.assertEqual(
                        answers["step"]["possible"], ["stop" if stopped else "check"]
                    )
                    self.assertEqual(answers["copy"]["possible"], ["unknown"])
                    self.assertEqual(answers["restart"]["possible"], ["blocked"])

    def test_the_verified_subject_is_the_frozen_copy(self):
        given = {"observation": "match"}
        answers = self.answers(**given)
        self.assertEqual(answers["copy"]["possible"], ["passed"])
        self.assertEqual(
            answers["restart"],
            {
                "possible": ["blocked", "paused", "unknown"],
                "sufficient_additions": [["same_draft", "same_store"]],
            },
        )
        for same_draft, same_store, state in (
            (False, True, "blocked"),
            (True, False, "unknown"),
            (True, True, "paused"),
        ):
            result = self.answers(**given, same_draft=same_draft, same_store=same_store)
            self.assertEqual(result["restart"], {"possible": [state]})
            self.assertEqual(result["copy"], answers["copy"])

    def test_question_changes_how_coarsely_a_check_can_be_described(self):
        expected = {
            "step": ("issued observation cancelled same_store", 2, 8),
            "copy": ("issued observation cancelled", 3, 6),
            "restart": ("observation same_draft same_store", 2, 8),
            "together": ("issued observation cancelled same_draft same_store", 3, 20),
            "explanation": ("issued observation cancelled", 5, 9),
        }
        for q, (fields, count, records) in expected.items():
            keys = fields.split()
            self.assertEqual(self.report["shortest"][q], [keys])
            vocab = self.report["vocabulary"][q]
            self.assertEqual((len(vocab["terms"]), vocab["records"]), (count, records))
            # For every retained field there must be a pair that needs it.
            for subset in combinations(keys, len(keys) - 1):
                table = scope.groups(self.rows, subset, q)
                self.assertTrue(any(len(s) > 1 for s in table.values()))
            terms = {obs: i for i, word in enumerate(vocab["terms"]) for obs in word}
            table = scope.groups(self.rows, keys, q, terms)
            self.assertEqual(len(table), records)
            self.assertTrue(all(len(s) == 1 for s in table.values()))
            for a, b in combinations(range(count), 2):
                merged = {k: a if v == b else v for k, v in terms.items()}
                table = scope.groups(self.rows, keys, q, merged)
                self.assertTrue(any(len(s) > 1 for s in table.values()))
        for q in ("copy", "step"):
            self.assertEqual(
                self.answers(observation="missing")[q],
                self.answers(observation="different")[q],
            )
        self.assertNotEqual(
            self.answers(observation="missing")["explanation"],
            self.answers(observation="different")["explanation"],
        )

    def test_partitions_cover_every_merging_of_six_words_once(self):
        partitions = list(scope.partitions("abcdef"))
        distinct = {frozenset(map(frozenset, p)) for p in partitions}
        self.assertEqual(len(distinct), len(partitions))
        self.assertEqual(
            Counter(map(len, distinct)), {1: 1, 2: 31, 3: 90, 4: 65, 5: 15, 6: 1}
        )

    def test_changing_the_offer_outside_the_experiment_needs_another_fact(self):
        example = self.report["outside_scope"]
        self.assertEqual(
            self.answers(**example["facts"])["step"], {"possible": ["append"]}
        )
        self.assertEqual((example["one_slot"], example["full"]), ("append", "wait"))

    def test_reject_hidden_impossible_or_wrongly_typed_facts(self):
        for bad in (
            [],
            {"contents": "empty"},
            {"step": "append"},
            {"issued": True, "observation": "unchecked", "same_store": False},
            {"worker": True},
            {"issued": 1},
            {"returned": True, "issued": False},
        ):
            with self.subTest(given=bad), self.assertRaises(ValueError):
                scope.ask(self.rows, bad)
