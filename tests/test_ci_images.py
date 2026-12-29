import unittest
from unittest.mock import patch

from tools import build_x86, ci_images


class CheckImages(unittest.TestCase):
    def test_study_sizes_include_the_limit_and_reject_missing_or_oversized_images(self):
        limit = ci_images.kloc.BUDGETS["stage1"]
        for size in (0, limit + 1):
            with (
                patch.object(
                    ci_images,
                    "study_lines",
                    return_value={"host": limit, "trial": size},
                ),
                patch("builtins.print"),
                self.assertRaisesRegex(ValueError, "trial"),
            ):
                ci_images.check_studies()

    def test_each_pair_needs_two_verified_consistent_builds(self):
        output = build_x86.OUTPUT
        for reports, disks in (([1, 2], [b"a", b"a"]), ([1, 1], [b"a", b"b"])):
            with (
                patch.object(build_x86, "build", side_effect=reports),
                patch.object(build_x86, "verified_image", side_effect=disks) as verify,
                self.assertRaisesRegex(ValueError, "differ"),
            ):
                ci_images.build_twice("link", {"link": True})
            self.assertEqual(verify.call_count, 2)
            self.assertEqual(build_x86.OUTPUT, output)

    def test_incomplete_image_never_qualifies(self):
        with (
            patch.object(build_x86, "build", return_value={}),
            patch.object(build_x86, "verified_image", side_effect=ValueError("stale")),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            ci_images.build_twice("touch", {"touch": True})
