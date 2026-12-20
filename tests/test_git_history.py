"""Only history-dependent tests may skip absent Git objects on a shallow clone."""

import subprocess
import unittest
from unittest.mock import patch

from tests.git_history import require_revision


class HistoricalSource(unittest.TestCase):
    def test_present_object_needs_no_history_probe(self):
        with patch.object(subprocess, "run") as show, patch.object(subprocess, "check_output") as shallow:
            show.return_value.returncode = 0
            require_revision(self, "recorded")
        shallow.assert_not_called()

    def test_missing_object_in_full_checkout_fails(self):
        with patch.object(subprocess, "run") as show, patch.object(subprocess, "check_output", return_value="false\n"):
            show.return_value.returncode = 1
            with self.assertRaisesRegex(AssertionError, "needs commit recorded"):
                require_revision(self, "recorded")

    def test_missing_object_in_shallow_checkout_explains_the_remedy(self):
        with patch.object(subprocess, "run") as show, patch.object(subprocess, "check_output", return_value="true\n"):
            show.return_value.returncode = 1
            with self.assertRaisesRegex(unittest.SkipTest, "recorded.*git fetch --unshallow"):
                require_revision(self, "recorded")
